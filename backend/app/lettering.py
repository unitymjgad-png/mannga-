import math
import unicodedata
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont


PAGE_SIZE = (1200, 1600)
MARGIN = 40
NORMAL_VERTICAL_FORMS = {
    "、": "︑",
    "。": "︒",
    "「": "﹁",
    "」": "﹂",
    "『": "﹃",
    "』": "﹄",
    "（": "︵",
    "）": "︶",
}
ROTATED_VERTICAL_CHARACTERS = {"ー", "〜", "～"}

# 吹き出しフォント（ヒラギノ等）に無い字は豆腐（□）になる。
# 絵文字・記号・異体字セレクタ等を落とし、半角カナは全角へ寄せる。
_SAFE_PUNCTUATION = set("、。！？…‥「」『』（）〔〕【】〜～・：；，．,.!?'-—―")


def sanitize_text(text: str) -> str:
    # NFKCは「…」を「...」に変えてしまうため、その2字だけ変換を避ける
    normalized = "".join(
        character if character in "…‥？！"
        else unicodedata.normalize("NFKC", character)
        for character in str(text or "")
    )
    result = []
    for character in normalized:
        code = ord(character)
        if (
            0x20 <= code <= 0x7E  # ASCII
            or 0x3040 <= code <= 0x30FF  # ひらがな・カタカナ
            or 0x3400 <= code <= 0x9FFF  # 漢字
            or character in _SAFE_PUNCTUATION
        ):
            result.append(character)
        elif unicodedata.category(character).startswith("S"):
            # ハート等の記号は中点に置換して間だけ残す
            result.append("・")
        # 制御文字・結合文字・絵文字修飾等は落とす
    return "".join(result).strip()


