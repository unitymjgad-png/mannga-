from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

from PIL import Image, ImageDraw

from .lettering import (
    PAGE_SIZE,
    detect_face_boxes,
    draw_dialogue,
    draw_sfx,
    load_font,
    Tuple,
)


@dataclass(frozen=True)
class PanelFrame:
    x: int
    y: int
    width: int
    height: int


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
}


def choose_template(panel_count: int, requested: str = "") -> str:
    if requested in TEMPLATES:
        frames = TEMPLATES[requested]
        if len(frames) >= panel_count:
            return requested
    if panel_count <= 3:
        return "featured"
    if panel_count == 4:
        return "4-grid"
    return "story-vertical"


def render_placeholder_page(
    scenario: Dict,
    template_id: str,
    output_path: Path,
) -> str:
    panels = scenario["pages"][0]["panels"] if scenario.get("pages") else []
    template_id = choose_template(len(panels), template_id)
    frames = TEMPLATES[template_id]

    image = Image.new("RGB", PAGE_SIZE, "#f7f2e8")
    draw = ImageDraw.Draw(image)
    title_font = load_font(42)
    label_font = load_font(24)
    draw.text((40, 8), str(scenario.get("title", "")), font=title_font, fill="#111111")

    for index, panel in enumerate(panels[: len(frames)]):
        frame = frames[index]
        rect = (frame.x, frame.y, frame.x + frame.width, frame.y + frame.height)
        draw.rectangle(rect, fill="#ffffff", outline="#111111", width=5)

        number_font = load_font(34)
        draw.ellipse(
            (frame.x + 16, frame.y + 16, frame.x + 66, frame.y + 66),
            fill="#111111",
        )
        draw.text(
            (frame.x + 32, frame.y + 21),
            str(index + 1),
            font=number_font,
            fill="white",
        )

        scene = panel.get("scene", "")
        action = panel.get("action", "")
        expression = panel.get("expression", "")
        text = "\n".join(
            value
            for value in (
                "場面: " + scene if scene else "",
                "動作: " + action if action else "",
                "表情: " + expression if expression else "",
            )
            if value
        )
        lines = text.split("\n")
        y = frame.y + 90
        for line in lines[:6]:
            draw.text((frame.x + 24, y), line, font=label_font, fill="#555555")
            y += 34

        draw_dialogue(
            draw,
            (frame.x, frame.y, frame.width, frame.height),
            panel.get("dialogue", []),
        )
        draw_sfx(
            draw,
            (frame.x, frame.y, frame.width, frame.height),
            panel.get("sfx", ""),
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path, "PNG")
    return str(output_path)


def render_generated_page(
    scenario: Dict,
    template_id: str,
    panel_images: List[Dict],
    output_path: Path,
) -> str:
    panels = scenario["pages"][0]["panels"] if scenario.get("pages") else []
    template_id = choose_template(len(panels), template_id)
    frames = TEMPLATES[template_id]
    image = Image.new("RGB", PAGE_SIZE, "#f7f2e8")
    draw = ImageDraw.Draw(image)
    draw.text((40, 8), str(scenario.get("title", "")), font=load_font(42), fill="#111111")

    images_by_number = {
        panel["panel_no"]: Path(panel["image_path"])
        for panel in panel_images
        if Path(panel["image_path"]).exists()
    }
    for index, panel in enumerate(panels[: len(frames)], start=1):
        frame = frames[index - 1]
        rect = (frame.x, frame.y, frame.x + frame.width, frame.y + frame.height)
        draw.rectangle(rect, fill="#ffffff", outline="#111111", width=5)
        image_path = images_by_number.get(index)
        face_boxes = []
        if image_path:
            with Image.open(image_path) as source:
                panel_image = source.convert("RGB")
            normalized_faces = detect_face_boxes(panel_image)
            panel_image.thumbnail((frame.width - 10, frame.height - 10), Image.Resampling.LANCZOS)
            paste_x = frame.x + (frame.width - panel_image.width) // 2
            paste_y = frame.y + (frame.height - panel_image.height) // 2
            image.paste(panel_image, (paste_x, paste_y))
            face_boxes = [
                (
                    paste_x + int(left * panel_image.width),
                    paste_y + int(top * panel_image.height),
                    paste_x + int(right * panel_image.width),
                    paste_y + int(bottom * panel_image.height),
                )
                for left, top, right, bottom in normalized_faces
            ]

        draw_dialogue(
            draw,
            (frame.x, frame.y, frame.width, frame.height),
            panel.get("dialogue", []),
            face_boxes,
        )
        draw_sfx(
            draw,
            (frame.x, frame.y, frame.width, frame.height),
            panel.get("sfx", ""),
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path, "PNG")
    return str(output_path)
