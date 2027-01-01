"""顔の変更（追加機能）: 土台ページのヒロインの髪色・目の色を差し替える。

既存の生成フローには触れない追加段階。吹き出し・セリフ・構図は変えず、
顔矩形の中の髪・目ピクセルだけを色変換する（GPU不要）。
最終目標「別イラストを入れてヒロインを変更」の第一段階として、
参照イラストから髪色・目の色を抽出して適用できる。髪型・顔立ちの
変更は inpainting モデルのライセンス確認後に接続する（未接続）。

色変換は統一方式: 指定色の色相・彩度を全コマで固定し、明度だけ
元の陰影から取る（顔ごとに明度分布を正規化）。コマごとの明るさ差で
仕上がり色がばらつかず、暗い陰影にも元の色が残らない。
"""
from __future__ import annotations

import colorsys
import re
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

# name -> (hair, eyes) presets offered in the UI
PRESETS: dict[str, tuple[str, str]] = {
    "blonde_red": ("#e8c476", "#c81e2b"),
    "silver_purple": ("#d9dde6", "#7b3fd4"),
    "pink_green": ("#f2a7c3", "#1e9e6a"),
    "blue_amber": ("#3a6fd8", "#d88a1e"),
    "black_brown": ("#23202a", "#5a3a22"),
    "brown_blue": ("#6b4630", "#2e7fd8"),
}

_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")
_RGB = re.compile(r"^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$")


def parse_color(value) -> tuple[int, int, int]:
    if isinstance(value, (tuple, list)):
        if len(value) != 3 or any(not 0 <= int(c) <= 255 for c in value):
            raise ValueError(f"bad RGB tuple: {value!r}")
        return tuple(int(c) for c in value)  # type: ignore[return-value]
    v = str(value).strip()
    m = _HEX.match(v)
    if m:
        h = m.group(1)
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    m = _RGB.match(v)
    if m:
        rgb = tuple(int(c) for c in m.groups())
        if any(c > 255 for c in rgb):
            raise ValueError(f"RGB out of range: {value!r}")
        return rgb  # type: ignore[return-value]
    raise ValueError(f"unrecognised colour: {value!r} (use #RRGGBB or rgb(r,g,b))")


def to_hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(int(c) for c in rgb)


@dataclass(frozen=True)
class Rect:
    x0: int
    y0: int
    x1: int
    y1: int
    source: str = "manual"

    @property
    def width(self) -> int:
        return self.x1 - self.x0

    @property
    def height(self) -> int:
        return self.y1 - self.y0

    def clamped(self, size) -> "Rect":
        w, h = size
        return Rect(max(0, min(self.x0, w)), max(0, min(self.y0, h)),
                    max(0, min(self.x1, w)), max(0, min(self.y1, h)),
                    self.source)

    def to_dict(self) -> dict:
        return {"x0": self.x0, "y0": self.y0, "x1": self.x1, "y1": self.y1,
                "source": self.source}


def rect_from_dict(data: dict) -> Rect:
    return Rect(int(data["x0"]), int(data["y0"]), int(data["x1"]),
                int(data["y1"]), str(data.get("source", "manual")))


# ---------------------------------------------------------------- panels
def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    out, s = [], None
    for i, v in enumerate(mask):
        if v and s is None:
            s = i
        if s is not None and (not v or i == len(mask) - 1):
            e = i + 1 if v and i == len(mask) - 1 else i
            if e > s:
                out.append((s, e))
            s = None
    return out


