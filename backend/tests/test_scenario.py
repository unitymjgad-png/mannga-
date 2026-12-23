import json

import pytest

from backend.app.models import Scenario
from backend.app.scenario import (
    ScenarioGenerationError,
    clean_and_parse,
    validate_generated_scenario,
)


def test_clean_and_parse_json_fence():
    raw = """```json
    {"title":"テスト","pages":[{"panels":[
      {"size":"large","scene":"朝","dialogue":[{"speaker":"主人公","text":"こんにちは","bubble":"normal"}]},
      {"size":"medium","scene":"駅","dialogue":[]},
      {"size":"small","scene":"夕方","dialogue":[]},
      {"size":"medium","scene":"帰宅","dialogue":[]}
    ]}]}
    ```"""

    parsed = clean_and_parse(raw)
    scenario = Scenario.parse_obj(parsed)

    assert scenario.title == "テスト"
    assert len(scenario.pages[0].panels) == 4


def test_clean_and_parse_trailing_comma():
    raw = '{"title":"テスト","pages":[{"panels":[{"scene":"場面",},],}],}'

    parsed = clean_and_parse(raw)

    assert parsed["title"] == "テスト"


def test_clean_and_parse_normalizes_character_expression_lists():
    raw = json.dumps({
        "title": "忘れ物",
        "pages": [{
            "panels": [{
                "expression": ["飼い主:困った顔", "猫:無邪気な目"],
            }],
        }],
    }, ensure_ascii=False)

    parsed = clean_and_parse(raw)
    scenario = Scenario.parse_obj(parsed)

    assert scenario.pages[0].panels[0].expression == "飼い主:困った顔、猫:無邪気な目"


def _generated_scenario(panel_count=5):
    compositions = [
        "wide_shot",
        "close_up_eyes",
        "over_shoulder",
        "low_angle",
        "action_blur",
        "detail",
        "high_angle",
    ]
    panels = [
        {
            "size": "large" if index == 4 else "normal",
            "effect": "none",
            "composition": compositions[index],
            "scene": "場面{}".format(index + 1),
            "characters": [],
            "action": "動作{}".format(index + 1),
            "expression": "",
            "dialogue": [],
            "sfx": "",
        }
        for index in range(panel_count)
    ]
    return {"title": "動的構図", "pages": [{"panels": panels}]}


def test_generated_scenario_accepts_five_to_seven_panels_and_required_tags():
    for panel_count in range(5, 8):
        validate_generated_scenario(_generated_scenario(panel_count))


def test_generated_scenario_rejects_four_panels_and_repeated_compositions():
    with pytest.raises(ScenarioGenerationError, match="5〜7"):
        validate_generated_scenario(_generated_scenario(4))

    scenario = _generated_scenario()
    scenario["pages"][0]["panels"][1]["composition"] = "wide_shot"
    with pytest.raises(ScenarioGenerationError, match="隣り合う"):
        validate_generated_scenario(scenario)


def test_generated_scenario_requires_size_effect_and_composition_fields():
    scenario = _generated_scenario()
    del scenario["pages"][0]["panels"][0]["effect"]
    with pytest.raises(ScenarioGenerationError, match="size、effect、composition"):
        validate_generated_scenario(scenario)


def test_generated_scenario_requires_climax_effect_tags():
    scenario = _generated_scenario()
    scenario["pages"][0]["panels"][4]["size"] = "normal"
    with pytest.raises(ScenarioGenerationError, match="山場"):
        validate_generated_scenario(scenario)

    scenario["pages"][0]["panels"][4]["size"] = "normal"
    scenario["pages"][0]["panels"][4]["effect"] = "invalid"
    with pytest.raises(ScenarioGenerationError, match="effect"):
        validate_generated_scenario(scenario)
