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
    face_boxes: Iterable[Tuple[int, int, int, int]] = (),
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
    box_x, box_y = choose_dialogue_position(
        frame,
        box_width,
        block_height,
        face_boxes,
    )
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


def choose_dialogue_position(
    frame: Tuple[int, int, int, int],
    box_width: int,
    box_height: int,
    face_boxes: Iterable[Tuple[int, int, int, int]],
) -> Tuple[int, int]:
    x, y, width, height = frame
    margin = 20
    candidates = [
        (x + width - box_width - margin, y + margin),
        (x + margin, y + margin),
        (x + width - box_width - margin, y + height - box_height - margin),
        (x + margin, y + height - box_height - margin),
    ]
    faces = list(face_boxes)
    if not faces:
        return candidates[0]

    def overlap_score(position: Tuple[int, int]) -> int:
        box_x, box_y = position
        score = 0
        for face_x1, face_y1, face_x2, face_y2 in faces:
            overlap_width = max(0, min(box_x + box_width, face_x2) - max(box_x, face_x1))
            overlap_height = max(0, min(box_y + box_height, face_y2) - max(box_y, face_y1))
            score += overlap_width * overlap_height
        return score

    return min(candidates, key=overlap_score)


def detect_face_boxes(image: Image.Image) -> list:
    try:
        import mediapipe as mp
        import numpy as np
    except ImportError as error:
        raise RuntimeError(
            "顔検出にはMediaPipeが必要です。backend/requirements.txtの依存関係をインストールしてください。"
        ) from error

    rgb_image = np.asarray(image.convert("RGB"))
    with mp.solutions.face_detection.FaceDetection(
        model_selection=0,
        min_detection_confidence=0.5,
    ) as detector:
        result = detector.process(rgb_image)

    boxes = []
    for detection in result.detections or []:
        box = detection.location_data.relative_bounding_box
        left = max(0.0, box.xmin)
        top = max(0.0, box.ymin)
        right = min(1.0, box.xmin + box.width)
        bottom = min(1.0, box.ymin + box.height)
        boxes.append((left, top, right, bottom))
    return boxes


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