def detect_panels(image: Image.Image, dark_threshold: int = 80) -> list[Rect]:
    """コマ矩形を投影プロファイル法で検出。失敗時はページ全体。"""
    a = np.asarray(image.convert("L"))
    dark = a < dark_threshold
    h, w = a.shape
    hlines = [(s + e) // 2 for s, e in _runs(dark.mean(axis=1) > 0.35)]
    panels = []
    for top, bottom in zip(hlines, hlines[1:]):
        if bottom - top < 60:
            continue
        strip = dark[top:bottom]
        vlines = [(s + e) // 2 for s, e in _runs(strip.mean(axis=0) > 0.55)]
        for left, right in zip(vlines, vlines[1:]):
            if right - left >= 80:
                panels.append(Rect(left, top, right, bottom, "panel"))
    panels = sorted(set(panels), key=lambda p: (round(p.y0 / 40), -p.x0))
    return panels or [Rect(0, 0, w, h, "panel")]


# ------------------------------------------------------- balloon protection
def _white_components(white: np.ndarray, min_area: int = 1200):
    """Near-white connected components via run-length union-find."""
    parent: list[int] = []
    runs = []  # (y, x0, x1, label)
    prev: list[tuple[int, int, int]] = []

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for y in range(white.shape[0]):
        row = white[y]
        cur = []
        for x0, x1 in _runs(row):
            label = len(parent)
            parent.append(label)
            for px0, px1, plabel in prev:
                if px0 < x1 and x0 < px1:
                    ra, rb = find(label), find(plabel)
                    if ra != rb:
                        parent[rb] = ra
            cur.append((x0, x1, label))
            runs.append((y, x0, x1, label))
        prev = cur
    boxes: dict[int, list[int]] = {}
    for y, x0, x1, label in runs:
        root = find(label)
        box = boxes.setdefault(root, [x0, y, x1, y + 1, 0])
        box[0] = min(box[0], x0)
        box[1] = min(box[1], y)
        box[2] = max(box[2], x1)
        box[3] = max(box[3], y + 1)
        box[4] += x1 - x0
    return [tuple(b) for b in boxes.values() if b[4] >= min_area]


def protection_mask(image: Image.Image, panels: list[Rect]) -> np.ndarray:
    """吹き出し（純白の塊）内部を保護する。セリフも一緒に守られる。"""
    a = np.asarray(image.convert("RGB")).astype(int)
    white = (a[:, :, 0] > 248) & (a[:, :, 1] > 248) & (a[:, :, 2] > 248)
    protect = np.zeros(white.shape, bool)
    for x0, y0, x1, y1, area in _white_components(white):
        w, h = x1 - x0, y1 - y0
        page_area = white.shape[0] * white.shape[1]
        touches_border = (x0 <= 2 or y0 <= 2 or x1 >= white.shape[1] - 2
                          or y1 >= white.shape[0] - 2)
        if (w > 40 and h > 30 and area / (w * h) > 0.40
                and area < page_area * 0.20 and not touches_border):
            protect[y0:y1, x0:x1] |= white[y0:y1, x0:x1]
    p = protect.copy()
    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1),
                   (2, 0), (-2, 0), (0, 2), (0, -2)):
        p |= np.roll(protect, (dy, dx), axis=(0, 1))
    # roll の巻き込みを端で消す
    p[:2, :] = protect[:2, :]
    p[-2:, :] = protect[-2:, :]
    p[:, :2] = protect[:, :2]
    p[:, -2:] = protect[:, -2:]
    return p


def head_mask(size, faces: list[Rect], protect: np.ndarray) -> np.ndarray:
    # 矩形ではなく楕円: 四隅の背景・服を編集範囲から外す
    img = Image.new("L", size, 0)
    draw = ImageDraw.Draw(img)
    for f in faces:
        draw.ellipse([f.x0, f.y0, f.x1, f.y1], fill=255)
    return (np.asarray(img) > 0) & ~protect


# ------------------------------------------------------------ face detect
def expand_face_to_head(box, size) -> Rect:
    """YOLOの顔ボックス（正規化座標）を髪を含む頭矩形へ広げる。"""
    w, h = size
    x0, y0, x1, y1 = box[0] * w, box[1] * h, box[2] * w, box[3] * h
    fw, fh = x1 - x0, y1 - y0
    return Rect(int(x0 - fw * 0.15), int(y0 - fh * 0.45),
                int(x1 + fw * 0.15), int(y1 + fh * 0.28), "yolo").clamped(size)


