from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from backend.app.layout import choose_template, render_placeholder_page
from backend.app.image_generate import build_panel_prompt
from backend.app.evaluate import clean_json


def test_choose_template():
    assert choose_template(4, "") == "4-grid"
    assert choose_template(6, "story-vertical") == "story-vertical"
    assert choose_template(2, "story-vertical") == "story-vertical"


def test_render_placeholder_page():
    scenario = {
        "title": "テスト",
        "pages": [{
            "panels": [
                {
                    "scene": "玄関",
                    "action": "猫を発見",
                    "expression": "驚き",
                    "dialogue": [{"speaker": "主人公", "text": "これは！", "bubble": "shout"}],
                    "sfx": "ドン",
                },
                {"scene": "室内", "dialogue": [], "sfx": ""},
                {"scene": "窓辺", "dialogue": [], "sfx": ""},
                {"scene": "玄関", "dialogue": [], "sfx": ""},
            ],
        }],
    }
    with TemporaryDirectory() as directory:
        output = Path(directory) / "page.png"
        render_placeholder_page(scenario, "", output)
        assert output.exists()
        with Image.open(output) as image:
            assert image.size == (1200, 1600)


def test_build_panel_prompt():
    panel = {
        "scene": "玄関",
        "action": "主人公が驚く",
        "expression": "驚き",
    }
    prompt = build_panel_prompt(panel, {})

    assert "Japanese manga comic panel" in prompt
    assert "玄関" in prompt
    assert "no text" in prompt


def test_clean_evaluation_json():
    result = clean_json(
        '```json\n{"顔の一貫性":70,"手・体の崩れ":80,'
        '"吹き出しの被り":90,"読み順":95,"話のつながり":60,'
        '"detail":"問題なし","failed_panels":[3]}\n```'
    )
    assert result["顔の一貫性"] == 70
    assert result["failed_panels"] == [3]
