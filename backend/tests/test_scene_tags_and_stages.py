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