def load_font(
    size: int,
    bold: bool = False,
    serif: bool = False,
) -> ImageFont.ImageFont:
    if serif:
        candidates = [
            "/System/Library/Fonts/ヒラギノ明朝 ProN W3.ttc",
            "/System/Library/Fonts/ヒラギノ明朝 ProN W6.ttc",
            "/System/Library/Fonts/Hiragino Mincho ProN.ttc",
            "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        ]
    elif bold:
        candidates = [
            "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc",
            "/System/Library/Fonts/Hiragino Sans GB.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        ]
    else:
        candidates = [
            "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",
            "/System/Library/Fonts/Hiragino Sans GB.ttc",
            "/Library/Fonts/Arial Unicode.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def wrap_text(text: str, font: ImageFont.ImageFont, max_width: int) -> list:
    if not text:
        return []
    lines = []
    current = ""
    for character in text:
        trial = current + character
        if font.getbbox(trial)[2] <= max_width:
            current = trial
        else:
            if current:
                lines.append(current)
            current = character
    if current:
        lines.append(current)
    return lines


def _draw_vertical_character(
    draw: ImageDraw.ImageDraw,
    position: Tuple[int, int],
    character: str,
    font: ImageFont.ImageFont,
    fill: str,
    stroke_width: int = 0,
    stroke_fill: Optional[str] = None,
) -> None:
    x, y = position
    target = draw._image
    if character not in ROTATED_VERTICAL_CHARACTERS:
        vertical_character = NORMAL_VERTICAL_FORMS.get(character, character)
        draw.text(
            (x, y),
            vertical_character,
            font=font,
            fill=fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill,
        )
        return

    glyph_size = max(24, int(getattr(font, "size", 22)) * 3)
    glyph = Image.new("RGBA", (glyph_size, glyph_size), (0, 0, 0, 0))
    glyph_draw = ImageDraw.Draw(glyph)
    bbox = glyph_draw.textbbox((0, 0), character, font=font)
    glyph_draw.text(
        (
            (glyph_size - (bbox[2] - bbox[0])) // 2 - bbox[0],
            (glyph_size - (bbox[3] - bbox[1])) // 2 - bbox[1],
        ),
        character,
        font=font,
        fill=fill,
        stroke_width=stroke_width,
        stroke_fill=stroke_fill,
    )
    rotated = glyph.rotate(90, expand=True)
    cell = int(getattr(font, "size", 22)) + 8
    center_x = x + cell // 2
    center_y = y + cell // 2
    target.paste(
        rotated,
        (center_x - rotated.width // 2, center_y - rotated.height // 2),
        rotated,
    )


def draw_vertical_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    position: Tuple[int, int],
    font: ImageFont.ImageFont,
    fill: str = "#111111",
    cell_size: Optional[int] = None,
    tracking: int = 0,
    stroke_width: int = 0,
    stroke_fill: Optional[str] = None,
) -> None:
    x, y = position
    cell = cell_size or int(getattr(font, "size", 22)) + 8
    for index, character in enumerate(text):
        if character in "\r\n":
            continue
        _draw_vertical_character(
            draw,
            (x, y + index * (cell + tracking)),
            character,
            font,
            fill,
            stroke_width,
            stroke_fill,
        )


def _vertical_columns(text: str, max_rows: int) -> List[str]:
    characters = [character for character in text if character not in "\r\n"]
    if not characters:
        return [""]
    return [
        "".join(characters[index:index + max_rows])
        for index in range(0, len(characters), max_rows)
    ]


def _bubble_box_size(
    text: str,
    frame_width: int,
    frame_height: int,
    bubble: str,
) -> Tuple[int, int, int, ImageFont.ImageFont, int]:
    base_font_size = {
        "normal": 22,
        "shout": 33,
        "thought": 22,
        "whisper": 19,
        "monologue": 24,
    }.get(bubble, 22)
    tracking = 2 if bubble == "thought" else 0
    padding = 22 if bubble == "shout" else 16
    # 長文は吹き出し自体を大きくして文字サイズを落とさない。
    # コマ側もセリフ量で拡大される（layout.dialogue_weight）前提。
    if len(text) > 60:
        width_ratio = 0.78
    elif len(text) > 35:
        width_ratio = 0.68
    elif bubble == "shout":
        width_ratio = 0.62
    else:
        width_ratio = 0.48
    max_width = max(100, int(frame_width * width_ratio))
    available_height = max(70, frame_height - 24)
    # フォント縮小は最後の手段。下限16pxを割り込むと読めないため、
    # 入らない場合は箱を枠内に収めて品質警告側で「セリフ過多」を出す。
    for font_size in range(base_font_size, 15, -1):
        font = load_font(
            font_size,
            bold=bubble == "shout",
            serif=bubble in {"thought", "whisper", "monologue"},
        )
        cell = font_size + 8
        # 楕円吹き出しは内接矩形が約71%しかない。文字の四隅が楕円の
        # 外へはみ出さないよう、箱を文字量より広く取る（実機の長文で
        # 列の端が切れた）。四角いモノローグ枠は対象外。
        ellipse = bubble in {"normal", "thought", "whisper"}
        height_ratio = 0.82 if ellipse else 1.0
        max_rows = max(1, int((available_height * height_ratio - padding * 2)
                              // (cell + tracking)))
        columns = _vertical_columns(text, max_rows)
        text_width = len(columns) * (cell + 4)
        width = max(font_size + padding * 2,
                    int(text_width / (0.80 if ellipse else 1.0)) + padding * 2)
        height = max(len(column) for column in columns) * (cell + tracking)
        height = int(height / height_ratio) + padding * 2
        if width <= max_width and height <= available_height:
            return width, height, font_size, font, tracking

    font_size = 16
    font = load_font(
        font_size,
        bold=bubble == "shout",
        serif=bubble in {"thought", "whisper", "monologue"},
    )
    cell = font_size + 8
    max_rows = max(1, (available_height - padding * 2) // (cell + tracking))
    columns = _vertical_columns(text, max_rows)
    width = min(max_width, len(columns) * (cell + 4) + padding * 2)
    height = min(
        available_height,
        max(len(column) for column in columns) * (cell + tracking) + padding * 2,
    )
    return width, height, font_size, font, tracking


def bubble_metrics(dialogues, frame_width: int, frame_height: int) -> dict:
    """吹き出し占有率と最小フォントを計測する（挙動変更なしの指標）。

    占有率35%超・フォント16px未満は、セリフ過多の警告材料になる。
    """
    total_area = 0
    min_font = None
    for item in dialogues or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        width, height, font_size, _font, _tracking = _bubble_box_size(
            text, frame_width, frame_height, str(item.get("bubble", "normal")))
        total_area += width * height
        min_font = font_size if min_font is None else min(min_font, font_size)
    frame_area = max(1, frame_width * frame_height)
    return {
        "occupancy": round(total_area / frame_area, 3),
        "min_font_size": min_font,
        "overcrowded": total_area / frame_area > 0.35,
    }


def _draw_shout_burst(
    draw: ImageDraw.ImageDraw,
    box: Tuple[int, int, int, int],
) -> None:
    x0, y0, x1, y1 = box
    center_x = (x0 + x1) / 2
    center_y = (y0 + y1) / 2
    radius_x = (x1 - x0) / 2
    radius_y = (y1 - y0) / 2
    points = []
    spikes = 18
    for index in range(spikes * 2):
        angle = -math.pi / 2 + index * math.pi / spikes
        radius = 1.0 if index % 2 == 0 else 0.82
        points.append(
            (
                center_x + math.cos(angle) * radius_x * radius,
                center_y + math.sin(angle) * radius_y * radius,
            )
        )
    draw.polygon(points, fill="white", outline="#111111")
    draw.line(points + [points[0]], fill="#111111", width=3, joint="curve")


def _draw_whisper_outline(
    draw: ImageDraw.ImageDraw,
    box: Tuple[int, int, int, int],
) -> None:
    x0, y0, x1, y1 = box
    draw.ellipse(box, fill="white")
    for start in range(0, 360, 18):
        draw.arc(box, start=start, end=start + 9, fill="#333333", width=2)


def _draw_thought_cloud(
    draw: ImageDraw.ImageDraw,
    box: Tuple[int, int, int, int],
) -> None:
    x0, y0, x1, y1 = box
    width = x1 - x0
    height = y1 - y0
    draw.ellipse(box, fill="white")
    draw.ellipse((x0 + width * 0.12, y0 + 2, x0 + width * 0.45, y0 + height * 0.4), fill="white")
    draw.ellipse((x0 + width * 0.52, y0 + 2, x0 + width * 0.88, y0 + height * 0.38), fill="white")
    draw.ellipse(box, outline="#111111", width=3)
    draw.arc((x0 + width * 0.12, y0 + 2, x0 + width * 0.45, y0 + height * 0.4), 180, 350, fill="#111111", width=2)
    draw.arc((x0 + width * 0.52, y0 + 2, x0 + width * 0.88, y0 + height * 0.38), 190, 360, fill="#111111", width=2)


def _draw_bubble_shape(
    draw: ImageDraw.ImageDraw,
    box: Tuple[int, int, int, int],
    bubble: str,
) -> None:
    if bubble == "shout":
        _draw_shout_burst(draw, box)
    elif bubble == "thought":
        _draw_thought_cloud(draw, box)
    elif bubble == "whisper":
        _draw_whisper_outline(draw, box)
    elif bubble == "monologue":
        draw.rectangle(box, fill="white", outline="#111111", width=2)
    else:
        draw.ellipse(box, fill="white", outline="#111111", width=3)


def _face_target(
    speaker: str,
    characters: List[str],
    face_boxes: List[Tuple[int, int, int, int]],
    dialogue_index: int,
) -> Optional[Tuple[int, int, int, int]]:
    if not face_boxes:
        return None
    try:
        face_index = characters.index(speaker)
    except ValueError:
        face_index = dialogue_index
    return face_boxes[min(face_index, len(face_boxes) - 1)]


def _draw_tail(
    draw: ImageDraw.ImageDraw,
    box: Tuple[int, int, int, int],
    face_box: Tuple[int, int, int, int],
    bubble: str,
    frame: Tuple[int, int, int, int] = None,
) -> None:
    if bubble != "normal":
        return
    x0, y0, x1, y1 = box
    face_x = (face_box[0] + face_box[2]) // 2
    face_y = (face_box[1] + face_box[3]) // 2
    center_x = (x0 + x1) // 2
    center_y = (y0 + y1) // 2
    if abs(face_x - center_x) > abs(face_y - center_y):
        edge_x = x1 if face_x > center_x else x0
        tip_x = face_box[0] if face_x > center_x else face_box[2]
        base_y = min(max(face_y, y0 + 18), y1 - 18)
        points = [(edge_x, base_y - 10), (edge_x, base_y + 10), (tip_x, face_y)]
    else:
        edge_y = y1 if face_y > center_y else y0
        tip_y = face_box[1] if face_y > center_y else face_box[3]
        base_x = min(max(face_x, x0 + 18), x1 - 18)
        points = [(base_x - 10, edge_y), (base_x + 10, edge_y), (face_x, tip_y)]
    # しっぽがコマ対角の22%を超えると水平に長大化して残像のように
    # 見えた（30%でもコマ5で長大）。先端を上限長まで切り詰める。
    if frame is not None:
        import math
        limit = 0.22 * math.hypot(frame[2], frame[3])
        base_x = (points[0][0] + points[1][0]) / 2
        base_y = (points[0][1] + points[1][1]) / 2
        tip_x, tip_y = points[2]
        length = math.hypot(tip_x - base_x, tip_y - base_y)
        if length > limit > 0:
            ratio = limit / length
            points[2] = (int(base_x + (tip_x - base_x) * ratio),
                         int(base_y + (tip_y - base_y) * ratio))
    draw.polygon(points, fill="white")
    draw.line([points[0], points[2], points[1]], fill="#111111", width=2)


def draw_dialogue(
    draw: ImageDraw.ImageDraw,
    frame: Tuple[int, int, int, int],
    dialogue: Iterable[dict],
    face_boxes: Iterable[Tuple[int, int, int, int]] = (),
    characters: Iterable[str] = (),
    panel_background=None,
    prev_bubble_center=None,
) -> None:
    x, y, width, height = frame
    faces = list(face_boxes)
    character_names = list(characters)
    occupied: List[Tuple[int, int, int, int]] = []
    dialogue_items = list(dialogue)
    dialogue_count = sum(
        1 for item in dialogue_items if str(item.get("text", "")).strip()
    )

    for dialogue_index, item in enumerate(dialogue_items):
        text = sanitize_text(str(item.get("text", "")))
        if not text:
            continue
        bubble = item.get("bubble", "normal")
        if bubble not in {"normal", "shout", "thought", "whisper", "monologue"}:
            bubble = "normal"
        box_width, box_height, font_size, font, tracking = _bubble_box_size(
            text,
            width,
            height,
            bubble,
        )
        padding = 22 if bubble == "shout" else 16
        if item.get("x") is not None and item.get("y") is not None:
            # 編集画面で指定された中心位置（コマ内比率）を優先する。
            box_x = int(x + float(item["x"]) * width - box_width / 2)
            box_y = int(y + float(item["y"]) * height - box_height / 2)
            box_x = max(x - 8, min(box_x, x + width - box_width + 8))
            box_y = max(y - 8, min(box_y, y + height - box_height + 8))
        else:
            box_x, box_y = choose_dialogue_position(
                frame,
                box_width,
                box_height,
                faces,
                occupied,
                bubble == "shout",
                reading_index=len(occupied),
                reading_count=dialogue_count,
                speaker_face=_face_target(
                    item.get("speaker", ""), character_names, faces, dialogue_index
                ) if bubble == "normal" else None,
                panel_background=panel_background,
                prev_bubble_center=prev_bubble_center,
            )
        box = (box_x, box_y, box_x + box_width, box_y + box_height)
        if bubble == "monologue":
            draw.rectangle(box, fill="white", outline="#111111", width=2)
        else:
            _draw_bubble_shape(draw, box, bubble)
            face_box = _face_target(
                item.get("speaker", ""),
                character_names,
                faces,
                dialogue_index,
            )
            if face_box:
                _draw_tail(draw, box, face_box, bubble, frame=frame)

        columns = _vertical_columns(text, max(1, (box_height - padding * 2) // (font_size + 8 + tracking)))
        cell = font_size + 8
        text_x = box_x + box_width - padding - cell
        for column in columns:
            text_y = box_y + padding
            draw_vertical_text(
                draw,
                column,
                (text_x, text_y),
                font,
                fill="#111111",
                cell_size=cell,
                tracking=tracking,
                stroke_width=2 if bubble == "shout" else 0,
                stroke_fill="white" if bubble == "shout" else None,
            )
            text_x -= cell + 4
        occupied.append(box)
        prev_bubble_center = ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)
    return occupied


def choose_dialogue_position(
    frame: Tuple[int, int, int, int],
    box_width: int,
    box_height: int,
    face_boxes: Iterable[Tuple[int, int, int, int]],
    occupied_boxes: Iterable[Tuple[int, int, int, int]] = (),
    allow_overflow: bool = False,
    reading_index: int = 0,
    reading_count: int = 1,
    speaker_face: Optional[Tuple[int, int, int, int]] = None,
    panel_background=None,
    prev_bubble_center=None,
) -> Tuple[int, int]:
    """吹き出し位置を選ぶ。

    顔と既存吹き出しの回避を最優先しつつ、読み順（右上→左下）に沿って
    最初のセリフは右上寄り、最後のセリフは左下寄りに置く。読者は絵より
    先に吹き出しを追うため、配置そのものが視線誘導になる。
    """
    x, y, width, height = frame
    margin = -8 if allow_overflow else 20
    min_x = x + margin
    min_y = y + margin
    max_x = x + width - box_width - margin
    max_y = y + height - box_height - margin
    mid_x = (min_x + max_x) // 2
    mid_y = (min_y + max_y) // 2
    candidates = [
        (max_x, min_y),
        (mid_x, min_y),
        (min_x, min_y),
        (max_x, mid_y),
        (mid_x, mid_y),
        (min_x, mid_y),
        (max_x, max_y),
        (mid_x, max_y),
        (min_x, max_y),
    ]
    # 顔は髪・額まで含めて避けるため少し膨らませる
    faces = []
    for fx0, fy0, fx1, fy1 in face_boxes:
        pad_x = max(6, int((fx1 - fx0) * 0.08))
        pad_y = max(6, int((fy1 - fy0) * 0.08))
        faces.append((fx0 - pad_x, fy0 - pad_y, fx1 + pad_x, fy1 + pad_y))
    occupied = list(occupied_boxes)
    # 9点格子だけでは顔の脇の空きに入れない。顔・既存吹き出しの四辺に
    # 接する位置と細格子を候補に足す。
    def _clamp(v, lo, hi):
        return max(lo, min(hi, v))
    for bx0, by0, bx1, by1 in faces + occupied:
        for cx in (bx0 - box_width, bx1, bx0, bx1 - box_width):
            for cy in (by0 - box_height, by1, by0, by1 - box_height):
                candidates.append((_clamp(cx, min_x, max_x), _clamp(cy, min_y, max_y)))
    step = 40
    gx = min_x
    while gx <= max_x:
        gy = min_y
        while gy <= max_y:
            candidates.append((gx, gy))
            gy += step
        gx += step
    candidates = list(dict.fromkeys(candidates))

    # 読み順の理想位置: 1つ目は右上、最後は左下、その間は対角上に並ぶ
    if reading_count > 1:
        progress = min(max(reading_index, 0), reading_count - 1) / (reading_count - 1)
    else:
        progress = 0.0
    ideal_x = max_x - progress * (max_x - min_x)
    ideal_y = min_y + progress * (max_y - min_y)

    def overlap_area(
        position: Tuple[int, int],
        other: Tuple[int, int, int, int],
    ) -> int:
        box_x, box_y = position
        return max(0, min(box_x + box_width, other[2]) - max(box_x, other[0])) * max(
            0,
            min(box_y + box_height, other[3]) - max(box_y, other[1]),
        )

    def _segment_crosses_box(p1, p2, box) -> bool:
        # 線分と矩形の交差（端点が矩形内、または辺と交わる）
        def inside(pt):
            return box[0] <= pt[0] <= box[2] and box[1] <= pt[1] <= box[3]
        if inside(p1) or inside(p2):
            return True
        def ccw(a, b, c):
            return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])
        corners = [(box[0],box[1]),(box[2],box[1]),(box[2],box[3]),(box[0],box[3])]
        for i in range(4):
            a, b = corners[i], corners[(i+1) % 4]
            if ccw(p1,p2,a)*ccw(p1,p2,b) < 0 and ccw(a,b,p1)*ccw(a,b,p2) < 0:
                return True
        return False

    # 輝度: 描き込みの濃い場所に白い吹き出しを置くと絵を潰す。
    # コマ画像を縮小したグレースケールで候補位置の平均輝度を測る。
    _lum = None
    if panel_background is not None:
        try:
            _lum = panel_background.convert("L").resize((64, 64))
        except Exception:
            _lum = None

    def _darkness(position: Tuple[int, int]) -> int:
        if _lum is None or width <= 0 or height <= 0:
            return 0
        cx = min(63, max(0, int((position[0] + box_width / 2 - x) / width * 64)))
        cy = min(63, max(0, int((position[1] + box_height / 2 - y) / height * 64)))
        total = 0
        count = 0
        for dy in (-6, 0, 6):
            for dx in (-6, 0, 6):
                px, py = cx + dx, cy + dy
                if 0 <= px < 64 and 0 <= py < 64:
                    total += _lum.getpixel((px, py))
                    count += 1
        mean = total / max(1, count)
        return int(max(0.0, 140.0 - mean))

    def position_score(position: Tuple[int, int]):
        # 辞書式スコア: 顔被りは他の何より優先して避ける。
        # 単一数値だと読み順・話者近接の罰が顔被りを上回ってしまう。
        face_overlaps = [overlap_area(position, face) for face in faces]
        face_total = sum(face_overlaps)
        face_max_rate = 0.0
        for face, area in zip(faces, face_overlaps):
            face_area = max(1, (face[2] - face[0]) * (face[3] - face[1]))
            face_max_rate = max(face_max_rate, area / face_area)
        occupied_total = sum(overlap_area(position, box) for box in occupied)
        # 吹き出し同士の最小間隔12px。接している配置は読み分けにくい。
        gap_total = sum(
            overlap_area(
                position,
                (box[0] - 12, box[1] - 12, box[2] + 12, box[3] + 12),
            )
            for box in occupied
        )
        crossing = 0
        opposite = 0
        speaker_distance = 0
        tail_excess = 0
        if speaker_face is not None:
            center = (position[0] + box_width // 2, position[1] + box_height // 2)
            face_center = ((speaker_face[0]+speaker_face[2])//2,
                           (speaker_face[1]+speaker_face[3])//2)
            blockers = [f for f in faces if f != speaker_face] + occupied
            crossing = sum(1 for b in blockers
                           if _segment_crosses_box(center, face_center, b))
            frame_center_x = x + width / 2
            if (center[0] - frame_center_x) * (face_center[0] - frame_center_x) <= 0 and center[0] != face_center[0]:
                opposite = 1
            speaker_distance = abs(center[0] - face_center[0])
            # しっぽ長さの上限: コマ対角の22%を超えたら超過分を減点し、
            # 話者の顔へ寄せる圧力を強める（長すぎるしっぽは誰のセリフか
            # 分からなくなる。実機でコマ5の長大なしっぽが残ったため30→22%）。
            tail_length = (
                (center[0] - face_center[0]) ** 2
                + (center[1] - face_center[1]) ** 2
            ) ** 0.5
            tail_limit = 0.22 * (width ** 2 + height ** 2) ** 0.5
            tail_excess = int(max(0.0, tail_length - tail_limit))
        order_distance = abs(position[0] - ideal_x) + abs(position[1] - ideal_y) * 2
        # ページ単位の読み順: 前の吹き出しより右上へ戻る配置は
        # 視線が逆行する。同じ段なら左へ、下の段なら自由。
        backtrack = 0
        if prev_bubble_center is not None:
            center = (position[0] + box_width // 2, position[1] + box_height // 2)
            if center[1] < prev_bubble_center[1] - height * 0.25:
                backtrack = int(prev_bubble_center[1] - center[1])
            elif abs(center[1] - prev_bubble_center[1]) <= height * 0.25 \
                    and center[0] > prev_bubble_center[0] + width * 0.1:
                backtrack = int(center[0] - prev_bubble_center[0])
        return (
            1 if face_total > 0 else 0,
            round(face_max_rate, 4),
            face_total,
            1 if occupied_total > 0 else 0,
            occupied_total,
            crossing,
            tail_excess,
            gap_total,
            opposite,
            backtrack,
            order_distance * 10 + speaker_distance * 4 + _darkness(position) * 80,
        )

    return min(candidates, key=position_score)


_ANIMEFACE_MODEL = None
_ANIMEFACE_MODEL_PATH = ""


def dedupe_dialogues(dialogue, seen=None):
    """同じセリフの重複を除く。ページ単位で seen を共有できる。

    セリフ清書で同じ文が2回出たり、前コマのセリフが繰り返されたり
    すると漫画として読めなくなる。話者が違っても同一文は重複とみなす
    （意図的な繰り返しは編集画面で手動配置されたものだけ残す）。
    """
    if seen is None:
        seen = set()
    result = []
    for item in dialogue or []:
        if not isinstance(item, dict):
            result.append(item)
            continue
        text = str(item.get("text", "") or "").strip()
        manual = item.get("x") is not None and item.get("y") is not None
        if text and text in seen and not manual:
            continue
        if text:
            seen.add(text)
        result.append(item)
    return result


# 顔が写らなくてよい構図（風景・後ろ姿・小物寄り）。
NO_FACE_OK_COMPOSITIONS = {"scenery", "establishing", "back_view", "object_closeup"}


def audit_no_face(face_boxes, expected_count: int = 0, composition: str = "") -> list:
    """人物がいるはずのコマで顔検出0件なら警告する。

    首・服装だけの寄りや顔が画面外に切れたコマは、キャラ一貫性の
    前に「誰か分からない」崩れ。再生成振り分けの対象にする。
    顔検出が使えない環境では呼び出し側で判定を止めること
    （face_detection_available を確認する）。
    """
    if expected_count <= 0 or face_boxes:
        return []
    if (composition or "") in NO_FACE_OK_COMPOSITIONS:
        return []
    return [{
        "code": "no_face",
        "message": "人物{}人のコマで顔が検出できない（顔なし寄り・画面外）".format(
            expected_count
        ),
    }]


def audit_face_cropped(face_boxes, frame_width: int = 0,
                       frame_height: int = 0, composition: str = "") -> list:
    """顔が画面端で切れているコマの検出。

    wide_shotで頭が上端の外に出て胴体だけになる崩れが実機で残った
    （顔検出は部分的に拾うため顔なし判定をすり抜ける）。顔ボックスが
    上端・左右端に接していたら、額や頬が切れている疑いとして
    再生成振り分けの対象にする。小物寄り・風景は対象外。
    """
    if (composition or "") in NO_FACE_OK_COMPOSITIONS | {"detail"}:
        return []
    if not frame_width or not frame_height:
        return []
    for box in face_boxes or []:
        x0, y0, x1, _y1 = box
        # 顔ボックスが端から数%以内なら髪・額・頬が見切れている
        # 可能性が高い（実機コマ3・4）。余白なしの寄りは崩れとして退ける。
        if y0 <= frame_height * 0.03 or x0 <= frame_width * 0.015 \
                or x1 >= frame_width * 0.985 or _y1 >= frame_height * 0.995:
            return [{
                "code": "face_cropped",
                "message": "顔が画面端で切れている疑いがあります（再生成推奨）",
            }]
    return []


def audit_extreme_closeup(face_boxes, frame_width: int = 0,
                          frame_height: int = 0, composition: str = "") -> list:
    """顔が画面の大半を占める巨大クローズアップの検出。

    wide_shot指定でも目の巨大クローズアップが再発した（実機目視）。
    構図指定に関わらず、顔ボックスが枠面積の40%超、または
    枠幅の75%超なら崩れとして再生成振り分けの対象にする。
    小物寄り(detail/object_closeup)は対象外。
    """
    if (composition or "") in {"detail", "object_closeup"}:
        return []
    if not frame_width or not frame_height:
        return []
    for box in face_boxes or []:
        w = box[2] - box[0]
        h = box[3] - box[1]
        if w <= 0 or h <= 0:
            continue
        if (w * h) / (frame_width * frame_height) > 0.40 \
                or w / frame_width > 0.75 or h / frame_height > 0.65:
            return [{
                "code": "extreme_closeup",
                "message": "顔が画面の大半を占める巨大クローズアップ（再生成推奨）",
            }]
    return []


def audit_tiny_face(face_boxes, expected_count: int = 0,
                    frame_width: int = 0, frame_height: int = 0,
                    composition: str = "") -> list:
    """人物が極小で誰か分からないコマの検出。

    medium wide shot指定でも人物が画面中央に小さく立つだけの候補が
    候補採点91点で採用された（実機コマ1、顔高さ約6%）。
    人物コマで最大の顔の高さが枠の9%未満なら、キャラ一貫性を
    読み取れない崩れとして再生成振り分けの対象にする。
    風景・後ろ姿・小物寄りは対象外。
    """
    if expected_count <= 0 or not face_boxes:
        return []
    if (composition or "") in NO_FACE_OK_COMPOSITIONS | {"detail"}:
        return []
    if not frame_width or not frame_height:
        return []
    max_height = max(box[3] - box[1] for box in face_boxes)
    if max_height < frame_height * 0.09:
        return [{
            "code": "tiny_face",
            "message": "人物が小さすぎて顔が読み取れない（再生成推奨）",
        }]
    return []


def audit_ghost_double(face_boxes, expected_count: int = 0,
                       frame_width: int = 0) -> list:
    """残像二重（同じ人物がずれて二重に描かれる）の幾何判定。

    2つの顔ボックスが大きく重なり（IoU 0.25以上）ながら中心が
    ずれている場合は、別人同士の正常な配置ではなく残像の疑い。
    正常な2人コマでは顔同士はほぼ重ならない。
    """
    boxes = [tuple(b) for b in (face_boxes or [])]
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i], boxes[j]
            inter_w = max(0, min(a[2], b[2]) - max(a[0], b[0]))
            inter_h = max(0, min(a[3], b[3]) - max(a[1], b[1]))
            inter = inter_w * inter_h
            if inter <= 0:
                continue
            area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
            area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
            iou = inter / (area_a + area_b - inter)
            center_dx = abs((a[0] + a[2]) / 2 - (b[0] + b[2]) / 2)
            center_dy = abs((a[1] + a[3]) / 2 - (b[1] + b[3]) / 2)
            offset = max(center_dx, center_dy)
            min_offset = max(10, 0.06 * frame_width) if frame_width else 10
            if iou >= 0.25 and offset >= min_offset:
                return [{
                    "code": "ghost_double",
                    "message": "同じ人物がずれて二重に描かれている疑いがあります（再生成推奨）",
                }]
    return []


def face_detection_available() -> bool:
    """顔検出モデルが実際に使えるか。使えない環境で顔なし判定をしないため。"""
    import os
    try:
        import ultralytics  # noqa: F401
    except ImportError:
        return False
    model_path = os.getenv(
        "MANGA_FACE_MODEL",
        "/Users/an/workspace/models/yolov8x6_animeface.pt",
    )
    return Path(model_path).is_file()


def detect_face_boxes(image: Image.Image) -> list:
    global _ANIMEFACE_MODEL
    global _ANIMEFACE_MODEL_PATH
    import os
    try:
        from ultralytics import YOLO
    except ImportError:
        # 顔検出が使えない環境でもレンダリング全体を止めない。
        # 顔なし配置（読み順のみ）で続行する。
        return []

    model_path = os.getenv(
        "MANGA_FACE_MODEL",
        "/Users/an/workspace/models/yolov8x6_animeface.pt",
    )
    if not Path(model_path).is_file():
        return []

    if _ANIMEFACE_MODEL is None or _ANIMEFACE_MODEL_PATH != model_path:
        _ANIMEFACE_MODEL = YOLO(model_path)
        _ANIMEFACE_MODEL_PATH = model_path
    model = _ANIMEFACE_MODEL
    confidence = float(os.getenv("MANGA_FACE_CONFIDENCE", "0.50"))
    results = model.predict(
        source=image,
        conf=confidence,
        verbose=False,
    )
    boxes = []
    width, height = image.size
    for result in results:
        if result.boxes is None:
            continue
        for box in result.boxes.xyxy.cpu().tolist():
            left, top, right, bottom = box
            boxes.append(
                (
                    max(0.0, left / width),
                    max(0.0, top / height),
                    min(1.0, right / width),
                    min(1.0, bottom / height),
                )
            )
    return boxes


def sfx_font_size(sfx: str, frame_width: int, frame_height: int) -> int:
    """オノマトペの大きさ＝音量。強い音ほど大きく、長い語は収まるよう縮める。"""
    text = (sfx or "").strip()
    intensity = 0
    if any(mark in text for mark in ("!", "！")):
        intensity += 2
    if "ー" in text or "ッ" in text or "っ" in text:
        intensity += 1
    if len(set(text)) == 1 and len(text) >= 2:
        intensity += 1
    size = 40 + intensity * 10
    # コマ幅の7割に収まる上限（1文字あたり約0.95em）
    if text:
        size = min(size, max(28, int(frame_width * 0.7 / (0.95 * len(text)))))
    return max(28, min(size, 84))


def draw_sfx(
    draw: ImageDraw.ImageDraw,
    frame: Tuple[int, int, int, int],
    sfx: str,
    position: Tuple[object, object] = (None, None),
    avoid_boxes: Iterable[Tuple[int, int, int, int]] = (),
) -> None:
    sfx = sanitize_text(sfx)
    if not sfx:
        return
    x, y, width, height = frame
    font = load_font(sfx_font_size(sfx, width, height), bold=True)
    bbox = draw.textbbox((0, 0), sfx, font=font)
    text_width = bbox[2] - bbox[0]
    text_height = bbox[3] - bbox[1]
    if position[0] is not None and position[1] is not None:
        text_x = int(x + float(position[0]) * width - text_width / 2)
        text_y = int(y + float(position[1]) * height - text_height / 2)
    else:
        # 顔・吹き出しを避けつつ、音源に近い下部を優先する候補配置
        candidates = [
            (x + width - text_width - 24, y + height - text_height - 24),
            (x + 24, y + height - text_height - 24),
            (x + width - text_width - 24, y + 24),
            (x + 24, y + 24),
            (x + (width - text_width) // 2, y + height - text_height - 24),
        ]
        avoid = list(avoid_boxes)

        def overlap(position):
            px, py = position
            return sum(
                max(0, min(px + text_width, b[2]) - max(px, b[0]))
                * max(0, min(py + text_height, b[3]) - max(py, b[1]))
                for b in avoid
            )

        text_x, text_y = min(
            enumerate(candidates),
            key=lambda item: (overlap(item[1]), item[0]),
        )[1]
    draw.text(
        (text_x, text_y),
        sfx,
        font=font,
        fill="#111111",
        stroke_width=3,
        stroke_fill="white",
    )


def audit_split_faces(face_boxes, expected_count: int = 0, frame_width: int = 0) -> list:
    """コマ内分割顔（1つの顔が縦に割れて描かれる）の幾何判定。

    半顔ペア: 縦範囲が大きく重なり、高さが近く、横に隣接し、各々が細いのに
    合併すると顔らしい縦横比になる。2人の正常な顔を誤検出しないよう保守的に。
    """
    warnings = []
    boxes = [tuple(b) for b in (face_boxes or [])]
    if expected_count and len(boxes) > expected_count + 1:
        warnings.append({
            "code": "too_many_faces",
            "message": "顔が{}件検出されました（登場人物{}人）".format(
                len(boxes), expected_count),
        })
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i], boxes[j]
            if a[0] > b[0]:
                a, b = b, a
            ha, hb = a[3] - a[1], b[3] - b[1]
            wa, wb = a[2] - a[0], b[2] - b[0]
            if min(ha, hb) <= 0 or min(wa, wb) <= 0:
                continue
            vertical_overlap = max(0, min(a[3], b[3]) - max(a[1], b[1]))
            gap = b[0] - a[2]
            merged_w = b[2] - a[0]
            merged_h = max(a[3], b[3]) - min(a[1], b[1])
            if (vertical_overlap >= 0.7 * min(ha, hb)
                    and abs(ha - hb) <= 0.2 * max(ha, hb)
                    and -0.3 * min(wa, wb) <= gap <= max(12, 0.05 * (frame_width or merged_w))
                    and wa / ha < 0.55 and wb / hb < 0.55
                    and 0.7 <= merged_w / max(1, merged_h) <= 1.3):
                warnings.append({
                    "code": "split_face",
                    "message": "顔が分割されて描かれている疑いがあります（再生成推奨）",
                })
                return warnings
    return warnings


def audit_split_screen(image) -> list:
    """コマ内分割画面（縦/横の仕切り線で2画面化）の幾何判定。

    中央付近を端から端まで貫く細い暗線を探す。窓枠や背景の縦線を
    誤検出しないよう、線の両側で明度が大きく違うことと、線が
    ほぼ全長にわたって暗いことを条件にする。
    """
    try:
        gray = image.convert("L")
    except Exception:
        return []
    width, height = gray.size
    if width < 64 or height < 64:
        return []
    # 判定用に縮小して走査コストを抑える
    scale = 256 / max(width, height)
    small = gray.resize((max(8, int(width * scale)), max(8, int(height * scale))))
    sw, sh = small.size
    pixels = small.load()

    def column_mean(x, y0=0, y1=None):
        y1 = sh if y1 is None else y1
        return sum(pixels[x, y] for y in range(y0, y1)) / max(1, y1 - y0)

    def row_mean(y, x0=0, x1=None):
        x1 = sw if x1 is None else x1
        return sum(pixels[x, y] for x in range(x0, x1)) / max(1, x1 - x0)

    # 縦の仕切り: 中央35〜65%の列で、暗く、両側が明るい列を探す
    for x in range(int(sw * 0.35), int(sw * 0.65)):
        dark_ratio = sum(1 for y in range(sh) if pixels[x, y] < 80) / sh
        if dark_ratio < 0.85:
            continue
        left = column_mean(max(0, x - 6))
        right = column_mean(min(sw - 1, x + 6))
        if left > 110 and right > 110:
            return [{
                "code": "split_screen",
                "message": "コマが縦の仕切り線で分割画面化している疑いがあります（再生成推奨）",
            }]
    # 階段・ブラインドのような平行線の背景は仕切りではない。
    # 中央帯に暗い行が何本もある場合は背景パターンとして判定しない。
    dark_rows = [
        y for y in range(int(sh * 0.2), int(sh * 0.8))
        if sum(1 for x in range(sw) if pixels[x, y] < 80) / sw >= 0.85
    ]
    parallel_lines = 0
    previous = -10
    for y in dark_rows:
        if y - previous > 3:
            parallel_lines += 1
        previous = y
    if parallel_lines >= 3:
        return []
    for y in range(int(sh * 0.35), int(sh * 0.65)):
        dark_ratio = sum(1 for x in range(sw) if pixels[x, y] < 80) / sw
        if dark_ratio < 0.85:
            continue
        top = row_mean(max(0, y - 6))
        bottom = row_mean(min(sh - 1, y + 6))
        if top > 110 and bottom > 110:
            return [{
                "code": "split_screen",
                "message": "コマが横の仕切り線で分割画面化している疑いがあります（再生成推奨）",
            }]
    return []


def audit_wavy_collapse(image) -> list:
    """波状崩壊（髪の塊が左右対称に波打って顔が消える）の幾何判定。

    実機コマ2は顔検出1件・候補92点で採用されたが、目視では
    左右対称の波状の髪の塊で顔がなかった。実候補35枚で校正:
    波状崩壊は左右反転との平均差32以下かつ行平均輝度の
    上下反転40回以上で、正常候補は反転差49以上か反転39回以下。
    中央寄りの正常なバストアップを誤検出しないよう両条件を要求する。
    """
    try:
        gray = image.convert("L").resize((256, 144))
    except Exception:
        return []
    pixels = list(gray.getdata())
    width, height = 256, 144
    mirror_diff = sum(
        abs(pixels[y * width + x] - pixels[y * width + (width - 1 - x)])
        for y in range(height) for x in range(width // 2)
    ) / (height * width // 2)
    if mirror_diff >= 40:
        return []
    row_means = [
        sum(pixels[y * width:(y + 1) * width]) / width
        for y in range(height)
    ]
    signs = []
    for prev, cur in zip(row_means, row_means[1:]):
        delta = cur - prev
        if abs(delta) > 1:
            signs.append(1 if delta > 0 else -1)
    sign_changes = sum(1 for a, b in zip(signs, signs[1:]) if a != b)
    if sign_changes < 40:
        return []
    return [{
        "code": "wavy_collapse",
        "message": "波状に崩壊して顔が描かれていない疑いがあります（再生成推奨）",
    }]


def audit_stripe_collapse(image) -> list:
    """横縞崩壊（画面全体が細かい横縞で埋まる）の幾何判定。

    実機コマ2は候補98.4点で採用されたが、背景全体が横縞だった
    （波状監査は左右対称型でないため不発）。実候補30枚で校正:
    横縞崩壊は行方向エッジ密度61.9・行平均ジャンプ率0.76で、
    他29枚はエッジ密度32.3以下・ジャンプ率0.43以下。
    横長コマの流れる髪はエッジ密度が高くなるため、両条件を要求する。
    """
    try:
        gray = image.convert("L").resize((256, 144))
    except Exception:
        return []
    pixels = list(gray.getdata())
    width, height = 256, 144
    horizontal_edge = sum(
        abs(pixels[y * width + x] - pixels[(y - 1) * width + x])
        for y in range(1, height) for x in range(width)
    ) / ((height - 1) * width)
    if horizontal_edge <= 45:
        return []
    row_means = [
        sum(pixels[y * width:(y + 1) * width]) / width
        for y in range(height)
    ]
    jump_ratio = sum(
        1 for prev, cur in zip(row_means, row_means[1:])
        if abs(cur - prev) > 8
    ) / (height - 1)
    if jump_ratio <= 0.55:
        return []
    return [{
        "code": "stripe_collapse",
        "message": "画面全体が横縞状に崩壊している疑いがあります（再生成推奨）",
    }]


# 構図ごとに許容する単独コマの顔の大きさ（枠高さ・幅に対する比率）。
# wide/medium指定なのに顔が枠高さ6割超なら巨大髪寄り・目アップ崩れ。
# 実候補35枚で校正: wide_shot単独の採用候補は顔高さ0.65・幅0.37で
# 巨大髪寄り、正常なバストアップ候補は高さ0.33・幅0.27だった。
# close_up_eyesはバストアップ固定のため高さ0.72・幅0.60まで許容し、
# それを超える目の巨大クローズアップだけ落とす。
_SOLO_FACE_LIMITS = {
    "close_up_eyes": (0.72, 0.60),
    "detail": (0.85, 0.85),
}
_SOLO_FACE_LIMIT_DEFAULT = (0.58, 0.50)


def audit_oversized_face(face_boxes, expected_count: int = 0,
                         frame_width: int = 0, frame_height: int = 0,
                         composition: str = "") -> list:
    """単独コマで構図に対して顔が大きすぎる巨大寄りの検出。

    2人コマは顔が大きくても正常な寄りがあり得るため単独のみ対象。
    extreme_closeup（面積40%超等）より手前の、wide指定なのに
    顔と髪で画面が埋まる候補を候補選択で退けるための監査。
    """
    if expected_count != 1 or not face_boxes:
        return []
    if (composition or "") in NO_FACE_OK_COMPOSITIONS | {"object_closeup"}:
        return []
    if not frame_width or not frame_height:
        return []
    height_limit, width_limit = _SOLO_FACE_LIMITS.get(
        composition or "", _SOLO_FACE_LIMIT_DEFAULT
    )
    for box in face_boxes:
        w = (box[2] - box[0]) / frame_width
        h = (box[3] - box[1]) / frame_height
        if h > height_limit or w > width_limit:
            return [{
                "code": "oversized_face",
                "message": "単独コマで顔と髪が画面を埋める巨大寄りです（再生成推奨）",
            }]
    return []


def audit_hair_mass(image, face_boxes, frame_width: int = 0,
                    frame_height: int = 0, composition: str = "") -> list:
    """髪の塊が画面の大半を占め顔が小さいコマの検出。

    実候補35枚で校正: 後ろ向きの髪塊コマは暗部（輝度90未満）が
    64%で顔面積7%だった。他の正常候補は暗部55%以下か、
    暗部が多くても顔面積が大きく（巨大寄りは別監査で落とす）。
    暗部58%超かつ最大顔面積25%未満のときだけ警告する。
    """
    if (composition or "") in NO_FACE_OK_COMPOSITIONS | {"detail", "object_closeup"}:
        return []
    if not frame_width or not frame_height or not face_boxes:
        return []
    max_face_area = max(
        max(0, box[2] - box[0]) * max(0, box[3] - box[1])
        for box in face_boxes
    ) / (frame_width * frame_height)
    if max_face_area >= 0.25:
        return []
    try:
        gray = image.convert("L").resize((128, 128))
    except Exception:
        return []
    pixels = list(gray.getdata())
    dark_ratio = sum(1 for p in pixels if p < 90) / len(pixels)
    if dark_ratio <= 0.58:
        return []
    return [{
        "code": "hair_mass",
        "message": "髪の塊が画面の大半を占めて顔が小さい疑いがあります（再生成推奨）",
    }]
