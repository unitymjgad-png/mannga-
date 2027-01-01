import json
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageOps

from .lettering import (
    PAGE_SIZE,
    bubble_metrics,
    dedupe_dialogues,
    detect_face_boxes,
    draw_dialogue,
    draw_sfx,
    load_font,
)


@dataclass(frozen=True)
class PanelFrame:
    x: int
    y: int
    width: int
    height: int


def _read_dynamic_templates() -> Dict[str, List[PanelFrame]]:
    template_path = Path(__file__).with_name("layout_templates.json")
    with template_path.open("r", encoding="utf-8") as template_file:
        templates = json.load(template_file)
    return {
        template_id: [PanelFrame(**frame) for frame in frames]
        for template_id, frames in templates.items()
    }


TEMPLATES: Dict[str, List[PanelFrame]] = {
    "4-grid": [
        PanelFrame(620, 40, 540, 730),
        PanelFrame(40, 40, 540, 730),
        PanelFrame(620, 830, 540, 730),
        PanelFrame(40, 830, 540, 730),
    ],
    "story-vertical": [
        PanelFrame(40, 40, 1120, 500),
        PanelFrame(40, 580, 1120, 300),
        PanelFrame(40, 920, 1120, 300),
        PanelFrame(40, 1260, 1120, 300),
    ],
    "featured": [
        PanelFrame(40, 40, 1120, 850),
        PanelFrame(820, 930, 340, 630),
        PanelFrame(430, 930, 350, 630),
        PanelFrame(40, 930, 350, 630),
    ],
    # 参考作品の型だけを抽出: 全幅3段・低密度で中段をやや大きくする。
    # 構図・セリフ・キャラは使わない（数値的な密度・段構成のみ）。
    "3-row-large": [
        PanelFrame(40, 40, 1120, 480),
        PanelFrame(40, 560, 1120, 520),
        PanelFrame(40, 1120, 1120, 440),
    ],
    # 参考作品の型だけを抽出: 上段は小さく密度を上げ、下段の大コマで
    # 山場を受ける緩急（密度の落差）を作る。
    "climax-bottom": [
        PanelFrame(620, 40, 540, 360),
        PanelFrame(40, 40, 540, 360),
        PanelFrame(40, 440, 1120, 360),
        PanelFrame(40, 840, 1120, 720),
    ],
    **_read_dynamic_templates(),
}

BREAKOUT_SCALE = 1.08
# はみ出しが上のコマを覆いすぎないよう、上方向のはみ出し上限（px）
BREAKOUT_TOP_OVERFLOW = 48
PAGE_MARGIN = 40


def choose_template(panel_count: int, requested: str = "") -> str:
    if panel_count > 7:
        raise ValueError("1ページのコマ数は7コマまでです")
    if requested in TEMPLATES:
        requested_is_dynamic = requested.startswith("dynamic-")
        requested_count = len(TEMPLATES[requested])
        if requested_count == panel_count or (
            not requested_is_dynamic and requested_count >= panel_count
        ):
            return requested
    if 5 <= panel_count <= 7:
        return "dynamic-{}".format(panel_count)
    if panel_count <= 3:
        return "featured"
    return "4-grid"


def dialogue_text_length(panel: Dict) -> int:
    """コマ内セリフの総文字数。吹き出し面積の目安に使う。"""
    dialogue = panel.get("dialogue") or panel.get("draft_dialogue") or []
    total = 0
    for item in dialogue:
        if isinstance(item, dict):
            total += len(str(item.get("text", "") or ""))
        else:
            total += len(str(item or ""))
    return total


def dialogue_weight(panel: Dict) -> float:
    """セリフ量によるコマ拡大倍率。長文ほど吹き出し面積を確保する。

    漫画では長めの文章に合わせてコマ自体を大きくする（横型・縦型の
    変更も含む）。10字以下は等倍、100字以上で1.6倍を上限とする。
    """
    chars = dialogue_text_length(panel)
    if chars <= 10:
        return 1.0
    return min(1.6, 1.0 + (chars - 10) * 0.008)