def detect_faces(image: Image.Image) -> list[Rect]:
    """YOLOv8 AnimeFace（Mac導入済み）で顔検出。使えない環境では空。"""
    try:
        from .lettering import detect_face_boxes
    except Exception:
        return []
    faces = [expand_face_to_head(b, image.size)
             for b in detect_face_boxes(image)]
    page_area = image.size[0] * image.size[1]
    faces = [f for f in faces if f.width * f.height <= page_area * 0.35]
    # 巨大な矩形が別の顔の中心を内包し面積が2.5倍超なら、髪の塊を
    # 顔と誤検出した重複とみなして落とす（実機コマ5の巨大顔）。
    # 本物の巨大クローズアップ単独なら内包する相手がいないので残る。
    faces = [
        f for f in faces
        if not any(
            g is not f
            and f.x0 <= (g.x0 + g.x1) / 2 <= f.x1
            and f.y0 <= (g.y0 + g.y1) / 2 <= f.y1
            and f.width * f.height > 2.5 * max(1, g.width * g.height)
            for g in faces)
    ]
    kept: list[Rect] = []
    for face in sorted(faces, key=lambda f: f.width * f.height):
        duplicate = False
        for other in kept:
            ix = max(0, min(face.x1, other.x1) - max(face.x0, other.x0))
            iy = max(0, min(face.y1, other.y1) - max(face.y0, other.y0))
            inter = ix * iy
            union = (face.width * face.height
                     + other.width * other.height - inter)
            if union and inter / union > 0.45:
                duplicate = True
                break
        if not duplicate:
            kept.append(face)
    return sorted(kept, key=lambda f: (f.y0, -f.x0))


# ---------------------------------------------------------------- recolor
def _hair_zone(shape, faces, top_center=0.30, top_radius=0.34):
    """髪ゾーン（楕円の頭頂部＋内縁が斜めに細る側帯）。

    旧矩形ゾーン（上58%全幅＋側帯）は水平・垂直の直線で切れるため、
    染まりの境目が矩形状に残った（実機ページ55・57）。頭頂部は楕円、
    側帯の内縁は下へ行くほど外へ寄せ、境目を頭の輪郭に沿わせる。
    """
    zone = np.zeros(shape, bool)
    for f in faces:
        if f.width <= 0 or f.height <= 0:
            continue
        ys, xs = np.mgrid[f.y0:f.y1, f.x0:f.x1]
        u = (xs - (f.x0 + f.x1) / 2) / max(f.width / 2, 1)
        v = (ys - f.y0) / max(f.height, 1)
        top = u ** 2 + ((v - top_center) / top_radius) ** 2 <= 1.0
        inner = 0.60 + 0.28 * np.clip(v - 0.35, 0, None)
        sides = (np.abs(u) >= inner) & (v >= 0.18) & (v <= 0.92)
        zone[f.y0:f.y1, f.x0:f.x1] |= top | sides
    return zone


def _zones(shape, faces):
    zone = _hair_zone(shape, faces)
    eye_zone = np.zeros(shape, bool)
    for f in faces:
        eye_zone[f.y0 + int(f.height * 0.34):f.y0 + int(f.height * 0.62),
                 f.x0 + int(f.width * 0.12):f.x1 - int(f.width * 0.12)] = True
    return zone, eye_zone


def _sat(a: np.ndarray) -> np.ndarray:
    mx = a.max(axis=2)
    return np.where(mx > 0, (mx - a.min(axis=2)) / np.maximum(mx, 1), 0)


def _skin_mask(a, faces) -> np.ndarray:
    """肌らしいピクセル（顔中央部）。髪への誤変換を防ぐために除外する。

    肌は暖色で明るく、顔矩形の中央（目より下・左右の帯の内側）に
    ある。髪の側帯と頭頂部は対象外にして、ロングヘアを消さない。
    モノクロページの肌は明るい無彩色なので、明るい髪の判定でも
    この中央部を除外する。
    """
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    sat = _sat(a)
    warm_skin = ((r > g) & (g > b) & (r - b > 18) & (lum > 105)
                 & (sat > 0.10) & (sat < 0.55))
    pale_skin = (sat <= 0.18) & (lum > 150)
    center = np.zeros(a.shape[:2], bool)
    for f in faces:
        sw = int(f.width * 0.20)
        center[f.y0 + int(f.height * 0.30):f.y1,
               f.x0 + sw:f.x1 - sw] = True
    return center & (warm_skin | pale_skin)


def _bright_hair(a, editable, faces, panel_mask=None) -> np.ndarray:
    """明るい髪（白髪・銀髪等、モノクロでは明るい無彩色）。

    背景と分けるため、頭頂部（矩形上42%）と左右の側帯だけを対象に
    し、顔中央の肌を除外する。さらに頭矩形の外縁に広く接する塊
    （背景）は除外する。線画に囲まれた髪の塊は外縁に接しにくい。
    """
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    zone = _hair_zone(a.shape[:2], faces, top_center=0.22, top_radius=0.26)
    bright = (editable & zone & (_sat(a) <= 0.22) & (lum >= 135)
              & (lum < 248) & ~_skin_mask(a, faces))
    if panel_mask is not None:
        # ページ余白やコマ外の背景を明るい髪と誤認しない。
        bright &= panel_mask
    bright = _drop_background_components(bright, faces)
    return _drop_smooth_background(a, bright)


