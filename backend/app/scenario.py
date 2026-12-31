import json
import re
from typing import Dict, Optional, Tuple

import requests

from .models import Scenario
from .quality import is_valid_sfx, severe_warnings
from .models import CharacterAttributes, CharacterConceptRequest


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
        role = character.get("role_label") or (
            "主人公" if character.get("role") == "protagonist" else "相手役"
        )
        character_lines.append(
            "{}「{}」: 年齢層={}, 髪型={}, 服装={}, 性格={}, 固定外見={}".format(
                role,
                character.get("name", ""),
                character.get("age_group", ""),
                character.get("hairstyle", ""),
                character.get("clothing", ""),
                character.get("personality", ""),
                character.get("visual_design", ""),
            )
        )

    return (
        "ジャンル={genre}\n"
        "雰囲気={mood}\n"
        "形式={format}\n"
        "ページ数={page_count}\n"
        "結末={ending}\n"
        "キャラ属性:\n{characters}\n"
        "あらすじ={synopsis}\n"
    ).format(
        genre=input_data["genre"],
        mood=input_data.get("mood", ""),
        format=input_data.get("format", "1-page"),
        page_count=input_data.get("page_count", 1),
        ending=input_data.get("ending", ""),
        characters="\n".join(character_lines) or "なし",
        synopsis=input_data["synopsis"],
    )


def generate_character_concepts(
    request: CharacterConceptRequest,
    ollama_url: str,
    model: str,
    timeout: int = 120,
) -> Tuple[list, Optional[str]]:
    previous = [
        {
            "name": item.name,
            "role_label": item.role_label,
            "visual_design": item.visual_design,
        }
        for item in request.previous_characters
    ]
    prompt = (
        "あなたは漫画のキャラクターデザイナーです。入力された作品のあらすじに合う"
        "主要人物を2人だけ提案してください。1人目は主人公(role=protagonist)、"
        "2人目は相手役(role=other)です。相手役はジャンルに応じてヒロインまたは相棒とし、"
        "恋愛要素がない作品に恋愛関係を勝手に加えないでください。"
        "2人の名前と外見を明確に区別し、24ページを通じて描き分けやすい具体的な髪型・髪色・"
        "目の色・服装などをvisual_designにまとめます。性格と年齢層も設定します。"
        "以前の案が提示された場合は、名前とデザインを重複させず別案を出してください。"
        "既存作品のキャラクターを模倣せず、独自の人物にしてください。"
        "JSONだけを返し、形式は "
        '{"characters":[{"name":"名前","role":"protagonist","role_label":"主人公",'
        '"age_group":"年齢層","hairstyle":"髪型・髪色","clothing":"服装",'
        '"personality":"性格","visual_design":"画像生成で固定する外見の説明"},'
        '{"name":"名前","role":"other","role_label":"相棒またはヒロイン",'
        '"age_group":"年齢層","hairstyle":"髪型・髪色","clothing":"服装",'
        '"personality":"性格","visual_design":"画像生成で固定する外見の説明"}]}\n'
        "作品情報: "
        + json.dumps(
            {
                "genre": request.genre,
                "mood": request.mood,
                "ending": request.ending,
                "page_count": request.page_count,
                "synopsis": request.synopsis,
                "previous_characters": previous,
            },
            ensure_ascii=False,
        )
    )
    try:
        response = requests.post(
            ollama_url.rstrip("/") + "/api/generate",
            json={
                "model": model,
                "prompt": prompt,
                "stream": False,
                "format": "json",
                "keep_alive": 0,
                "options": {"temperature": 0.7},
            },
            timeout=timeout,
        )
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError("キャラクター案の応答形式が正しくありません")
        parsed = clean_and_parse(body.get("response", ""))
        raw_characters = parsed.get("characters")
        if not isinstance(raw_characters, list) or len(raw_characters) != 2:
            raise ValueError("キャラクター案は主人公と相手役の2人にしてください")
        characters = [
            CharacterAttributes.parse_obj(item)
            for item in raw_characters
        ]
        if (
            [item.role for item in characters] != ["protagonist", "other"]
            or any(
                not getattr(item, field).strip()
                for item in characters
                for field in ("name", "role_label", "age_group", "hairstyle",
                              "clothing", "personality", "visual_design")
            )
            or len({item.name.strip() for item in characters}) != 2
        ):
            raise ValueError("キャラクター案の必須項目または役割が正しくありません")
        return [item.dict() for item in characters], None
    except requests.RequestException as error:
        return [], "キャラクター案の生成でOllamaに接続できません: {}".format(error)
    except (json.JSONDecodeError, ScenarioGenerationError, TypeError, ValueError) as error:
        return [], "キャラクター案が正しくありません: {}".format(error)


