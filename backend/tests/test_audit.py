from backend.app.audit import audit_scenario


def _scenario(**overrides):
    scenario = {
        "title": "雨上がりの約束",
        "character_designs": [{
            "name": "葵", "name_en": "Aoi",
            "design": "黒髪ロング、青い目、白いシャツ",
            "must_keep": "黒髪ロングと白いシャツを固定", "must_avoid": "",
        }],
        "pages": [{"panels": [
            {"scene": "駅前", "characters": ["葵"], "action": "待つ",
             "expression": "不安", "composition": "wide_shot", "size": "large",
             "dialogue": [{"speaker": "葵", "text": "来るかな"}]},
            {"scene": "駅前", "characters": ["葵"], "action": "振り向く",
             "expression": "驚き", "composition": "close_up_eyes",
             "dialogue": [{"speaker": "葵", "text": "あ"}]},
            {"scene": "駅前", "characters": ["葵"], "action": "笑う",
             "expression": "笑顔", "composition": "medium_shot",
             "dialogue": [{"speaker": "葵", "text": "よかった"}]},
        ]}],
    }
    scenario.update(overrides)
    return scenario


def test_audit_ready_when_complete():
    result = audit_scenario(_scenario())
    assert result["ready"] is True
    assert result["blockers"] == []


def test_audit_blocks_missing_must_keep():
    scenario = _scenario()
    scenario["character_designs"][0]["must_keep"] = ""
    result = audit_scenario(scenario)
    assert result["ready"] is False
    assert any(b["code"] == "no_must_keep" for b in result["blockers"])


def test_audit_blocks_no_designs():
    result = audit_scenario(_scenario(character_designs=[]))
    assert result["ready"] is False
    assert any(b["code"] == "no_character_designs" for b in result["blockers"])


def test_audit_warns_crowded_panel():
    scenario = _scenario()
    scenario["pages"][0]["panels"][0]["characters"] = ["葵", "B", "C", "D"]
    result = audit_scenario(scenario)
    assert any(w["code"] == "crowded_panel" for w in result["warnings"])
