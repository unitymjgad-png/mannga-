import json
import re
from typing import Dict, Optional, Tuple

import requests

from .models import Scenario


class ScenarioGenerationError(Exception):
    pass


def build_prompt(input_data: Dict) -> str:
    characters = input_data.get("characters", [])
    character_lines = []
    for character in characters:
        role = "主人公" if character.get("role") == "protagonist" else "相手役"
        character_lines.append(
            "{}: 年齢層={}, 髪型={}, 服装={}, 性格={}".format(
                role,
                character.get("age_group", ""),
                character.get("hairstyle", ""),
                character.get("clothing", ""),
                character.get("personality", ""),
            )
        )

    return (
        "ジャンル={genre}\n"
        "雰囲気={mood}\n"
        "形式={format}\n"
        "結末={ending}\n"
        "キャラ属性:\n{characters}\n"
        "あらすじ={synopsis}\n"
    ).format(
        genre=input_data["genre"],
        mood=input_data.get("mood", ""),
        format=input_data.get("format", "1-page"),
        ending=input_data.get("ending", ""),
        characters="\n".join(character_lines) or "なし",
        synopsis=input_data["synopsis"],
    )


def build_generation_prompt(prompt: str) -> str:
    few_shot = """
例:
{"title":"忘れ物","pages":[{"panels":[
{"size":"medium","scene":"朝の通学路","characters":["主人公","相手役"],"action":"主人公がノートを探す","expression":"困った顔","composition":"左から右へ読める余白","dialogue":[{"speaker":"主人公","text":"ノートを忘れた","bubble":"normal"}],"sfx":""},
{"size":"small","scene":"教室","characters":["主人公","相手役"],"action":"相手役がノートを差し出す","expression":"微笑む","composition":"吹き出しは右上","dialogue":[{"speaker":"相手役","text":"これは？","bubble":"normal"}],"sfx":""},
{"size":"medium","scene":"教室の窓辺","characters":["主人公","相手役"],"action":"主人公が気づく","expression":"驚き","composition":"中央に人物","dialogue":[{"speaker":"主人公","text":"僕のノート！","bubble":"shout"}],"sfx":"ドン"},
{"size":"small","scene":"教室","characters":["主人公","相手役"],"action":"二人が笑う","expression":"笑顔","composition":"余韻の余白","dialogue":[{"speaker":"相手役","text":"次も忘れないでね","bubble":"normal"}],"sfx":""}
]}]}
"""
    return (
        "あなたは漫画シナリオライターです。\n"
        "次の入力から4〜6コマの1ページ漫画を作り、JSONだけを返してください。\n"
        "説明文、コードフェンス、前置きは禁止です。\n"
        "各panelはsize, scene, characters, action, expression, composition, dialogue, sfxを持ちます。\n"
        "expressionは必ず文字列にしてください。複数キャラ分の表情は「飼い主:困った顔、猫:無邪気な目」のように1つの文字列にまとめ、配列にはしないでください。\n"
        "sizeはlarge、medium、smallのいずれかです。\n"
        "dialogueの各要素はspeaker、text、bubbleを持ちます。bubbleはnormal、shout、thought、whisperです。\n"
        "話の流れと読み順を自然にし、結末を含めてください。\n\n"
        + few_shot
        + "\n入力:\n"
        + prompt
        + "\n出力:"
    )


def clean_and_parse(raw: str) -> Dict:
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)

    candidates = [text]
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match:
        candidates.append(match.group(0))

    last_error = None
    for candidate in candidates:
        candidate = candidate.strip()
        candidate = re.sub(r",(\s*[}\]])", r"\1", candidate)
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                pages = parsed.get("pages", [])
                for page in (pages if isinstance(pages, list) else []):
                    if not isinstance(page, dict):
                        continue
                    panels = page.get("panels", [])
                    for panel in (panels if isinstance(panels, list) else []):
                        if not isinstance(panel, dict):
                            continue
                        expression = panel.get("expression")
                        if isinstance(expression, list) and all(
                            isinstance(item, str) for item in expression
                        ):
                            panel["expression"] = "、".join(
                                item.strip() for item in expression if item.strip()
                            )
            return parsed
        except json.JSONDecodeError as error:
            last_error = error

    raise ScenarioGenerationError("JSON parse failed: {}".format(last_error))


def generate_scenario(
    prompt: str,
    ollama_url: str,
    model: str,
    timeout: int = 120,
) -> Tuple[Dict, Optional[str]]:
    system_prompt = build_generation_prompt(prompt)
    payload = {
        "model": model,
        "prompt": system_prompt,
        "stream": False,
        "format": "json",
        "keep_alive": "10m",
        "options": {"temperature": 0.7},
    }

    last_error = None
    last_raw = None
    for attempt in range(2):
        if attempt == 1:
            payload["prompt"] = (
                system_prompt
                + "\n前回の出力はJSONとして無効でした。"
                + "スキーマに厳密に従い、コマ数は4〜6、有効なJSONのみを返してください。"
            )

        try:
            response = requests.post(
                ollama_url.rstrip("/") + "/api/generate",
                json=payload,
                timeout=timeout,
            )
            response.raise_for_status()
            data = response.json()
            last_raw = data.get("response", "")
            parsed = clean_and_parse(last_raw)
            return Scenario.parse_obj(parsed).dict(), None
        except requests.RequestException as error:
            last_error = "Ollama接続エラー: {}".format(error)
        except ScenarioGenerationError as error:
            last_error = str(error)
        except Exception as error:
            last_error = "スキーマ検証エラー: {}".format(error)

    if last_raw:
        return {}, "{}\n\n生出力:\n{}".format(last_error, last_raw)
    return {}, last_error