def panel_importance(panel: Dict) -> float:
    """コマの重要度。見せ場ほど大きく、間・転換ほど小さくする目安。"""
    weight = {"large": 1.6, "medium": 1.15, "normal": 1.0, "small": 0.7}.get(
        panel.get("size", "normal"), 1.0)
    if panel.get("effect") in {"breakout", "bleed"}:
        weight *= 1.25
    if panel.get("composition") in {"wide_shot", "action_blur"}:
        weight *= 1.1
    if panel.get("transition") in {"scene_change", "time_skip", "flashback"}:
        weight *= 0.85
    dialogue = panel.get("dialogue") or panel.get("draft_dialogue") or []
    if len(dialogue) >= 2:
        weight *= 1.1
    weight *= dialogue_weight(panel)
    return weight


def weighted_frames(frames: List[PanelFrame], panels: List[Dict]) -> List[PanelFrame]:
    """重要度でコマ枠の大きさを調整する。段の合計高さ・幅と読み順は保つ。

    同じ段（yが同じ）のコマは幅を、段同士は高さを重要度で配分し直す。
    極端にならないよう倍率は0.75〜1.35に制限する。
    """
    if len(frames) != len(panels) or len(frames) < 2:
        return list(frames)
    weights = [panel_importance(panel) for panel in panels]
    # 長文セリフのコマは通常より大きく広げてよい（吹き出し面積の確保）
    caps = [1.6 if dialogue_text_length(panel) >= 40 else 1.35
            for panel in panels]
    rows: Dict[int, List[int]] = {}
    for index, frame in enumerate(frames):
        rows.setdefault(frame.y, []).append(index)
    row_ys = sorted(rows)
    # 段の高さを重要度平均で配分（段間の隙間は元のまま）
    total_height = sum(frames[rows[y][0]].height for y in row_ys)
    row_weights = []
    for y in row_ys:
        members = rows[y]
        base = frames[members[0]].height
        avg = sum(weights[i] for i in members) / len(members)
        row_cap = max(caps[i] for i in members)
        row_weights.append(base * min(row_cap, max(0.75, avg)))
    scale = total_height / sum(row_weights)
    result: List[Optional[PanelFrame]] = [None] * len(frames)
    y_cursor = row_ys[0]
    for row_index, y in enumerate(row_ys):
        members = rows[y]
        height = int(round(row_weights[row_index] * scale))
        if row_index == len(row_ys) - 1:
            height = frames[members[0]].y + frames[members[0]].height - y_cursor
        # 段内の幅配分。右から左の並び（x降順が読み順）を保つ
        total_width = sum(frames[i].width for i in members)
        left_edge = min(frames[i].x for i in members)
        right_edge = max(frames[i].x + frames[i].width for i in members)
        gaps = (right_edge - left_edge) - total_width
        raw = [frames[i].width * min(caps[i], max(0.75, weights[i]))
               for i in members]
        width_scale = total_width / sum(raw)
        widths = [max(80, int(round(value * width_scale))) for value in raw]
        widths[-1] += total_width - sum(widths)
        x_cursor = right_edge
        for position, index in enumerate(members):
            width = widths[position]
            x_cursor -= width
            result[index] = PanelFrame(x_cursor, y_cursor, width, height)
            x_cursor -= gaps // max(1, len(members) - 1) if len(members) > 1 else 0
        next_y = row_ys[row_index + 1] if row_index + 1 < len(row_ys) else None
        if next_y is not None:
            gap = next_y - (y + frames[members[0]].height)
            y_cursor += height + gap
    return [frame for frame in result if frame is not None]


