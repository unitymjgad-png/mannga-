from backend.app.evaluate import DEFAULT_THRESHOLDS, SCORE_KEYS, SCORE_RUBRIC, failed_keys


def test_rubric_defines_score_bands_and_hard_rules():
    assert "90〜100" in SCORE_RUBRIC
    assert "吹き出しが顔に重なっている場合" in SCORE_RUBRIC
    assert "セリフが全くないページ" in SCORE_RUBRIC


def test_default_thresholds_match_provisional_criteria():
    assert DEFAULT_THRESHOLDS == {
        "顔の一貫性": 70,
        "手・体の崩れ": 70,
        "吹き出しの被り": 80,
        "読み順": 90,
        "話のつながり": 60,
    }
    assert set(DEFAULT_THRESHOLDS) == set(SCORE_KEYS)


def test_failed_keys_returns_below_threshold_items():
    scores = {"顔の一貫性": 55, "手・体の崩れ": 80, "吹き出しの被り": 85,
              "読み順": 95, "話のつながり": 40}
    assert failed_keys(scores) == ["顔の一貫性", "話のつながり"]


def test_failed_keys_empty_when_all_pass():
    scores = {key: 100 for key in SCORE_KEYS}
    assert failed_keys(scores) == []


def test_repair_actions_routing():
    from backend.app.evaluate import repair_actions
    scores = {"顔の一貫性": 50, "手・体の崩れ": 90, "吹き出しの被り": 40,
              "読み順": 95, "話のつながり": 30}
    actions = repair_actions(scores)
    assert [a["action"] for a in actions] == ["regenerate_panels", "reletter", "propose_only"]
    assert actions[0]["keys"] == ["顔の一貫性"]


def test_repair_actions_all_pass():
    from backend.app.evaluate import repair_actions
    scores = {"顔の一貫性": 90, "手・体の崩れ": 90, "吹き出しの被り": 90,
              "読み順": 95, "話のつながり": 90}
    assert repair_actions(scores) == []


def test_score_caps_reason_contradiction():
    from backend.app.evaluate import apply_score_caps
    scores = {key: 90 for key in SCORE_KEYS}
    scores["読み順"] = 95
    adjusted, caps = apply_score_caps(
        scores, {"顔の一貫性": "髪型が変わっている"}, "")
    assert adjusted["顔の一貫性"] == 59
    assert caps and caps[0]["key"] == "顔の一貫性"


def test_score_caps_uniform_high_penalized():
    from backend.app.evaluate import apply_score_caps
    scores = {key: 90 for key in SCORE_KEYS}
    adjusted, caps = apply_score_caps(scores, {}, "")
    assert all(value == 75 for value in adjusted.values())
    assert caps[-1]["key"] == "全項目"


def test_score_caps_no_change_when_consistent():
    from backend.app.evaluate import apply_score_caps
    scores = {"顔の一貫性": 75, "手・体の崩れ": 80, "吹き出しの被り": 90,
              "読み順": 95, "話のつながり": 70}
    adjusted, caps = apply_score_caps(scores, {k: "問題なし" for k in SCORE_KEYS}, "")
    assert adjusted == scores and caps == []
