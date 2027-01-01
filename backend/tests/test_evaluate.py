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


def test_merge_geometry_audits_routes_split_face_to_regenerate():
    from backend.app.evaluate import merge_geometry_audits
    result = {
        "scores": {"顔の一貫性": 90, "手・体の崩れ": 85, "吹き出しの被り": 90,
                   "読み順": 95, "話のつながり": 80},
        "failed_panels": [], "detail": "問題なし", "score_caps": [],
    }
    audits = [{"panel_no": 3, "code": "split_face",
               "message": "顔が分割されて描かれている疑いがあります（再生成推奨）"}]
    merged = merge_geometry_audits(result, audits)
    assert merged["failed_panels"] == [3]
    assert merged["scores"]["顔の一貫性"] == 59
    assert any(a["action"] == "regenerate_panels"
               for a in merged["repair_actions"])
    assert "幾何監査" in merged["detail"]


def test_merge_geometry_audits_empty_is_noop():
    from backend.app.evaluate import merge_geometry_audits
    result = {"scores": {"顔の一貫性": 90}, "failed_panels": [1]}
    assert merge_geometry_audits(result, []) is result


def test_negative_prompt_covers_text_and_split_face_artifacts():
    from backend.app.image_generate import NEGATIVE_PROMPT
    for word in ("gibberish text", "kanji", "logo", "split face", "diptych"):
        assert word in NEGATIVE_PROMPT


def test_close_up_composition_is_bust_portrait_with_negative():
    from backend.app.image_generate import (
        CAMERA_COMPOSITIONS, build_panel_prompt, composition_negative)
    assert "head and shoulders" in CAMERA_COMPOSITIONS["close_up_eyes"]
    panel = {"composition": "close_up_eyes", "characters": ["美咲"],
             "image_description_en": "A woman smiles at a cafe table."}
    prompt = build_panel_prompt(panel)
    assert "head and shoulders" in prompt
    assert "extreme close-up" in composition_negative(panel)
    assert "single eye" in composition_negative(panel)
    assert "giant eye" in composition_negative({"composition": "medium_shot"})


def test_split_screen_audit_caps_score_and_regenerates():
    from backend.app.evaluate import merge_geometry_audits
    result = {"scores": {"顔の一貫性": 90}, "failed_panels": []}
    audits = [{"panel_no": 4, "code": "split_screen",
               "message": "コマが縦の仕切り線で分割画面化している疑いがあります（再生成推奨）"}]
    merged = merge_geometry_audits(result, audits)
    assert merged["failed_panels"] == [4]
    assert merged["scores"]["顔の一貫性"] == 59
    assert any(a["action"] == "regenerate_panels" for a in merged["repair_actions"])


def test_evaluate_prompt_example_has_no_cap_keywords():
    """形式例の理由に上限キーワードを入れない。

    例に「髪型にばらつき」（顔69上限）があるとVLMが写し、
    実品質と無関係に顔69へ張り付く疑いがあった。
    """
    import inspect
    from backend.app import evaluate
    source = inspect.getsource(evaluate.evaluate_page)
    example = source.split("形式例")[1]
    for keywords, _cap in evaluate.REASON_CAPS["顔の一貫性"]:
        for word in keywords:
            assert word not in example
