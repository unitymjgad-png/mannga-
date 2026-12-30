from backend.app.image_generate import STAGE_CONFIG, build_panel_prompt
from backend.app.scene_tags import check_scene_tags, scene_tag_spec


def test_stage_config_progresses_steps():
    stages = ["rough", "draft", "line", "final"]
    steps = [STAGE_CONFIG[s]["steps"] for s in stages]
    assert steps == sorted(steps)
    assert STAGE_CONFIG["rough"]["size_scale"] < STAGE_CONFIG["final"]["size_scale"]
    suffixes = [STAGE_CONFIG[s]["suffix"] for s in stages]
    assert len(set(suffixes)) == len(suffixes)


def test_build_panel_prompt_accepts_all_stages():
    panel = {"image_description_en": "a woman standing in a cafe", "characters": ["A"]}
    for stage in STAGE_CONFIG:
        prompt = build_panel_prompt(panel, stage)
        assert "a woman standing in a cafe" in prompt


def test_scene_tag_spec_and_warnings():
    assert scene_tag_spec("climax")["size"] == "large"
    assert scene_tag_spec("unknown") == {}
    panels = [
        {"scene_tag": "climax", "size": "small", "dialogue": [{"text": "a"}, {"text": "b"}]},
        {"scene_tag": "silent_beat", "dialogue": []},
        {"scene_tag": "silent_beat", "dialogue": []},
    ]
    codes = [w["code"] for w in check_scene_tags(panels)]
    assert "climax_not_large" in codes
    assert "scene_tag_dialogue_over" in codes
    assert "too_many_silent_beats" in codes


def test_previous_stage_image(tmp_path):
    from backend.app.image_generate import STAGE_CONFIG, previous_stage_image
    assert STAGE_CONFIG["draft"]["strength"] == 0.75
    assert previous_stage_image(tmp_path, 1, "rough") is None
    assert previous_stage_image(tmp_path, 1, "draft") is None
    (tmp_path / "panel-1-rough.png").write_bytes(b"x")
    assert previous_stage_image(tmp_path, 1, "draft") is not None
    assert previous_stage_image(tmp_path, 2, "draft") is None


def test_ensure_must_keep_fills_from_design():
    from backend.app.image_generate import ensure_must_keep
    designs = [{"name": "葵", "design": "long black hair, blue eyes, white shirt, smile"}]
    result = ensure_must_keep(designs)
    assert result[0]["must_keep"] == "long black hair, blue eyes, white shirt"
    kept = ensure_must_keep([{"name": "葵", "design": "x", "must_keep": "fixed"}])
    assert kept[0]["must_keep"] == "fixed"


def test_expression_level_by_scene_tag():
    from backend.app.scene_tags import expression_prompt, scene_tag_spec
    assert scene_tag_spec("climax")["expression_level"] == 3
    assert scene_tag_spec("climax")["face_closeup"] is True
    assert "calm" in expression_prompt({"scene_tag": "daily"})
    assert "overwhelmed" in expression_prompt({"scene_tag": "climax"})
    assert "soft warm" in expression_prompt(
        {"scene_tag": "climax", "expression_level": 1})
    assert expression_prompt({}) == ""


def test_climax_without_face_closeup_warns():
    from backend.app.scene_tags import check_scene_tags
    warnings = check_scene_tags([
        {"scene_tag": "daily", "dialogue": []},
        {"scene_tag": "climax", "size": "large", "dialogue": []},
    ])
    # climax自体がface_closeupなので警告なし
    assert not any(w["code"] == "no_face_closeup" for w in warnings)