def reshape_frames(frames: List[PanelFrame], panels: List[Dict]) -> List[PanelFrame]:
    """セリフ長に合わせてコマの形を変える（layout-balloon-design.md段階4）。

    61字以上のコマは段を全幅1コマ（横型）にし、同じ段の他コマは
    次の段へ送る。36〜60字のコマを含む段は高さを増やして縦型に寄せる。
    長文がなければ現行と同一結果を返す。読み順（右上→左下）と
    ページ内の総高さは保つ。breakout/bleedコマは対象外。
    """
    if len(frames) != len(panels) or len(frames) < 2:
        return list(frames)
    chars = [dialogue_text_length(panel) for panel in panels]
    if max(chars, default=0) < 36:
        return list(frames)
    rows: Dict[int, List[int]] = {}
    for index, frame in enumerate(frames):
        rows.setdefault(frame.y, []).append(index)
    # 段の組み替え: 長文コマを単独段に切り出す
    new_rows: List[List[int]] = []
    row_base_height: List[int] = []
    for y in sorted(rows):
        members = rows[y]
        base_height = frames[members[0]].height
        long_members = [
            i for i in members
            if chars[i] >= 61 and not _is_breakout(panels[i])
            and panels[i].get("effect") != "bleed"
        ]
        if not long_members or len(members) == 1:
            new_rows.append(members)
            row_base_height.append(base_height)
            continue
        rest = [i for i in members if i not in long_members]
        # 読み順を保つ: 長文コマの位置で段を割る
        pending: List[int] = []
        for i in members:
            if i in long_members:
                if pending:
                    new_rows.append(pending)
                    row_base_height.append(base_height)
                    pending = []
                new_rows.append([i])
                row_base_height.append(base_height)
            else:
                pending.append(i)
        if pending:
            new_rows.append(pending)
            row_base_height.append(base_height)
    # 高さ配分: 36字以上を含む段を高く、総高さは元の合計に正規化
    top = min(frame.y for frame in frames)
    bottom = max(frame.y + frame.height for frame in frames)
    gaps_total = (bottom - top) - sum(
        frames[rows[y][0]].height for y in rows
    )
    available = (bottom - top) - max(0, gaps_total) - 12 * max(0, len(new_rows) - len(rows))
    weights = []
    for members, base in zip(new_rows, row_base_height):
        boost = 1.0
        if any(chars[i] >= 61 for i in members):
            boost = 1.2
        elif any(chars[i] >= 36 for i in members):
            boost = 1.25
        weights.append(base * boost)
    scale = available / sum(weights)
    left_edge = min(frame.x for frame in frames)
    right_edge = max(frame.x + frame.width for frame in frames)
    result: List[Optional[PanelFrame]] = [None] * len(frames)
    y_cursor = top
    for row_index, members in enumerate(new_rows):
        if row_index == len(new_rows) - 1:
            height = bottom - y_cursor
        else:
            height = max(120, int(round(weights[row_index] * scale)))
        total_width = right_edge - left_edge
        gap = 12 if len(members) > 1 else 0
        inner = total_width - gap * (len(members) - 1)
        raw = [frames[i].width for i in members]
        widths = [max(80, int(round(inner * w / sum(raw)))) for w in raw]
        widths[-1] += inner - sum(widths)
        x_cursor = right_edge
        for position, index in enumerate(members):
            width = widths[position]
            x_cursor -= width
            result[index] = PanelFrame(x_cursor, y_cursor, width, height)
            x_cursor -= gap
        y_cursor += height + 12
    return [frame for frame in result if frame is not None]


PROPOSAL_LABELS = {
    "A": "標準",
    "B": "セリフ優先",
    "C": "見せ場優先",
}


def recommended_proposal(panels: List[Dict]) -> str:
    """未選択時の既定案。長文セリフがあればセリフ優先（B）、なければ標準（A）。

    設計書は未選択時Aだが、現行の生成・合成はreshape込み（B相当）が
    既定のため、長文ページで既定をAへ落とすと吹き出しが痩せる。
    長文の有無で既定を切り替えて現行挙動を保つ。
    """
    chars = [dialogue_text_length(panel) for panel in panels]
    return "B" if chars and max(chars) >= 36 else "A"


