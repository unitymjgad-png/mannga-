import json

import pytest

from backend.app.models import CharacterConceptRequest, Scenario, ScenarioInput
from backend.app.scenario import (
    ScenarioGenerationError,
    build_prompt,
    clean_and_parse,
    generate_character_concepts,
    generate_scenario,
    generate_story_text,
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
            "draft_dialogue": [],
            "dialogue": [],
            "dialogue_manual": False,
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


def test_scenario_model_accepts_the_24_page_target_and_rejects_more():
    page = _generated_scenario()["pages"][0]
    scenario = {"title": "長編", "pages": [page for _ in range(24)]}
    request = ScenarioInput(
        genre="冒険",
        page_count=24,
        synopsis="長編のテスト",
    )
    assert request.page_count == 24
    assert len(Scenario.parse_obj(scenario).pages) == 24
    with pytest.raises(ScenarioGenerationError, match="1〜24"):
        validate_generated_scenario({**scenario, "pages": scenario["pages"] + [page]})


def test_character_profiles_are_included_in_the_scenario_prompt():
    prompt = build_prompt({
        "genre": "冒険",
        "mood": "爽やか",
        "page_count": 2,
        "synopsis": "二人が迷子の猫を探す",
        "characters": [{
            "role": "protagonist",
            "name": "アオ",
            "role_label": "主人公",
            "age_group": "10代",
            "hairstyle": "青い短髪",
            "clothing": "黄色い上着",
            "personality": "好奇心旺盛",
            "visual_design": "青い短髪、黄色い上着、緑の目",
        }],
    })

    assert "主人公「アオ」" in prompt
    assert "青い短髪、黄色い上着、緑の目" in prompt


def test_character_concept_generation_returns_two_validated_profiles(monkeypatch):
    observed = {}
    response_data = {
        "characters": [
            {
                "name": "アオ",
                "role": "protagonist",
                "role_label": "主人公",
                "age_group": "10代",
                "hairstyle": "青い短髪",
                "clothing": "黄色い上着",
                "personality": "好奇心旺盛",
                "visual_design": "青い短髪、黄色い上着、緑の目",
            },
            {
                "name": "ミドリ",
                "role": "other",
                "role_label": "相棒",
                "age_group": "10代",
                "hairstyle": "緑の長い三つ編み",
                "clothing": "白いコート",
                "personality": "慎重で優しい",
                "visual_design": "緑の三つ編み、白いコート、琥珀色の目",
            },
        ],
    }

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"response": json_module.dumps(response_data, ensure_ascii=False)}

    json_module = json

    def fake_post(url, json, timeout):
        observed.update({"payload": json, "timeout": timeout})
        return Response()

    monkeypatch.setattr("backend.app.scenario.requests.post", fake_post)
    characters, error = generate_character_concepts(
        CharacterConceptRequest(
            genre="冒険",
            synopsis="二人が迷子の猫を探す",
        ),
        "http://localhost:11434",
        "qwen3:14b",
    )

    assert error is None
    assert [item["name"] for item in characters] == ["アオ", "ミドリ"]
    assert observed["payload"]["keep_alive"] == 0
    assert "恋愛関係を勝手に加えない" in observed["payload"]["prompt"]


def test_character_concept_generation_rejects_missing_or_duplicate_roles(monkeypatch):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "response": json.dumps(
                    {"characters": [{"name": "アオ", "role": "protagonist"}] * 2},
                    ensure_ascii=False,
                )
            }

    monkeypatch.setattr(
        "backend.app.scenario.requests.post",
        lambda *args, **kwargs: Response(),
    )
    characters, error = generate_character_concepts(
        CharacterConceptRequest(genre="日常", synopsis="猫と暮らす"),
        "http://localhost:11434",
        "qwen3:14b",
    )

    assert characters == []
    assert error and ("2人" in error or "必須項目" in error)


def test_generated_scenario_requires_size_effect_and_composition_fields():
    scenario = _generated_scenario()
    del scenario["pages"][0]["panels"][0]["effect"]
    with pytest.raises(ScenarioGenerationError, match="size、effect、composition"):
        validate_generated_scenario(scenario)


