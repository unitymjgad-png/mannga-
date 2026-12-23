from pathlib import Path
from typing import Iterable, Tuple

from PIL import Image, ImageDraw, ImageFont


PAGE_SIZE = (1200, 1600)
MARGIN = 40


def load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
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


def draw_dialogue(
    draw: ImageDraw.ImageDraw,
    frame: Tuple[int, int, int, int],
    dialogue: Iterable[dict],
) -> None:
    x, y, width, height = frame
    lines = []
    for item in dialogue:
        speaker = item.get("speaker", "")
        text = item.get("text", "")
        lines.append("{}: {}".format(speaker, text).strip(": "))

    if not lines:
        return

    font = load_font(24)
    text = "\n".join(lines)
    padding = 18
    max_width = max(180, width // 2)
    wrapped = []
    for line in text.split("\n"):
        wrapped.extend(wrap_text(line, font, max_width - padding * 2) or [""])

    block_height = len(wrapped) * 34 + padding * 2
    box_width = max_width
    box_x = x + width - box_width - 20
    box_y = y + 20
    draw.rounded_rectangle(
        (box_x, box_y, box_x + box_width, box_y + block_height),
        radius=24,
        fill="white",
        outline="#222222",
        width=3,
    )
    for index, line in enumerate(wrapped):
        draw.text(
            (box_x + padding, box_y + padding + index * 34),
            line,
            font=font,
            fill="#111111",
        )


def draw_sfx(
    draw: ImageDraw.ImageDraw,
    frame: Tuple[int, int, int, int],
    sfx: str,
) -> None:
    if not sfx:
        return
    x, y, width, height = frame
    font = load_font(46)
    bbox = draw.textbbox((0, 0), sfx, font=font)
    text_width = bbox[2] - bbox[0]
    text_height = bbox[3] - bbox[1]
    draw.text(
        (x + width - text_width - 30, y + height - text_height - 30),
        sfx,
        font=font,
        fill="#d52b32",
        stroke_width=2,
        stroke_fill="white",
    )