def _reading_order_score(frames: List[PanelFrame]) -> float:
    """読み順（右上→左下）とコマ順が一致する割合を百分率で返す。"""
    pairs = correct = 0
    for i in range(len(frames)):
        for j in range(i + 1, len(frames)):
            a, b = frames[i], frames[j]
            pairs += 1
            same_row = abs(a.y - b.y) < min(a.height, b.height) / 2
            if same_row:
                correct += 1 if a.x > b.x else 0
            else:
                correct += 1 if a.y < b.y else 0
    return round(100.0 * correct / pairs, 1) if pairs else 100.0


def proposal_metrics(frames: List[PanelFrame], panels: List[Dict]) -> Dict:
    """案の指標。顔被りは生成前で顔位置未定のため不明と明記する。"""
    occupancies = []
    fonts = []
    overcrowded = 0
    for frame, panel in zip(frames, panels):
        dialogues = panel.get("dialogue") or panel.get("draft_dialogue") or []
        metrics = bubble_metrics(
            [d for d in dialogues if isinstance(d, dict)],
            frame.width, frame.height)
        occupancies.append(metrics["occupancy"])
        if metrics["min_font_size"] is not None:
            fonts.append(metrics["min_font_size"])
        if metrics["overcrowded"]:
            overcrowded += 1
    return {
        "max_occupancy": max(occupancies) if occupancies else 0.0,
        "min_font_size": min(fonts) if fonts else None,
        "overcrowded_panels": overcrowded,
        "reading_order_score": _reading_order_score(frames),
        "face_cover": "unknown",
    }


def frames_for_proposal(
    panels: List[Dict], template_id: str = "", proposal: str = ""
) -> List[PanelFrame]:
    """レイアウト案A/B/Cのコマ枠を返す（layout-balloon-design.md段階5）。

    A標準: 重要度加重のみ。Bセリフ優先: 形変更（61字以上全幅1段・
    36字以上縦型寄せ）＋重要度加重。C見せ場優先: 最重要コマを最大化し
    他を圧縮（セリフは吹き出し分割で吸収する前提）。
    """
    template_id = choose_template(len(panels), template_id)
    base = list(TEMPLATES[template_id][:len(panels)])
    proposal = proposal if proposal in PROPOSAL_LABELS else recommended_proposal(panels)
    if proposal == "A":
        return weighted_frames(base, panels)
    if proposal == "B":
        return weighted_frames(reshape_frames(base, panels), panels)
    # C: 最重要コマだけ large、他は small にして加重配分する。
    # セリフ量の加重は見せ場を痩せさせるため外す。
    importances = [panel_importance(panel) for panel in panels]
    featured = max(range(len(panels)), key=lambda i: importances[i]) if panels else -1
    copies = []
    for index, panel in enumerate(panels):
        copy = dict(panel)
        copy["size"] = "large" if index == featured else "small"
        copy["dialogue"] = []
        copy["draft_dialogue"] = []
        copies.append(copy)
    return weighted_frames(base, copies)


def layout_proposals(panels: List[Dict], template_id: str = "") -> List[Dict]:
    """3案のフレーム座標と指標を返す。生成前（ネーム確認）で選ぶ。"""
    template_id = choose_template(len(panels), template_id)
    recommended = recommended_proposal(panels)
    proposals = []
    for proposal_id, label in PROPOSAL_LABELS.items():
        frames = frames_for_proposal(panels, template_id, proposal_id)
        proposals.append({
            "id": proposal_id,
            "label": label,
            "recommended": proposal_id == recommended,
            "frames": [
                {"x": f.x, "y": f.y, "width": f.width, "height": f.height}
                for f in frames
            ],
            "metrics": proposal_metrics(frames, panels),
        })
    return proposals


def _frame_box(frame: PanelFrame) -> Tuple[int, int, int, int]:
    return (frame.x, frame.y, frame.x + frame.width, frame.y + frame.height)


def _is_breakout(panel: Dict) -> bool:
    # 大コマというだけで切り抜き重ねをすると人物が二重に見えるため、
    # 明示的に breakout 指定されたコマだけに限定する
    return panel.get("effect") == "breakout"


