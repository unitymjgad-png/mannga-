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