def build_generation_prompt(prompt: str, story_text: str = "", page_count: int = 1) -> str:
    few_shot = """
例:
{"title":"落ちてきた手紙","pages":[{"panels":[
{"size":"normal","effect":"none","composition":"wide_shot","scene":"駅前","characters":["主人公"],"action":"風で手紙が飛ぶ","expression":"驚く","draft_dialogue":[{"speaker":"主人公","text":"仮セリフ","bubble":"normal"}],"dialogue":[],"dialogue_manual":false,"sfx":"","transition":"none"},
{"size":"normal","effect":"none","composition":"close_up_eyes","scene":"駅前","characters":["主人公"],"action":"手紙に気づく","expression":"集中","draft_dialogue":[{"speaker":"主人公","text":"あの手紙…！","bubble":"thought"}],"dialogue":[],"dialogue_manual":false,"sfx":"","transition":"none"},
{"size":"normal","effect":"none","composition":"over_shoulder","scene":"横断歩道","characters":["主人公"],"action":"走り出す","expression":"決意","draft_dialogue":[],"dialogue":[],"dialogue_manual":false,"sfx":"タッ","transition":"none"},
{"size":"normal","effect":"none","composition":"low_angle","scene":"横断歩道","characters":["主人公"],"action":"手を伸ばす","expression":"真剣","draft_dialogue":[{"speaker":"主人公","text":"届け！","bubble":"shout"}],"dialogue":[],"dialogue_manual":false,"sfx":"","transition":"none"},
{"size":"large","effect":"breakout","composition":"action_blur","scene":"横断歩道","characters":["主人公"],"action":"風を切って手紙をつかむ","expression":"集中","draft_dialogue":[],"dialogue":[],"dialogue_manual":false,"sfx":"バッ","transition":"none"}
]}]}
"""
    director_context = ""
    if page_count > 1:
        try:
            from .director import plan_pages
            lines = []
            for page in plan_pages(page_count):
                notes = []
                if page["showcase_panel"]:
                    notes.append("見せ場の大ゴマを1つ")
                if page["page_turn_hook"]:
                    notes.append("最後のコマは次ページへの引き")
                if page["climax"]:
                    notes.append("クライマックス")
                if page.get("after_page_turn"):
                    notes.append("めくった直後なので冒頭に見せ場を置ける")
                lines.append("{}ページ目（{}、見開き{}側）: {}".format(
                    page["page"], page["role"],
                    "左" if page["spread_side"] == "left" else "右",
                    "、".join(notes) or "展開を進める"))
            director_context = "\n全体構成（上位計画）:\n" + "\n".join(lines) + "\n"
        except Exception:
            director_context = ""
    story_context = (
        "\n先に作成した短い物語文:\n"
        + story_text
        + "\nこの物語の出来事・動機・感情の変化・結末を保って、"
        "5〜7コマの漫画に分解してください。物語文にない大きな出来事は追加しません。\n"
        if story_text
        else ""
    )
    return (
        "あなたは漫画シナリオライターです。\n"
        "次の入力から{page_count}ページの漫画を作り、JSONだけを返してください。\n"
        "各ページは5〜7コマで、ページ間で物語が自然に続きます。ページをまたぐ起承転結を作り、最後のページで結末をまとめます。\n"
        "説明文、コードフェンス、前置きは禁止です。\n"
        "全panelにsize, effect, composition, scene, characters, action, expression, draft_dialogue, dialogue, dialogue_manual, sfx, transitionを必ず含めます。\n"
        "transitionはnone、scene_change（場所が変わる）、time_skip（時間経過）、flashback（回想）のいずれかです。場面が変わるコマでは必ず明示し、そのコマは引きの構図で場所と時間を見せ直し、セリフを減らします。\n"
        "登場人物の視線と体の向きは、読み順の次のコマ側（左方向）へ向けると視線誘導になります。会話コマでは相手を見る視線をactionに書いてください。\n"
        "draft_dialogueは絵を描くための仮の意図・要旨を示す短いセリフです。確定稿にせず、dialogueは必ず空配列、dialogue_manualはfalseにします。\n"
        "sizeはnormalまたはlarge、effectはnone、breakout、bleedのいずれかです。\n"
        "入力のキャラ属性に名前がある場合は、名前を変更せずcharacters配列で完全一致させ、"
        "性格・年齢層・外見設定を全ページで維持してください。\n"
        "compositionはwide_shot, medium_shot, close_up_eyes, low_angle, high_angle, action_blur, over_shoulder, dutch_angle, detailから選び、隣り合うコマで同じ値を使いません。\n"
        "1〜2コマ目は状況提示、3〜4コマ目は会話や緊張の積み上げ、終盤は動作・感情の山場、最後はオチまたは余韻にします。\n"
        "演出の原則: 1ページ目の1コマ目はwide_shotで場所と状況を見せます。寄り（close_up_eyes, detail）は3コマ以上続けず、引きと交互にして緩急をつけます。\n"
        "各ページに台詞のないコマ（間）を1つまで入れてよく、感情の山場の前後で呼吸を作ります。ただし話が伝わらなくなるほど無言コマを増やしません。\n"
        "複数ページのときは、最終ページ以外の最後のコマを次ページへの引き（疑問・予告・場面転換の入口）にし、見せ場はめくった先のページ冒頭に置きます。\n"
        "1コマの仮セリフは原則2つまでとし、読む順に並べます。吹き出しは右上から左下へ配置される前提で、話者の順番を決めてください。\n"
        "5コマ構成は5コマ目に山場と結末をまとめ、6コマ構成は5コマ目を山場・6コマ目を結末、7コマ構成は5〜6コマ目を山場・7コマ目を結末にします。\n"
        "山場に当たるコマの少なくとも1つはsize=largeまたはeffect=breakoutにします。\n"
        "コマサイズは通常はnormalを使い、構図を意図的に強調するときだけlargeにします。\n"
        "expressionは必ず文字列にしてください。複数キャラ分の表情は「飼い主:困った顔、猫:無邪気な目」のように1つの文字列にまとめ、配列にはしないでください。\n"
        "dialogueは配列です。各要素はspeaker、text、bubbleを持ち、bubbleはnormal、shout、thought、whisper、monologueです。\n"
        "draft_dialogueとdialogueのtextは声に出す言葉のみです。「戸惑い」「驚く」のような感情・動作の説明（ト書き）をtextに入れるのは禁止です。感情はexpression、動作はactionへ書いてください。無言のコマは空配列にします。\n"
        "sfxは「ドン」「タッ」のような短い擬音・擬態語だけにし、「紙の舞い散る音」のような説明文は禁止です。場面に合わないオノマトペは空文字にします。"
        "各ページに、出来事や感情が伝わる仮セリフを最低1つは入れてください。セリフなしで話が伝わらない構成は禁止です。"
        "同じセリフを繰り返さず、場所の名前はページ内で矛盾させないでください。"
        "既存作品の作風を模倣せず、独自の線・構図・演出を作ってください。話の流れと右上から左下への読み順を自然にしてください。\n\n"
        .format(page_count=page_count)
        + few_shot
        + "\n入力:\n"
        + prompt
        + director_context
        + story_context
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
    # 途中で切れたJSONの復旧: 開いたままの括弧を閉じる
    start = text.find("{")
    if start >= 0:
        fragment = text[start:]
        stack = []
        in_string = False
        escaped = False
        for char in fragment:
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char in "{[":
                stack.append(char)
            elif char in "}]" and stack:
                stack.pop()
        if stack or in_string:
            repaired = fragment.rstrip().rstrip(",")
            if in_string:
                repaired += '"'
            repaired = repaired.rstrip().rstrip(",")
            repaired += "".join("}" if c == "{" else "]" for c in reversed(stack))
            candidates.append(repaired)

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


def validate_generated_scenario(data: Dict, page_count: int = None) -> None:
    pages = data.get("pages")
    if not isinstance(pages, list) or not 1 <= len(pages) <= 24:
        raise ScenarioGenerationError("ページ数は1〜24で指定してください")
    if page_count is not None and len(pages) != page_count:
        raise ScenarioGenerationError(
            "ページ数が要求（{}）と一致しません（{}）".format(page_count, len(pages)))

    required_fields = {
        "size",
        "effect",
        "composition",
        "draft_dialogue",
        "dialogue",
        "dialogue_manual",
    }
    for page_no, page in enumerate(pages, start=1):
        panels = page.get("panels") if isinstance(page, dict) else None
        if not isinstance(panels, list) or not 5 <= len(panels) <= 7:
            raise ScenarioGenerationError(
                "{}ページ目のコマ数は5〜7で指定してください".format(page_no)
            )
        for index, panel in enumerate(panels):
            if not isinstance(panel, dict) or not required_fields.issubset(panel):
                missing = sorted(required_fields - set(panel if isinstance(panel, dict) else {}))
                if {"size", "effect", "composition"} & set(missing):
                    raise ScenarioGenerationError(
                        "{}ページ目のコマ{}にsize、effect、compositionが必要です".format(page_no, index + 1)
                    )
                if "draft_dialogue" in missing:
                    raise ScenarioGenerationError(
                        "{}ページ目のコマ{}にdraft_dialogueが必要です".format(page_no, index + 1)
                    )
                raise ScenarioGenerationError(
                    "{}ページ目のコマ{}に必須項目が不足しています".format(page_no, index + 1)
                )
            if not isinstance(panel["draft_dialogue"], list):
                raise ScenarioGenerationError(
                    "{}ページ目のコマ{}のdraft_dialogueは配列にしてください".format(page_no, index + 1)
                )
            if len(panel["draft_dialogue"]) > 3:
                raise ScenarioGenerationError(
                    "{}ページ目のコマ{}の仮セリフは3つまでにしてください".format(page_no, index + 1))
            for item in panel["draft_dialogue"]:
                if (not isinstance(item, dict)
                        or not str(item.get("text", "")).strip()
                        or item.get("bubble", "normal") not in
                        {"normal", "shout", "thought", "whisper", "monologue"}):
                    raise ScenarioGenerationError(
                        "{}ページ目のコマ{}の仮セリフ形式が正しくありません".format(page_no, index + 1))
            if panel["dialogue"] != [] or panel["dialogue_manual"] is not False:
                raise ScenarioGenerationError(
                    "{}ページ目のコマ{}のdialogueは空配列、dialogue_manualはfalseにしてください".format(
                        page_no, index + 1
                    )
                )
            if not isinstance(panel["size"], str) or panel["size"] not in {"normal", "large"}:
                raise ScenarioGenerationError(
                    "{}ページ目のコマ{}のsizeはnormalまたはlargeにしてください".format(page_no, index + 1)
                )
            if not isinstance(panel["effect"], str) or panel["effect"] not in {"none", "breakout", "bleed"}:
                raise ScenarioGenerationError(
                    "{}ページ目のコマ{}のeffectが未対応です".format(page_no, index + 1)
                )
            if not isinstance(panel["composition"], str) or panel["composition"] not in COMPOSITIONS:
                raise ScenarioGenerationError(
                    "{}ページ目のコマ{}のcompositionが未対応です".format(page_no, index + 1)
                )
            transition = panel.get("transition", "none")
            if transition not in {"none", "scene_change", "time_skip", "flashback"}:
                raise ScenarioGenerationError(
                    "{}ページ目のコマ{}のtransitionが未対応です".format(page_no, index + 1)
                )
            sfx = panel.get("sfx", "")
            if not isinstance(sfx, str) or not is_valid_sfx(sfx):
                raise ScenarioGenerationError(
                    "{}ページ目のコマ{}のsfxは短い擬音・擬態語にしてください（説明文は禁止）".format(
                        page_no, index + 1
                    )
                )
            if index and panel["composition"] == panels[index - 1].get("composition"):
                raise ScenarioGenerationError(
                    "{}ページ目で隣り合うコマのcompositionを変えてください".format(page_no)
                )
        climax_indices = [4] if len(panels) == 5 else [4, 5]
        if not any(
            panels[index]["size"] == "large"
            or panels[index]["effect"] == "breakout"
            for index in climax_indices
        ):
            raise ScenarioGenerationError(
                "{}ページ目の山場のコマにsize=largeまたはeffect=breakoutが必要です".format(page_no)
            )


def generate_story_text(
    prompt: str,
    ollama_url: str,
    model: str,
    timeout: int = 120,
    page_count: int = 1,
) -> Tuple[str, Optional[str]]:
    story_prompt = (
        "あなたは読みやすい短編を書く物語作家です。次の入力から、"
        "{}ページ漫画の元になる短い物語文を日本語で作ってください。\n"
        "{}字程度、{}〜{}段落を目安にし、起承転結、登場人物の動機、"
        "感情の変化、最後のオチまたは余韻が自然につながる文章にします。\n"
        "コマ番号、カメラ指示、JSON、箇条書きは使わず、人がそのまま読める物語文だけを返してください。"
        "1ページの場合は、導入で場所と人物を示し、中盤で小さな事件や感情の変化を起こし、"
        "終盤に山場、最後に余韻のある一文で締める構成にしてください。"
        "登場人物は入力の年齢層・外見・性格を維持し、成人と指定された人物は成人として描いてください。"
        "セリフは仮の表現にとどめ、絵を見た後で調整できるようにします。\n\n"
        "入力:\n"
        + prompt
        + "\n物語文:"
    ).format(
        page_count,
        300 if page_count == 1 else min(300 * page_count, 1800),
        3,
        5,
    )
    try:
        response = requests.post(
            ollama_url.rstrip("/") + "/api/generate",
            json={
                "model": model,
                "prompt": story_prompt,
                "stream": False,
                "keep_alive": 0,
                "options": {"temperature": 0.7},
            },
            timeout=max(timeout, min(1800, timeout * page_count)),
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Ollamaの応答形式が正しくありません")
        story_text = data.get("response")
        if not isinstance(story_text, str) or not story_text.strip():
            raise ValueError("物語文が空でした")
        return story_text.strip(), None
    except requests.RequestException as error:
        return "", "物語文生成でOllamaに接続できません: {}".format(error)
    except (TypeError, ValueError) as error:
        return "", "物語文生成結果が正しくありません: {}".format(error)


def generate_scenario(
    prompt: str,
    ollama_url: str,
    model: str,
    timeout: int = 120,
    story_text: str = "",
    page_count: int = 1,
) -> Tuple[Dict, Optional[str]]:
    system_prompt = build_generation_prompt(prompt, story_text, page_count)
    payload = {
        "model": model,
        "prompt": system_prompt,
        "stream": False,
        "format": "json",
        "keep_alive": 0,
        "options": {
            "temperature": 0.7,
            "num_predict": min(16384, max(4096, page_count * 512)),
        },
    }

    last_error = None
    last_raw = None
    for attempt in range(2):
        if attempt == 1:
            payload["options"]["temperature"] = 0.4
            payload["prompt"] = (
                system_prompt
                + "\n前回の出力を検証したところ、次の問題がありました: {}。"
                "この問題を修正し、{}ページ・各ページ5〜7コマ、必須タグ、"
                "連続しない構図を満たす有効なJSONのみを返してください。".format(
                    last_error or "JSONまたはスキーマの形式が無効でした",
                    page_count,
                )
            )

        try:
            response = requests.post(
                ollama_url.rstrip("/") + "/api/generate",
                json=payload,
                timeout=max(timeout, min(1800, timeout * page_count)),
            )
            response.raise_for_status()
            data = response.json()
            last_raw = data.get("response", "")
            parsed = clean_and_parse(last_raw)
            validate_generated_scenario(parsed, page_count=page_count)
            severe = severe_warnings(parsed)
            if severe and attempt == 0:
                # セリフなし・重複など重い崩れは、指摘付きで1回だけ再生成
                payload["prompt"] = (
                    system_prompt
                    + "\n前回の出力には次の問題がありました。直して再出力してください:\n"
                    + "\n".join("- " + w["message"] for w in severe)
                )
                last_error = "品質チェックで再試行: " + severe[0]["message"]
                continue
            parsed["story_text"] = story_text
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