def _drop_smooth_background(a, mask):
    """線画の少ない大きな明るい塊（背景のハロー）を落とす。

    楕円ゾーン内の灰色背景が明るい髪として桃色化し、頭の周りに
    ハロー状に残った（実機ページ59）。実候補校正: ハロー塊は
    面積11,742/21,522pxで暗線隣接率0.079/0.047、本物の明髪塊は
    隣接率0.115以上が大半。面積4,000px超かつ隣接率（輝度140未満、2px以内）0.12未満を落とす。
    """
    lum = a.mean(axis=2)
    dark = lum < 140
    adjacent = np.zeros_like(dark)
    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1),
                   (2, 0), (-2, 0), (0, 2), (0, -2)):
        adjacent |= np.roll(np.roll(dark, dy, axis=0), dx, axis=1)
    keep = np.zeros_like(mask)
    for x0, y0, x1, y1, area in _white_components(mask, min_area=40):
        block = mask[y0:y1, x0:x1]
        if area > 4000 and adjacent[y0:y1, x0:x1][block].mean() < 0.12:
            continue
        keep[y0:y1, x0:x1] |= block
    return keep


def _drop_background_components(mask, faces, area_ratio=0.18,
                                corner_threshold=0.45, band_width=0.62):
    """頭矩形の外縁に広く接する塊（背景）を落とす。

    背景は頭矩形の上端と左右端の両方に広く接する。髪の塊は
    頭の輪郭に沿うため、矩形の3辺に接することは少ない。
    頭矩形の上端に幅広く接する塊は背景帯。髪の塊は輪郭が
    丸く、上端いっぱいまで広がらない。
    """
    keep = np.zeros_like(mask)
    for x0, y0, x1, y1, area in _white_components(mask, min_area=40):
        owner = next((f for f in faces
                      if x0 < f.x1 and x1 > f.x0 and y0 < f.y1
                      and y1 > f.y0), None)
        if owner is None:
            continue
        touches = sum((y0 <= owner.y0 + 2, x0 <= owner.x0 + 2,
                       x1 >= owner.x1 - 2))
        # 背景は頭矩形の上両角まで埋める。髪は頭の丸みに沿い、
        # 上両角は空く。黒髪の大きな塊を落とさないための判定。
        cw = max(4, int(owner.width * 0.12))
        ch = max(4, int(owner.height * 0.12))
        corner_l = mask[owner.y0:owner.y0 + ch,
                        owner.x0:owner.x0 + cw].mean()
        corner_r = mask[owner.y0:owner.y0 + ch,
                        owner.x1 - cw:owner.x1].mean()
        if (touches >= 3 and corner_l > corner_threshold
                and corner_r > corner_threshold
                and area > owner.width * owner.height * area_ratio):
            continue
        if (y0 <= owner.y0 + 2 and (x1 - x0) > owner.width * band_width
                and corner_l > corner_threshold
                and corner_r > corner_threshold):
            continue
        # 頭矩形の下半分から始まる塊は服・下部の背景。髪の塊は
        # 頭頂部からつながるため、上端は矩形の上55%以内にある。
        if y0 > owner.y0 + owner.height * 0.55:
            continue
        keep[y0:y1, x0:x1] |= mask[y0:y1, x0:x1]
    return keep


def detect_hair(a, editable, faces, panel_mask=None) -> np.ndarray:
    """髪ピクセル（暖色・黒髪・明るい髪）。肌は除外する。"""
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    mx = a.max(axis=2)
    zone, _ = _zones(editable.shape, faces)
    warm = (r >= g - 2) & (g >= b - 8) & (r - b > 16) & (_sat(a) > 0.17)
    # モノクロ生成ページの黒髪: 無彩色で暗いピクセルも髪として拾う
    neutral_dark = (_sat(a) <= 0.18) & (mx < 115) & (lum < 105)
    dark = (editable & zone & (warm | neutral_dark)
            & (mx >= 8) & (mx < 205) & (lum < 168))
    if panel_mask is not None:
        dark &= panel_mask
    # 暗い背景（夜・影の壁）が頭矩形の帯に入ると髪色に誤変換
    # されていた。明るい髪と同じ塊判定で背景を落とす。黒髪の
    # 塊は大きいため面積閾値は明髪より緩める。巨大寄りの暗髪は
    # 頭矩形の上両角を6〜7割埋めるため、角占有率0.45では髪塊
    # 自体を背景と誤判定して染まりが部分的になった（実機ページ55）。
    # 暗髪は角0.80・帯幅0.88まで緩め、背景帯（角ほぼ全面・
    # 全幅）だけを落とす。
    dark = _drop_background_components(
        dark, faces, area_ratio=0.30,
        corner_threshold=0.80, band_width=0.88)
    return (dark | _bright_hair(a, editable, faces, panel_mask)) & ~_skin_mask(a, faces)


