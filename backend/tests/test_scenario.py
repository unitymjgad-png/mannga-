import json

from backend.app.models import Scenario
from backend.app.scenario import clean_and_parse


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
