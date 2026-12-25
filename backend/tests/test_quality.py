from backend.app.quality import check_scenario_quality, is_valid_sfx, quality_score


def _panel(**overrides):
    panel = {
        "scene": "公園",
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
    ]
    scenario = _scenario(panels)
    assert check_scenario_quality(scenario) == []
    assert quality_score(scenario) == 100