def detect_eyes(a, editable, faces) -> np.ndarray:
    """目の帯の中の青い虹彩。ハイライト（白）は残る。"""
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    _, eye_zone = _zones(editable.shape, faces)
    blue = (b > 55) & (b > r + 14) & (b > g + 4) & (_sat(a) > 0.20)
    # モノクロの黒目: 目の帯の中の暗い無彩色ピクセル
    dark_iris = (_sat(a) <= 0.25) & (a.max(axis=2) < 95)
    candidates = editable & eye_zone & (blue | dark_iris)
    # 虹彩サイズの小さな塊だけ残す（髪・服・背景の暗部を除外）
    keep = np.zeros(candidates.shape, bool)
    for x0, y0, x1, y1, area in _white_components(candidates, min_area=12):
        owner = next((f for f in faces
                      if f.x0 <= x0 and f.y0 <= y0 and x1 <= f.x1
                      and y1 <= f.y1), None)
        if owner is None:
            continue
        if (area <= owner.width * owner.height * 0.025
                and (x1 - x0) <= owner.width * 0.38
                and (y1 - y0) <= owner.height * 0.22):
            keep[y0:y1, x0:x1] |= candidates[y0:y1, x0:x1]
    return keep


def _hsv_rgb_single_hue(ht, s_new, v_new):
    h6 = (ht % 1.0) * 6.0
    i = int(h6) % 6
    f = h6 - int(h6)
    p = v_new * (1 - s_new)
    q = v_new * (1 - s_new * f)
    t = v_new * (1 - s_new * (1 - f))
    table = [(v_new, t, p), (q, v_new, p), (p, v_new, t),
             (p, q, v_new), (t, p, v_new), (v_new, p, q)]
    return np.stack(table[i], axis=1)


def _face_masks(mask, faces):
    """マスクを顔ごとに分ける。重なる矩形では各ピクセルを
    最も近い顔中心へ一意に割り当てる。

    巨大顔と通常顔の矩形が重なると、重なり部分が両方の明度
    正規化で二重に変換され、矩形状の境目が残っていた（実機）。
    一意割り当てで二重変換と境目をなくす。
    """
    if len(faces) <= 1:
        out = []
        for f in faces:
            m = np.zeros_like(mask)
            m[f.y0:f.y1, f.x0:f.x1] = mask[f.y0:f.y1, f.x0:f.x1]
            out.append(m)
        return out
    ys, xs = np.nonzero(mask)
    centers = np.array([[(f.x0 + f.x1) / 2, (f.y0 + f.y1) / 2]
                        for f in faces], dtype=float)
    # 矩形内にある顔だけを候補にし、中心距離（矩形サイズで正規化）
    # が最小の顔へ割り当てる。巨大矩形に吸われないようサイズで割る。
    dist = np.full((len(faces), len(xs)), np.inf)
    for i, f in enumerate(faces):
        inside = ((xs >= f.x0) & (xs < f.x1)
                  & (ys >= f.y0) & (ys < f.y1))
        scale = max(1.0, (f.width + f.height) / 2)
        d = np.hypot(xs - centers[i, 0], ys - centers[i, 1]) / scale
        dist[i] = np.where(inside, d, np.inf)
    owner = np.argmin(dist, axis=0)
    out = []
    for i in range(len(faces)):
        m = np.zeros_like(mask)
        sel = (owner == i) & np.isfinite(dist[i])
        m[ys[sel], xs[sel]] = True
        out.append(m)
    return out