def _draw_page_title(image: Image.Image, scenario: Dict) -> None:
    title = str(scenario.get("title", ""))
    if title:
        ImageDraw.Draw(image).text(
            (20, 4),
            title,
            font=load_font(34, bold=True),
            fill="#111111",
        )


def _bleed_box(frame: PanelFrame) -> Tuple[int, int, int, int]:
    x0 = 0 if frame.x <= PAGE_MARGIN else frame.x
    y0 = 0 if frame.y <= 64 else frame.y
    x1 = (
        PAGE_SIZE[0]
        if frame.x + frame.width >= PAGE_SIZE[0] - PAGE_MARGIN
        else frame.x + frame.width
    )
    y1 = (
        PAGE_SIZE[1]
        if frame.y + frame.height >= PAGE_SIZE[1] - PAGE_MARGIN
        else frame.y + frame.height
    )
    return (x0, y0, x1, y1)


def _open_panel_image(path: Path) -> Image.Image:
    with Image.open(path) as source:
        return source.convert("RGBA")


def _load_background_removal():
    """rembgが無い環境では (None, None)。はみ出し演出だけ落として
    通常コマで描く（生成済みコマを丸ごと失敗にしない）。"""
    try:
        from rembg import new_session, remove
    except ImportError:
        return None, None
    return remove, new_session(model_name="u2net")


def _remove_background(
    image: Image.Image,
    remove,
    session,
) -> Image.Image:
    result = remove(image, session=session)
    if isinstance(result, bytes):
        with Image.open(BytesIO(result)) as cutout:
            return cutout.convert("RGBA")
    return result.convert("RGBA")


def _fit_window_start(visible: float, span_start: float, span_end: float,
                      default_centering: float) -> float:
    """切り抜き窓の開始位置。顔の範囲が窓に収まる位置を優先する。"""
    excess = 1.0 - visible
    if excess <= 0:
        return 0.0
    default_start = default_centering * excess
    # 範囲全体が窓に入るなら、既定位置に最も近い収まる位置を選ぶ。
    low = span_end - visible
    high = span_start
    if low <= high:
        return min(max(default_start, low), high)
    # 入り切らない場合は範囲の中心に窓を合わせる。
    center_start = (span_start + span_end) / 2.0 - visible / 2.0
    return min(max(center_start, 0.0), excess)


def _fit_centering(source: Image.Image, width: int, height: int,
                   faces=None) -> Tuple[float, float]:
    """切り抜き中心。顔（＋髪の余白）が切れない位置へ寄せる。

    固定中心0.35では、顔が上寄りのコマを横長枠へ入れると頭が
    切れた（実機目視）。顔検出がある場合は顔範囲を優先する。
    """
    width = max(1, width)
    height = max(1, height)
    source_ratio = source.width / max(1, source.height)
    target_ratio = width / height
    if not faces:
        return (0.5, 0.35)
    if source_ratio > target_ratio:
        visible = target_ratio / source_ratio
        span_start = min(f[0] - 0.15 * (f[2] - f[0]) for f in faces)
        span_end = max(f[2] + 0.15 * (f[2] - f[0]) for f in faces)
        start = _fit_window_start(visible, span_start, span_end, 0.5)
        return (start / (1.0 - visible) if visible < 1 else 0.5, 0.35)
    visible = source_ratio / target_ratio
    # 髪は顔ボックスの上にあるため、上側に顔高さの7割分の余白を取る。
    span_start = min(f[1] - 0.7 * (f[3] - f[1]) for f in faces)
    span_end = max(f[3] + 0.2 * (f[3] - f[1]) for f in faces)
    start = _fit_window_start(visible, span_start, span_end, 0.35)
    return (0.5, start / (1.0 - visible) if visible < 1 else 0.35)


