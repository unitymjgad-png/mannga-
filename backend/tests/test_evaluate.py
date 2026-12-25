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