def _feather_alpha(mask, faces, protect=None):
    """マスク縁のアルファ（内側1.0、外へ数pxで0）。境目の直線を消す。"""
    if not mask.any():
        return np.zeros(mask.shape, np.float32)
    dims = [min(f.width, f.height) for f in faces] or [100]
    radius = max(1.0, min(dims) * 0.012)
    img = Image.fromarray((mask * 255).astype(np.uint8))
    blurred = np.asarray(
        img.filter(ImageFilter.GaussianBlur(radius))).astype(np.float32) / 255
    alpha = np.clip((blurred - 0.05) / 0.8, 0, 1)
    if protect is not None:
        alpha = np.where(protect, 0, alpha)
    return alpha


def _apply_normalized(a, mask, faces, target, strength, rank_weight=0.7,
                      alpha=None, stats_mask=None):
    """指定色の色相・彩度を固定し、明度分布を顔ごとに正規化して適用。"""
    out = a.copy()
    if not mask.any():
        return out
    ht, st, vt = colorsys.rgb_to_hsv(*(c / 255 for c in target))
    # 縁ぼかしで広げた適用範囲の背景・肌ピクセルは、明度正規化の
    # 統計に入れない（入れると髪本体の仕上がりが暗く寄る）。
    stats = mask if stats_mask is None else stats_mask
    pooled = a[stats].max(axis=1) / 255.0
    pool_lo, pool_hi = np.percentile(pooled, [5, 95])
    stats_groups = _face_masks(stats, faces)
    for group, stats_group in zip(_face_masks(mask, faces), stats_groups):
        if not group.any():
            continue
        px = a[group] / 255.0
        mx = px.max(axis=1)
        stats_mx = (a[stats_group].max(axis=1) / 255.0
                    if stats_group.any() else pooled)
        lo, hi = (np.percentile(stats_mx, [5, 95])
                  if len(stats_mx) >= 30 else (pool_lo, pool_hi))
        t = (np.full_like(mx, 0.5) if hi - lo < 0.05
             else np.clip((mx - lo) / (hi - lo), 0, 1) ** 0.92)
        # 同値ピクセルは順位の中央に置く（ベタ塗りの黒髪が全部
        # 最下位になって暗く沈むのを防ぐ）。
        sorted_stats = np.sort(stats_mx)
        rank_t = ((np.searchsorted(sorted_stats, mx, side="left")
                   + np.searchsorted(sorted_stats, mx, side="right"))
                  / 2 / max(len(stats_mx), 1))
        t = rank_weight * rank_t + (1 - rank_weight) * t
        v_new = np.clip(vt * (0.28 + 0.85 * t), 0.02, 1.0)
        v_new = np.maximum(v_new, 0.03 + 0.10 * t)
        s_new = np.full_like(mx, st)
        s_new = s_new * (1 - 0.30 * np.clip((t - 0.90) / 0.10, 0, 1))
        new = _hsv_rgb_single_hue(ht, s_new, v_new)
        weight = np.full(len(px), strength, np.float32)
        if alpha is not None:
            weight = weight * alpha[group]
        out[group] = np.clip(
            (px * (1 - weight[:, None]) + new * weight[:, None]) * 255,
            0, 255)
    return out


def color_dispersion(image: Image.Image, masks) -> dict:
    """顔ごとの平均色とばらつき（統一性の指標。小さいほど統一）。"""
    a = np.asarray(image.convert("RGB")).astype(float)
    means = [a[m].mean(axis=0) if m.any() else None for m in masks]
    present = [m for m in means if m is not None]
    result = {"means": [None if m is None else [round(float(c), 1) for c in m]
                        for m in means],
              "std": None, "max_pair_dist": None}
    if len(present) >= 2:
        arr = np.array(present)
        result["std"] = [round(float(c), 2) for c in arr.std(axis=0)]
        result["max_pair_dist"] = round(max(
            float(np.linalg.norm(arr[i] - arr[j]))
            for i in range(len(arr)) for j in range(i)), 2)
    return result


@dataclass
class FaceSwapResult:
    image: Image.Image
    metrics: dict = field(default_factory=dict)