def test_generated_scenario_requires_draft_dialogue_and_keeps_final_dialogue_empty():
    scenario = _generated_scenario()
    scenario["pages"][0]["panels"][0]["dialogue"] = []

    validate_generated_scenario(scenario)
    parsed = Scenario.parse_obj(scenario)
    assert parsed.pages[0].panels[0].draft_dialogue == []
    assert parsed.pages[0].panels[0].dialogue == []

    del scenario["pages"][0]["panels"][0]["draft_dialogue"]
    with pytest.raises(ScenarioGenerationError, match="draft_dialogue"):
        validate_generated_scenario(scenario)

    scenario = _generated_scenario()
    scenario["pages"][0]["panels"][0]["dialogue"] = [
        {"speaker": "主人公", "text": "確定稿", "bubble": "normal"}
    ]
    with pytest.raises(ScenarioGenerationError, match="空配列"):
        validate_generated_scenario(scenario)


def test_scenario_generation_unloads_ollama_model_after_request(monkeypatch):
    captured = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"response": json.dumps(_generated_scenario(), ensure_ascii=False)}

    def fake_post(url, json, timeout):
        captured.update(json)
        return Response()

    monkeypatch.setattr("backend.app.scenario.requests.post", fake_post)
    generated, error = generate_scenario(
        "日常漫画",
        "http://localhost:11434",
        "qwen3:14b",
        story_text="猫が忘れ物を見つけ、最後に飼い主を助ける物語。",
    )

    assert error is None
    assert generated["pages"][0]["panels"][0]["dialogue"] == []
    assert generated["story_text"] == "猫が忘れ物を見つけ、最後に飼い主を助ける物語。"
    assert "先に作成した短い物語文" in captured["prompt"]
    assert captured["keep_alive"] == 0


def test_scenario_generation_retry_includes_validation_error(monkeypatch):
    invalid = _generated_scenario()
    invalid["pages"][0]["panels"][4]["size"] = "normal"
    responses = [invalid, _generated_scenario()]
    prompts = []

    class Response:
        def __init__(self, scenario):
            self.scenario = scenario

        def raise_for_status(self):
            pass

        def json(self):
            return {"response": json.dumps(self.scenario, ensure_ascii=False)}

    def fake_post(url, json, timeout):
        prompts.append(json["prompt"])
        return Response(responses.pop(0))

    monkeypatch.setattr("backend.app.scenario.requests.post", fake_post)
    generated, error = generate_scenario(
        "日常漫画",
        "http://localhost:11434",
        "qwen3:14b",
    )

    assert error is None
    assert generated["title"] == "動的構図"
    assert "1ページ目の山場のコマ" in prompts[1]


def test_story_text_generation_is_plain_text_and_unloads_model(monkeypatch):
    captured = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"response": "猫は手紙を見つけた。\n飼い主を追いかけ、誤解も解けた。"}

    def fake_post(url, json, timeout):
        captured.update(json)
        return Response()

    monkeypatch.setattr("backend.app.scenario.requests.post", fake_post)
    story_text, error = generate_story_text(
        "猫が飼い主を助ける",
        "http://localhost:11434",
        "qwen3:14b",
    )

    assert error is None
    assert story_text.startswith("猫は手紙を見つけた")
    assert "物語文だけ" in captured["prompt"]
    assert captured["keep_alive"] == 0


def test_generated_scenario_requires_climax_effect_tags():
    scenario = _generated_scenario()
    scenario["pages"][0]["panels"][4]["size"] = "normal"
    with pytest.raises(ScenarioGenerationError, match="山場"):
        validate_generated_scenario(scenario)

    scenario["pages"][0]["panels"][4]["size"] = "normal"
    scenario["pages"][0]["panels"][4]["effect"] = "invalid"
    with pytest.raises(ScenarioGenerationError, match="effect"):
        validate_generated_scenario(scenario)


def test_clean_and_parse_recovers_truncated_json():
    from backend.app.scenario import clean_and_parse

    raw = '{"title": "テスト", "pages": [{"panels": [{"scene": "カフェ", "dialogue": []}'
    parsed = clean_and_parse(raw)
    assert parsed["title"] == "テスト"
    assert parsed["pages"][0]["panels"][0]["scene"] == "カフェ"