def _fit_image(source: Image.Image, width: int, height: int,
               faces=None) -> Image.Image:
    # コマ枠を白帯なしで埋める（切り抜き配置）。顔が切れないよう
    # 顔検出で切り抜き位置を寄せる。
    if faces is None:
        try:
            faces = detect_face_boxes(source)
        except Exception:
            faces = []
    return ImageOps.fit(
        source,
        (max(1, width), max(1, height)),
        method=Image.Resampling.LANCZOS,
        centering=_fit_centering(source, width, height, faces),
    )


def _fit_transform(
    source: Image.Image, width: int, height: int, faces=None
) -> Tuple[float, float, float]:
    """_fit_image の拡大率と切り抜き開始位置（正規化座標）を返す。

    顔ボックスなどの正規化座標を、切り抜き後の位置へ変換するために使う。
    戻り値は (scale_x, offset_x, offset_y)。y方向の拡大率は
    scale_x * source.height / source.width * width / height で求まるため、
    ここでは x 基準の値だけを返す。
    """
    width = max(1, width)
    height = max(1, height)
    source_ratio = source.width / max(1, source.height)
    target_ratio = width / height
    centering_x, centering_y = _fit_centering(source, width, height, faces)
    if source_ratio > target_ratio:
        # 横が余る: 高さ基準で拡大し、左右を切り抜く
        visible = target_ratio / source_ratio
        return (1.0 / visible, centering_x * (1.0 - visible), 0.0)
    # 縦が余る: 幅基準で拡大し、上下を切り抜く
    visible = source_ratio / target_ratio
    return (1.0, 0.0, centering_y * (1.0 - visible))


def _paint_base_panel(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    frame: PanelFrame,
    panel: Dict,
    panel_image: Optional[Image.Image] = None,
) -> List[Tuple[int, int, int, int]]:
    box = _frame_box(frame)
    effect = panel.get("effect", "none")
    breakout = _is_breakout(panel)
    if effect == "bleed":
        bleed_box = _bleed_box(frame)
        draw.rectangle(bleed_box, fill="white")
        if panel_image:
            fitted = ImageOps.fit(
                panel_image,
                (bleed_box[2] - bleed_box[0], bleed_box[3] - bleed_box[1]),
                method=Image.Resampling.LANCZOS,
            )
            image.paste(fitted, (bleed_box[0], bleed_box[1]), fitted)
        return []

    if breakout:
        draw.rectangle(box, fill="white")
    else:
        draw.rectangle(box, fill="white", outline="#111111", width=5)
    face_boxes = []
    if panel_image:
        normalized_faces = []
        if panel_image.mode == "RGBA":
            try:
                normalized_faces = detect_face_boxes(panel_image)
            except Exception:
                normalized_faces = []
        fitted = _fit_image(panel_image, frame.width - 10, frame.height - 10,
                            faces=normalized_faces)
        paste_x = frame.x + (frame.width - fitted.width) // 2
        paste_y = frame.y + (frame.height - fitted.height) // 2
        image.paste(fitted, (paste_x, paste_y), fitted)
        if breakout:
            # はみ出し切り抜きを重ねるため、土台側の人物が二重に見えないよう
            # 背景を白くフェードさせる
            fade = Image.new("RGBA", (frame.width - 10, frame.height - 10), (255, 255, 255, 150))
            image.paste(fade, (paste_x, paste_y), fade)
        if panel_image.mode == "RGBA":
            scale_x, offset_x, offset_y = _fit_transform(
                panel_image, fitted.width, fitted.height,
                faces=normalized_faces,
            )
            source_ratio = panel_image.width / max(1, panel_image.height)
            target_ratio = fitted.width / max(1, fitted.height)
            scale_y = scale_x * source_ratio / target_ratio
            face_boxes = [
                (
                    paste_x + int((left - offset_x) * scale_x * fitted.width),
                    paste_y + int((top - offset_y) * scale_y * fitted.height),
                    paste_x + int((right - offset_x) * scale_x * fitted.width),
                    paste_y + int((bottom - offset_y) * scale_y * fitted.height),
                )
                for left, top, right, bottom in normalized_faces
            ]
    return face_boxes