def apply_face_swap(image: Image.Image, faces: list[Rect],
                    hair_color, eye_color,
                    hair_strength: float = 1.0,
                    eye_strength: float = 1.0) -> FaceSwapResult:
    """髪色・目の色を変更。顔矩形の外と吹き出しは無変更を保証する。"""
    for name, s in (("hair_strength", hair_strength),
                    ("eye_strength", eye_strength)):
        if not 0.0 <= s <= 1.0:
            raise ValueError(f"{name} must be 0..1, got {s}")
    img = image.convert("RGB")
    faces = [f.clamped(img.size) for f in faces
             if f.width > 4 and f.height > 4]
    if not faces:
        raise ValueError("顔矩形がありません（検出するか手動で指定してください）")
    panels = detect_panels(img)
    protect = protection_mask(img, panels)
    editable = head_mask(img.size, faces, protect)
    a = np.asarray(img).astype(np.float32)
    eye_mask = detect_eyes(a, editable, faces)
    panel_mask = np.zeros(editable.shape, bool)
    for panel in panels:
        panel_mask[panel.y0:panel.y1, panel.x0:panel.x1] = True
    hair_mask = detect_hair(a, editable, faces, panel_mask) & ~eye_mask
    hair_alpha = _feather_alpha(hair_mask, faces, protect)
    hair_apply = hair_mask | ((hair_alpha > 0.02) & editable)
    out = _apply_normalized(a, hair_apply, faces,
                            parse_color(hair_color), hair_strength,
                            alpha=hair_alpha, stats_mask=hair_mask)
    out = _apply_normalized(out, eye_mask, faces,
                            parse_color(eye_color), eye_strength,
                            rank_weight=1.0)
    out[~editable] = a[~editable]  # 範囲外は元画像で上書きし保証する
    result = Image.fromarray(out.astype(np.uint8))
    changed = np.any(a != out, axis=2)
    metrics = {
        "faces": len(faces),
        "panels": len(panels),
        "hair_px": int(hair_mask.sum()),
        "eye_px": int(eye_mask.sum()),
        "changed_px": int(changed.sum()),
        "changed_ratio": round(float(changed.mean()), 6),
        "outside_unchanged_ratio": round(
            float((~changed[~editable]).mean()), 6),
        "protected_px": int(protect.sum()),
        "protected_changed_px": int(changed[protect].sum()),
        "hair_dispersion": color_dispersion(
            result, _face_masks(hair_mask, faces)),
        "eye_dispersion": color_dispersion(
            result, _face_masks(eye_mask, faces)),
        "hair_color": to_hex(parse_color(hair_color)),
        "eye_color": to_hex(parse_color(eye_color)),
    }
    return FaceSwapResult(image=result, metrics=metrics)


# ------------------------------------------------- reference illustration
def _dominant_color(a: np.ndarray, mask: np.ndarray):
    if not mask.any():
        return None, 0
    px = a[mask]
    # 彩度の高いピクセルを優先して中央値を取る（陰影・ハイライトを除く）
    mx, mn = px.max(axis=1), px.min(axis=1)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1), 0)
    keep = sat >= np.percentile(sat, 60)
    median = np.median(px[keep], axis=0)
    return to_hex(median), int(mask.sum())


def extract_reference_attributes(image: Image.Image) -> dict:
    """参照イラストから髪色・目の色を抽出する（ヒロイン変更の入力）。

    顔検出できればその矩形、できなければ中央上部を頭とみなす。
    モノクロ参照では色が取れないため、その旨を返す。
    """
    img = image.convert("RGB")
    faces = detect_faces(img)
    if not faces:
        w, h = img.size
        faces = [Rect(int(w * 0.22), int(h * 0.02),
                      int(w * 0.78), int(h * 0.62), "assumed")]
    editable = head_mask(img.size, faces,
                         np.zeros((img.size[1], img.size[0]), bool))
    a = np.asarray(img).astype(np.float32)
    zone, eye_zone = _zones(editable.shape, faces)
    sat = _sat(a)
    lum = 0.299 * a[:, :, 0] + 0.587 * a[:, :, 1] + 0.114 * a[:, :, 2]
    hair_candidates = editable & zone & (sat > 0.12) & (lum < 200)
    eye_candidates = editable & eye_zone & (sat > 0.35)
    hair_color, hair_px = _dominant_color(a, hair_candidates)
    eye_color, eye_px = _dominant_color(a, eye_candidates)
    return {
        "hair_color": hair_color,
        "eye_color": eye_color,
        "hair_px": hair_px,
        "eye_px": eye_px,
        "faces": [f.to_dict() for f in faces],
        "note": ("色を抽出しました" if hair_color else
                 "参照から色を抽出できませんでした（モノクロ等）"),
    }
