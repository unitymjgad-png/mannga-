from backend.app.quality import check_scenario_quality, is_valid_sfx, quality_score


def _panel(**overrides):
    panel = {
        "scene": "公園",
        "action": "猫を見つける",
        "expression": "驚き",
        "characters": ["主人公"],
        "draft_dialogue": [{"speaker": "主人公", "text": "あ、猫だ", "bubble": "normal"}],
        "dialogue": [],
        "sfx": "",
    }
    panel.update(overrides)
    return panel


def _scenario(panels, designs=None):
    return {
        "title": "テスト",
        "pages": [{"panels": panels}],
        "character_designs": designs or [{"name": "主人公", "name_en": "Hero", "design": "short hair"}],
    }


def test_valid_sfx_forms():
    assert is_valid_sfx("")
    assert is_valid_sfx("ドン")
    assert is_valid_sfx("タッタッ")
    assert is_valid_sfx("ざわ…")


def test_explanatory_sfx_is_rejected():
    assert not is_valid_sfx("紙の舞い散る音")
    assert not is_valid_sfx("風の吹く音")
    assert not is_valid_sfx("ドドドドドドドドド")


def test_no_dialogue_page_warns():
    panels = [_panel(draft_dialogue=[]) for _ in range(5)]
    codes = [w["code"] for w in check_scenario_quality(_scenario(panels))]
    assert "no_dialogue" in codes


def test_duplicate_and_repeated_dialogue_warn():
    panels = [
        _panel(draft_dialogue=[{"speaker": "主人公", "text": "投げて投げた", "bubble": "normal"}]),
        _panel(draft_dialogue=[{"speaker": "主人公", "text": "投げて投げた", "bubble": "normal"}]),
    ]
    codes = [w["code"] for w in check_scenario_quality(_scenario(panels))]
    assert "duplicate_dialogue" in codes
    assert "repeated_word" in codes


def test_unknown_speaker_and_character_warn():
    panels = [_panel(
        characters=["主人公", "謎の男"],
        draft_dialogue=[{"speaker": "謎の男", "text": "やあ", "bubble": "normal"}],
    )]
    codes = [w["code"] for w in check_scenario_quality(_scenario(panels))]
    assert "unknown_speaker" in codes
    assert "unknown_character" in codes


def test_clean_scenario_has_no_warnings_and_full_score():
    panels = [
        _panel(sfx="ドン"),
        _panel(draft_dialogue=[{"speaker": "主人公", "text": "つかまえた", "bubble": "shout"}]),
        _panel(draft_dialogue=[{"speaker": "主人公", "text": "やった", "bubble": "normal"}]),
        _panel(draft_dialogue=[{"speaker": "主人公", "text": "帰ろう", "bubble": "normal"}]),
    ]
    scenario = _scenario(panels)
    assert check_scenario_quality(scenario) == []
    assert quality_score(scenario) == 100


def test_long_dialogue_and_too_many_dialogues():
    panel = _panel(draft_dialogue=[
        {"speaker": "主人公", "text": "あ" * 50, "bubble": "normal"},
        {"speaker": "主人公", "text": "い", "bubble": "normal"},
        {"speaker": "主人公", "text": "う", "bubble": "normal"},
        {"speaker": "主人公", "text": "え", "bubble": "normal"},
    ])
    codes = [w["code"] for w in check_scenario_quality(_scenario([panel] * 4))]
    assert "long_dialogue" in codes
    assert "too_many_dialogues" in codes


def test_empty_field_and_panel_count_and_no_title():
    panel = _panel(scene="", action="", expression="")
    scenario = _scenario([panel])
    scenario["title"] = ""
    codes = [w["code"] for w in check_scenario_quality(scenario)]
    assert codes.count("empty_field") == 3
    assert "panel_count" in codes
    assert "no_title" in codes


def test_severe_warnings_only_heavy_codes():
    from backend.app.quality import severe_warnings
    panels = [_panel(draft_dialogue=[]) for _ in range(5)]
    codes = [w["code"] for w in severe_warnings(_scenario(panels))]
    assert codes == ["no_dialogue"]


def test_stage_direction_dialogue_detected_and_severe():
    from backend.app.quality import (
        check_scenario_quality, is_stage_direction_dialogue, severe_warnings)
    assert is_stage_direction_dialogue("戸惑い")
    assert is_stage_direction_dialogue("（驚く）")
    assert is_stage_direction_dialogue("ため息", {"expression": "ため息"})
    assert not is_stage_direction_dialogue("戸惑ってる…")
    assert not is_stage_direction_dialogue("あの手紙…！")
    scenario = {"title": "t", "pages": [{"panels": [
        {"scene": "駅", "action": "立つ", "expression": "戸惑い",
         "composition": "wide_shot", "characters": ["主人公"],
         "draft_dialogue": [{"speaker": "主人公", "text": "戸惑い", "bubble": "normal"}],
         "sfx": ""},
    ]}]}
    codes = [w["code"] for w in check_scenario_quality(scenario)]
    assert "stage_direction_dialogue" in codes
    assert any(w["code"] == "stage_direction_dialogue"
               for w in severe_warnings(scenario))
