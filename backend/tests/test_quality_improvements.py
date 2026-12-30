"""1ページ完成度を上げるための品質改善（第2回）のテスト。"""
from backend.app import layout
from backend.app.director import plan_pages
from backend.app.evaluate import repair_actions
from backend.app.image_generate import (
    build_panel_prompt,
    frame_aspects_for_pages,
    panel_image_size,
)
from backend.app.lettering import choose_dialogue_position, sfx_font_size
from backend.app.quality import check_scenario_quality


def test_dynamic_templates_stagger_dividers():
    for count in (5, 6, 7):
        frames = layout.TEMPLATES["dynamic-{}".format(count)]
        dividers = []
        for index in range(0, count - 1, 2):
            right, left = frames[index], frames[index + 1]
            if right.y != left.y:
                continue
            dividers.append(left.x + left.width)
        assert len(set(dividers)) == len(dividers), "段ごとの区切り位置がずれている"


def test_panel_image_size_matches_frame_aspect():
    assert panel_image_size(1160, 752)[0] > panel_image_size(1160, 752)[1]
    assert panel_image_size(340, 630)[1] > panel_image_size(340, 630)[0]
    assert panel_image_size(0, 0) == (832, 832)
    for width, height in (panel_image_size(640, 320), panel_image_size(500, 800)):
        assert width % 64 == 0 and height % 64 == 0


def test_frame_aspects_cover_all_panels():
    pages = [{"panels": [{}] * 5}, {"panels": [{}] * 6}]
    aspects = frame_aspects_for_pages(pages)
    assert sorted(aspects) == list(range(1, 12))


def test_build_panel_prompt_count_and_anatomy():
    panel = {
        "image_description_en": "two adults talking at a cafe",
        "characters": ["主人公", "相手役"],
        "composition": "medium_shot",
    }
    prompt = build_panel_prompt(panel)
    assert "exactly two characters" in prompt
    assert "five natural fingers" in prompt
    solo = build_panel_prompt({**panel, "characters": ["主人公"]})
    assert "exactly one character" in solo


def test_build_panel_prompt_injects_fixed_character_block():
    bible = {
        "characters": [{
            "name": "主人公", "name_en": "protagonist",
            "prompt_block": "protagonist, long black hair, red eyes",
            "negative_block": "", "reference_image": "", "lora": "",
            "lora_weight": None, "ip_adapter_weight": None,
        }],
        "style_profile": "clean ink lines",
        "locations": [],
    }
    panel = {
        "image_description_en": "standing by a window",
        "characters": ["主人公"],
        "composition": "medium_shot",
    }
    prompt = build_panel_prompt(panel, bible=bible)
    assert "long black hair" in prompt
    assert "clean ink lines" in prompt


def test_dialogue_position_avoids_tail_crossing_other_face():
    frame = (0, 0, 800, 600)
    speaker_face = (80, 380, 220, 520)      # 左下の話者
    other_face = (580, 380, 720, 520)       # 右下の相手
    x, y = choose_dialogue_position(
        frame, 180, 220, [speaker_face, other_face], [],
        reading_index=0, reading_count=1, speaker_face=speaker_face,
    )
    # 話者と同じ左側に置かれる（しっぽが相手の顔を横切らない）
    assert x + 90 < 400


def test_sfx_font_size_scales_with_intensity():
    quiet = sfx_font_size("さら", 600, 400)
    loud = sfx_font_size("ドン！", 600, 400)
    assert loud > quiet
    long_word = sfx_font_size("ドドドドドドドド", 400, 400)
    assert long_word <= 84


def _scenario(panels):
    return {"title": "テスト", "pages": [{"panels": panels}]}


def _panel(**overrides):
    panel = {
        "size": "normal", "effect": "none", "composition": "medium_shot",
        "scene": "部屋", "characters": ["主人公"], "action": "話す",
        "expression": "笑顔",
        "draft_dialogue": [{"speaker": "主人公", "text": "やあ", "bubble": "normal"}],
        "dialogue": [], "sfx": "", "transition": "none",
    }
    panel.update(overrides)
    return panel


def test_quality_warns_showcase_overuse():
    panels = [
        _panel(composition="wide_shot", effect="breakout", size="large"),
        _panel(composition="medium_shot", effect="bleed"),
        _panel(composition="close_up_eyes"),
        _panel(composition="over_shoulder"),
        _panel(composition="low_angle"),
    ]
    codes = [w["code"] for w in check_scenario_quality(_scenario(panels))]
    assert "showcase_overuse" in codes


def test_quality_warns_transition_close_up():
    panels = [
        _panel(composition="wide_shot"),
        _panel(composition="medium_shot"),
        _panel(composition="close_up_eyes", transition="scene_change",
               scene="駅前"),
        _panel(composition="over_shoulder", scene="駅前"),
        _panel(composition="low_angle", scene="駅前", size="large"),
    ]
    codes = [w["code"] for w in check_scenario_quality(_scenario(panels))]
    assert "transition_close_up" in codes


def test_director_spread_and_panel_counts():
    pages = plan_pages(8)
    assert all(5 <= page["panel_count"] <= 7 for page in pages)
    assert pages[0]["spread_side"] == "left"
    assert pages[1]["spread_side"] == "right"
    assert pages[2]["after_page_turn"] is True


def test_repair_actions_hands_route_to_inpaint():
    scores = {"顔の一貫性": 90, "手・体の崩れ": 40, "吹き出しの被り": 90,
              "読み順": 95, "話のつながり": 90}
    actions = repair_actions(scores)
    assert actions[0]["action"] == "inpaint_hands"


def test_generation_prompt_includes_director_plan_for_multi_page():
    from backend.app.scenario import build_generation_prompt
    prompt = build_generation_prompt("入力", page_count=4)
    assert "全体構成（上位計画）" in prompt
    assert "クライマックス" in prompt
    single = build_generation_prompt("入力", page_count=1)
    assert "全体構成（上位計画）" not in single


def test_strip_design_parentheticals_removes_legacy_design_injection():
    from backend.app.image_generate import strip_design_parentheticals

    description = (
        "Kenta (a tall man with short messy black hair, dark eyes, "
        "navy jacket and white shirt) meets Misaki (long straight black "
        "hair, brown eyes, beige knit sweater) at the station."
    )
    stripped = strip_design_parentheticals(description)
    assert stripped == "Kenta meets Misaki at the station."
    # 短い括弧は残す
    assert strip_design_parentheticals("She smiles (softly).") == "She smiles (softly)."


def test_extreme_compositions_are_softened_to_character_shots():
    from backend.app.image_generate import CAMERA_COMPOSITIONS, build_panel_prompt

    assert "both eyes visible" in CAMERA_COMPOSITIONS["close_up_eyes"]
    assert "characters clearly visible" in CAMERA_COMPOSITIONS["wide_shot"]
    panel = {
        "characters": ["春樹"],
        "composition": "close_up_eyes",
        "image_description_en": "Haruki looks up at the cafe entrance.",
    }
    prompt = build_panel_prompt(panel)
    assert "face close-up portrait" in prompt
