from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi import HTTPException
from PIL import Image, ImageDraw
from pydantic import ValidationError

from backend.app import lettering, main
from backend.app.db import Database
from backend.app.models import Dialogue, LetteringPanelUpdate, LetteringUpdate


def test_dialogue_position_is_optional_and_bounded():
    assert Dialogue(text="やあ").x is None
    placed = Dialogue(text="やあ", x=0.25, y=0.75)
    assert (placed.x, placed.y) == (0.25, 0.75)
    with pytest.raises(ValidationError):
        Dialogue(text="やあ", x=1.5)


def _render_dialogue(item):
    image = Image.new("RGB", (600, 600), "white")
    draw = ImageDraw.Draw(image)
    lettering.draw_dialogue(draw, (0, 0, 600, 600), [item])
    return image


def test_manual_bubble_position_moves_the_bubble():
    auto = _render_dialogue({"speaker": "A", "text": "こんにちは", "bubble": "normal"})
    manual = _render_dialogue(
        {"speaker": "A", "text": "こんにちは", "bubble": "normal", "x": 0.2, "y": 0.85}
    )
    assert auto.tobytes() != manual.tobytes()
    # 手動位置（左下）側に描画ピクセルがあること
    crop = manual.crop((0, 400, 300, 600)).convert("L")
    assert min(crop.getdata()) < 128


def test_manual_sfx_position_moves_the_sfx():
    def render(position):
        image = Image.new("RGB", (600, 600), "white")
        draw = ImageDraw.Draw(image)
        lettering.draw_sfx(draw, (0, 0, 600, 600), "ドン", position)
        return image

    assert render((None, None)).tobytes() != render((0.15, 0.15)).tobytes()


def _work_with_scenario(database):
    work = database.create_work(
        "genre=日常", {"genre": "日常", "synopsis": "テスト", "characters": []}
    )
    scenario = {
        "title": "テスト",
        "pages": [
            {
                "panels": [
                    {
                        "scene": "部屋",
                        "characters": ["A"],
                        "action": "立つ",
                        "expression": "笑顔",
                        "dialogue": [
                            {"speaker": "A", "text": "やあ", "bubble": "normal"}
                        ],
                        "sfx": "",
                    }
                ]
                * 4
            }
        ],
    }
    database.update_work_scenario(work["id"], scenario)
    return work


def test_update_lettering_saves_positions_and_rerenders(monkeypatch):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        database = Database(root / "manga.db")
        work = _work_with_scenario(database)
        monkeypatch.setattr(main, "database", database)
        monkeypatch.setattr(main, "OUTPUT_DIR", root)

        result = main.update_lettering(
            work["id"],
            LetteringUpdate(
                page_no=1,
                panels=[
                    LetteringPanelUpdate(
                        panel_index=0,
                        dialogue=[
                            Dialogue(
                                speaker="A",
                                text="編集したセリフ",
                                bubble="shout",
                                x=0.3,
                                y=0.7,
                            )
                        ],
                        sfx="バーン",
                        sfx_x=0.5,
                        sfx_y=0.2,
                    )
                ],
            ),
        )

        panel = result["work"]["scenario_json"]["pages"][0]["panels"][0]
        assert panel["dialogue"][0]["text"] == "編集したセリフ"
        assert panel["dialogue"][0]["x"] == 0.3
        assert panel["dialogue_manual"] is True
        assert panel["sfx"] == "バーン"
        assert panel["sfx_x"] == 0.5
        assert Path(result["page"]["image_path"]).exists()


def test_update_lettering_rejects_unknown_panel(monkeypatch):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        database = Database(root / "manga.db")
        work = _work_with_scenario(database)
        monkeypatch.setattr(main, "database", database)
        monkeypatch.setattr(main, "OUTPUT_DIR", root)

        with pytest.raises(HTTPException) as error:
            main.update_lettering(
                work["id"],
                LetteringUpdate(
                    page_no=1, panels=[LetteringPanelUpdate(panel_index=99)]
                ),
            )
        assert error.value.status_code == 404


def test_layout_templates_include_frames_for_the_editor():
    result = main.layout_templates()
    template = next(item for item in result["templates"] if item["id"] == "4-grid")
    assert template["panel_count"] == 4
    assert len(template["frames"]) == 4
    assert template["frames"][0]["width"] > 0
