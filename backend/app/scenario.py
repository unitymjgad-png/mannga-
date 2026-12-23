import json
import re
from typing import Dict, Optional, Tuple

import requests

from .models import Scenario


class ScenarioGenerationError(Exception):
    pass


COMPOSITIONS = {
    "wide_shot",
    "medium_shot",
    "close_up_eyes",
    "low_angle",
    "high_angle",
    "action_blur",
    "over_shoulder",
    "dutch_angle",
    "detail",
}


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
{"title":"落ちてきた手紙","pages":[{"panels":[
{"size":"normal","effect":"none","composition":"wide_shot","scene":"駅前","characters":["主人公"],"action":"風で手紙が飛ぶ","expression":"驚く","dialogue":[],"sfx":""},
{"size":"normal","effect":"none","composition":"close_up_eyes","scene":"駅前","characters":["主人公"],"action":"手紙に気づく","expression":"集中","dialogue":[],"sfx":""},
{"size":"normal","effect":"none","composition":"over_shoulder","scene":"横断歩道","characters":["主人公"],"action":"走り出す","expression":"決意","dialogue":[],"sfx":"タッ"},
{"size":"normal","effect":"none","composition":"low_angle","scene":"横断歩道","characters":["主人公"],"action":"手を伸ばす","expression":"真剣","dialogue":[],"sfx":""},
{"size":"large","effect":"breakout","composition":"action_blur","scene":"横断歩道","characters":["主人公"],"action":"風を切って手紙をつかむ","expression":"集中","dialogue":[],"sfx":"バッ"}
]}]}
"""
    return (
        "あなたは漫画シナリオライターです。\n"
        "次の入力から1ページ5〜7コマの漫画を作り、JSONだけを返してください。\n"
        "説明文、コードフェンス、前置きは禁止です。\n"
        "全panelにsize, effect, composition, scene, characters, action, expression, dialogue, sfxを必ず含めます。\n"
        "sizeはnormalまたはlarge、effectはnone、breakout、bleedのいずれかです。\n"
        "compositionはwide_shot, medium_shot, close_up_eyes, low_angle, high_angle, action_blur, over_shoulder, dutch_angle, detailから選び、隣り合うコマで同じ値を使いません。\n"
        "1〜2コマ目は状況提示、3〜4コマ目は会話や緊張の積み上げ、終盤は動作・感情の山場、最後はオチまたは余韻にします。\n"
        "5コマ構成は5コマ目に山場と結末をまとめ、6コマ構成は5コマ目を山場・6コマ目を結末、7コマ構成は5〜6コマ目を山場・7コマ目を結末にします。\n"
        "山場に当たるコマの少なくとも1つはsize=largeまたはeffect=breakoutにします。\n"
        "コマサイズは通常はnormalを使い、構図を意図的に強調するときだけlargeにします。\n"
        "expressionは必ず文字列にしてください。複数キャラ分の表情は「飼い主:困った顔、猫:無邪気な目」のように1つの文字列にまとめ、配列にはしないでください。\n"
        "dialogueは配列です。各要素はspeaker、text、bubbleを持ち、bubbleはnormal、shout、thought、whisper、monologueです。\n"
        "既存作品の作風を模倣せず、独自の線・構図・演出を作ってください。話の流れと右上から左下への読み順を自然にしてください。\n\n"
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


def validate_generated_scenario(data: Dict) -> None:
    pages = data.get("pages")
    if not isinstance(pages, list) or len(pages) != 1:
        raise ScenarioGenerationError("1ページのJSONが必要です")
    panels = pages[0].get("panels") if isinstance(pages[0], dict) else None
    if not isinstance(panels, list) or not 5 <= len(panels) <= 7:
        raise ScenarioGenerationError("コマ数は5〜7で指定してください")

    required_fields = {"size", "effect", "composition"}
    for index, panel in enumerate(panels):
        if not isinstance(panel, dict) or not required_fields.issubset(panel):
            raise ScenarioGenerationError(
                "コマ{}にsize、effect、compositionが必要です".format(index + 1)
            )
        if not isinstance(panel["size"], str) or panel["size"] not in {"normal", "large"}:
            raise ScenarioGenerationError(
                "コマ{}のsizeはnormalまたはlargeにしてください".format(index + 1)
            )
        if not isinstance(panel["effect"], str) or panel["effect"] not in {
            "none",
            "breakout",
            "bleed",
        }:
            raise ScenarioGenerationError(
                "コマ{}のeffectが未対応です".format(index + 1)
            )
        if not isinstance(panel["composition"], str) or panel["composition"] not in COMPOSITIONS:
            raise ScenarioGenerationError(
                "コマ{}のcompositionが未対応です".format(index + 1)
            )
        if index and panel["composition"] == panels[index - 1].get("composition"):
            raise ScenarioGenerationError(
                "隣り合うコマでcompositionを変えてください"
            )

    climax_indices = [4] if len(panels) == 5 else [4, 5]
    if not any(
        panels[index]["size"] == "large"
        or panels[index]["effect"] == "breakout"
        for index in climax_indices
    ):
        raise ScenarioGenerationError(
            "山場のコマにsize=largeまたはeffect=breakoutが必要です"
        )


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
                + "1ページ5〜7コマ、必須タグ、連続しない構図、山場コマの指定を満たす有効なJSONのみを返してください。"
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
            validate_generated_scenario(parsed)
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