def _draw_placeholder_content(
    draw: ImageDraw.ImageDraw,
    frame: PanelFrame,
    panel: Dict,
    panel_no: int,
) -> None:
    number_font = load_font(30, bold=True)
    label_font = load_font(22)
    draw.ellipse(
        (frame.x + 12, frame.y + 12, frame.x + 58, frame.y + 58),
        fill="#111111",
    )
    draw.text(
        (frame.x + 25, frame.y + 16),
        str(panel_no),
        font=number_font,
        fill="white",
    )
    text = "\n".join(
        "{}: {}".format(label, panel[key])
        for label, key in (
            ("場面", "scene"),
            ("動作", "action"),
            ("表情", "expression"),
        )
        if panel.get(key)
    )
    y = frame.y + 76
    for line in text.splitlines()[:5]:
        draw.text((frame.x + 20, y), line, font=label_font, fill="#555555")
        y += 30


def render_placeholder_page(
    scenario: Dict,
    template_id: str,
    output_path: Path,
    proposal: str = "",
) -> str:
    panels = scenario["pages"][0]["panels"] if scenario.get("pages") else []
    template_id = choose_template(len(panels), template_id)
    if proposal in PROPOSAL_LABELS:
        frames = frames_for_proposal(panels, template_id, proposal)
    else:
        frames = TEMPLATES[template_id]
        if template_id.startswith("dynamic-"):
            frames = weighted_frames(reshape_frames(frames, panels), panels)
    image = Image.new("RGBA", PAGE_SIZE, "#f7f2e8")
    _draw_page_title(image, scenario)
    draw = ImageDraw.Draw(image)
    dialogue_tasks = []

    for index, panel in enumerate(panels):
        frame = frames[index]
        box = _bleed_box(frame) if panel.get("effect") == "bleed" else _frame_box(frame)
        if _is_breakout(panel) or panel.get("effect") == "bleed":
            draw.rectangle(box, fill="white")
        else:
            draw.rectangle(box, fill="white", outline="#111111", width=5)
        _draw_placeholder_content(draw, frame, panel, index + 1)
        dialogue_tasks.append((panel, frame, []))

    for panel, frame, face_boxes in dialogue_tasks:
        occupied = draw_dialogue(
            draw,
            (frame.x, frame.y, frame.width, frame.height),
            panel.get("dialogue") or panel.get("draft_dialogue", []),
            face_boxes,
            panel.get("characters", []),
        )
        draw_sfx(
            draw,
            (frame.x, frame.y, frame.width, frame.height),
            panel.get("sfx", ""),
            (panel.get("sfx_x"), panel.get("sfx_y")),
            avoid_boxes=list(face_boxes) + list(occupied or []),
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.convert("RGB").save(output_path, "PNG")
    return str(output_path)


def render_generated_page(
    scenario: Dict,
    template_id: str,
    panel_images: List[Dict],
    output_path: Path,
    proposal: str = "",
) -> str:
    panels = scenario["pages"][0]["panels"] if scenario.get("pages") else []
    template_id = choose_template(len(panels), template_id)
    if proposal in PROPOSAL_LABELS:
        frames = frames_for_proposal(panels, template_id, proposal)
    else:
        frames = TEMPLATES[template_id]
        if template_id.startswith("dynamic-"):
            frames = weighted_frames(reshape_frames(frames, panels), panels)
    image = Image.new("RGBA", PAGE_SIZE, "#f7f2e8")
    _draw_page_title(image, scenario)
    draw = ImageDraw.Draw(image)
    images_by_number = {
        panel["panel_no"]: _open_panel_image(Path(panel["image_path"]))
        for panel in panel_images
        if Path(panel["image_path"]).exists()
    }
    needs_cutout = any(
        index in images_by_number and _is_breakout(panel)
        for index, panel in enumerate(panels, start=1)
    )
    remove = session = None
    overlays = []
    dialogue_tasks = []
    try:
        if needs_cutout:
            remove, session = _load_background_removal()
        for index, panel in enumerate(panels):
            frame = frames[index]
            panel_image = images_by_number.get(index + 1)
            if panel_image and _is_breakout(panel) and remove is not None:
                cutout = _remove_background(panel_image, remove, session)
                # はみ出し用切り抜きは人物全体を残すため contain のまま
                target = ImageOps.contain(
                    cutout,
                    (frame.width, frame.height),
                    Image.Resampling.LANCZOS,
                )
                target = target.resize(
                    (
                        max(1, int(target.width * BREAKOUT_SCALE)),
                        max(1, int(target.height * BREAKOUT_SCALE)),
                    ),
                    Image.Resampling.LANCZOS,
                )
                overlays.append(
                    (
                        target,
                        (
                            frame.x + (frame.width - target.width) // 2,
                            max(
                                frame.y - BREAKOUT_TOP_OVERFLOW,
                                frame.y + (frame.height - target.height) // 2,
                            ),
                        ),
                        True,
                        None,
                    )
                )
            if panel.get("effect") == "bleed" and panel_image:
                bleed_box = _bleed_box(frame)
                overlays.append(
                    (
                        panel_image,
                        bleed_box[:2],
                        False,
                        (bleed_box[2] - bleed_box[0], bleed_box[3] - bleed_box[1]),
                    )
                )
                face_boxes = []
            else:
                base_panel = panel
                if _is_breakout(panel) and remove is None:
                    base_panel = {**panel, "effect": "none"}
                face_boxes = _paint_base_panel(
                    image, draw, frame, base_panel, panel_image)
            dialogue_tasks.append((panel, frame, face_boxes))

        for overlay, position, has_alpha, target_size in overlays:
            if has_alpha:
                image.paste(overlay, position, overlay)
            else:
                fitted = ImageOps.fit(
                    overlay,
                    target_size,
                    method=Image.Resampling.LANCZOS,
                )
                image.paste(fitted, position, fitted if fitted.mode == "RGBA" else None)

        draw = ImageDraw.Draw(image)
        # 重複除去は同一コマ内と直前コマまでに限る。ページ全体で除くと
        # 山場で名前を呼び直す等の意図的な繰り返しまで消え、最終コマの
        # 吹き出しが消失した（2027-01-01 2ページ検証）。
        prev_panel_texts = set()
        prev_sfx = ""
        prev_bubble_center = None
        for panel, frame, face_boxes in dialogue_tasks:
            # 輝度判定用に吹き出しを描く前のコマ画像を切り取る
            panel_background = image.crop(
                (frame.x, frame.y, frame.x + frame.width, frame.y + frame.height)
            ).convert("RGB")
            occupied = draw_dialogue(
                draw,
                (frame.x, frame.y, frame.width, frame.height),
                dedupe_dialogues(panel.get("dialogue", []),
                                 set(prev_panel_texts)),
                face_boxes,
                panel.get("characters", []),
                panel_background=panel_background,
                prev_bubble_center=prev_bubble_center,
            )
            if occupied:
                last = occupied[-1]
                prev_bubble_center = ((last[0] + last[2]) // 2,
                                      (last[1] + last[3]) // 2)
            # 同じオノマトペが連続コマに並ぶと単調になるため直前と
            # 同じものは描かない（手動位置指定がある場合は残す）。
            sfx_text = str(panel.get("sfx", "") or "")
            if (sfx_text and sfx_text == prev_sfx
                    and panel.get("sfx_x") is None):
                sfx_text = ""
            draw_sfx(
                draw,
                (frame.x, frame.y, frame.width, frame.height),
                sfx_text,
                (panel.get("sfx_x"), panel.get("sfx_y")),
                avoid_boxes=list(face_boxes) + list(occupied or []),
            )
            prev_panel_texts = {
                str(item.get("text", "") or "").strip()
                for item in panel.get("dialogue", [])
                if isinstance(item, dict)
            }
            prev_sfx = str(panel.get("sfx", "") or "")
    finally:
        if session is not None:
            del session
        for panel_image in images_by_number.values():
            panel_image.close()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.convert("RGB").save(output_path, "PNG")
    return str(output_path)
