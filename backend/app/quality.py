"""編集AI的な品質チェック（モデル不要のルールベース検証）。

報告書で挙がった崩れ（セリフなしで話が伝わらない、説明文のような
オノマトペ、セリフの重複、場面の矛盾）を、生成直後に検出するための
純粋関数群。シナリオ生成の再試行判定や、画面への警告表示に使う。
"""
import re
from typing import Dict, List

# オノマトペとして妥当な形: カタカナ・ひらがな主体で短い。
# 「紙の舞い散る音」のような説明文（漢字混じりの長い文）を弾く。
_SFX_PATTERN = re.compile(r"^[ぁ-んァ-ヶーっッ・…!！?？]+$")
MAX_SFX_LENGTH = 8
MAX_DIALOGUE_LENGTH = 40   # 吹き出しに収まる目安。これ以上は分割推奨
MAX_DIALOGUES_PER_PANEL = 3
MIN_PANELS_PER_PAGE = 3
MAX_PANELS_PER_PAGE = 8

# 説明文オノマトペに現れやすい語尾・助詞
_EXPLANATORY_MARKERS = ("の音", "の声", "する音", "している", "のように")

# 演出チェック用: 寄り（アップ）の構図。続くと場所と緩急が分からなくなる
_CLOSE_COMPOSITIONS = {"close_up_eyes", "detail"}
_SHOWCASE_EFFECTS = {"breakout", "bleed"}


def is_valid_sfx(sfx: str) -> bool:
    """オノマトペが短い擬音・擬態語の形をしているか。空文字は妥当。"""
    text = (sfx or "").strip()
    if not text:
        return True
    if len(text) > MAX_SFX_LENGTH:
        return False
    if any(marker in text for marker in _EXPLANATORY_MARKERS):
        return False
    return bool(_SFX_PATTERN.match(text))


# セリフに混入しやすいト書き（感情・動作の説明ラベル）。
# dialogue.textは声に出す言葉のみで、感情はexpression、動作はactionへ。
_STAGE_DIRECTION_LABELS = {
    "戸惑い", "戸惑う", "驚き", "驚く", "喜び", "喜ぶ", "悲しみ", "悲しい",
    "怒り", "怒る", "不安", "緊張", "照れ", "照れる", "笑顔", "微笑む",
    "泣く", "涙", "ため息", "沈黙", "無言", "考え込む", "見つめる",
    "振り向く", "歩く", "走る", "立ち止まる", "頷く", "首を振る",
    "決意", "真剣", "集中", "困った顔", "無邪気な目", "温和", "明るい表情",
}


def is_stage_direction_dialogue(text: str, panel: Dict = None) -> bool:
    """セリフ文がト書き（感情・動作ラベル単独）かどうか。

    例: 「戸惑い」「（驚く）」「*ため息*」は声に出す言葉ではない。
    panelのexpression/actionと完全一致する場合もト書き混入とみなす。
    「戸惑ってる…」のような発話は対象外。
    """
    cleaned = str(text or "").strip().strip("「」『』()（）[]【】*＊ 　")
    cleaned = cleaned.rstrip("。．.！!？?…")
    if not cleaned:
        return False
    if cleaned in _STAGE_DIRECTION_LABELS:
        return True
    if panel:
        for field in ("expression", "action"):
            value = str(panel.get(field, "") or "").strip()
            if value and cleaned == value:
                return True
    return False


def _panel_dialogues(panel: Dict) -> List[Dict]:
    for key in ("dialogue", "draft_dialogue"):
        value = panel.get(key)
        if isinstance(value, list) and value:
            return [item for item in value if isinstance(item, dict)]
    return []


def check_scenario_quality(scenario: Dict) -> List[Dict]:
    """シナリオ全体を点検し、警告のリストを返す。

    各警告は {"page": int, "panel": int|None, "code": str, "message": str}。
    panel が None の警告はページ単位の問題。
    """
    warnings: List[Dict] = []
    pages = scenario.get("pages") if isinstance(scenario, dict) else None
    if not isinstance(pages, list):
        return warnings

    if not str(scenario.get("title", "") or "").strip():
        warnings.append({
            "page": 1, "panel": None, "code": "no_title",
            "message": "タイトルが空欄です",
        })

    known_characters = set()
    for design in scenario.get("character_designs") or []:
        if isinstance(design, dict) and design.get("name"):
            known_characters.add(str(design["name"]).strip())

    seen_dialogue: Dict[str, int] = {}
    for page_no, page in enumerate(pages, start=1):
        panels = page.get("panels") if isinstance(page, dict) else None
        if not isinstance(panels, list) or not panels:
            continue

        if not (MIN_PANELS_PER_PAGE <= len(panels) <= MAX_PANELS_PER_PAGE):
            warnings.append({
                "page": page_no, "panel": None, "code": "panel_count",
                "message": "{}ページ目のコマ数が{}です。読みやすさの目安は{}〜{}コマです".format(
                    page_no, len(panels), MIN_PANELS_PER_PAGE, MAX_PANELS_PER_PAGE),
            })

        # 場面タグ（導入/山場/間など）と設定の不整合
        from .scene_tags import check_scene_tags
        for warning in check_scene_tags([p for p in panels if isinstance(p, dict)]):
            warnings.append({"page": page_no, **warning})

        page_dialogue_count = sum(len(_panel_dialogues(p)) for p in panels if isinstance(p, dict))
        if page_dialogue_count == 0:
            warnings.append({
                "page": page_no, "panel": None, "code": "no_dialogue",
                "message": "{}ページ目にセリフが1つもありません。話が伝わらない可能性があります".format(page_no),
            })

        scenes = []
        for panel_no, panel in enumerate(panels, start=1):
            if not isinstance(panel, dict):
                continue
            scene = str(panel.get("scene", "")).strip()
            if scene:
                scenes.append(scene)

            for field, label in (("scene", "場面"), ("action", "動作"), ("expression", "表情")):
                if not str(panel.get(field, "") or "").strip():
                    warnings.append({
                        "page": page_no, "panel": panel_no, "code": "empty_field",
                        "message": "{}ページ目コマ{}の{}が空欄です。画像生成の指示が弱くなります".format(
                            page_no, panel_no, label),
                    })

            dialogues = _panel_dialogues(panel)
            if len(dialogues) > MAX_DIALOGUES_PER_PANEL:
                warnings.append({
                    "page": page_no, "panel": panel_no, "code": "too_many_dialogues",
                    "message": "{}ページ目コマ{}にセリフが{}個あります。吹き出しが混み合います".format(
                        page_no, panel_no, len(dialogues)),
                })

            sfx = str(panel.get("sfx", "") or "")
            if sfx and not is_valid_sfx(sfx):
                warnings.append({
                    "page": page_no, "panel": panel_no, "code": "explanatory_sfx",
                    "message": "{}ページ目コマ{}のオノマトペ「{}」は説明文の形です。短い擬音にしてください".format(
                        page_no, panel_no, sfx),
                })

            for item in _panel_dialogues(panel):
                text = str(item.get("text", "")).strip()
                if not text:
                    continue
                if is_stage_direction_dialogue(text, panel):
                    warnings.append({
                        "page": page_no, "panel": panel_no,
                        "code": "stage_direction_dialogue",
                        "message": "セリフ「{}」はト書き（感情・動作の説明）です。dialogue.textは声に出す言葉のみにし、感情はexpression、動作はactionへ入れてください".format(text),
                    })
                if len(text) > MAX_DIALOGUE_LENGTH:
                    warnings.append({
                        "page": page_no, "panel": panel_no, "code": "long_dialogue",
                        "message": "セリフ「{}…」が{}文字あります。吹き出しに収めるため分割を検討してください".format(
                            text[:12], len(text)),
                    })
                # 同じセリフの繰り返し（生成のループ崩れ）
                if text in seen_dialogue:
                    warnings.append({
                        "page": page_no, "panel": panel_no, "code": "duplicate_dialogue",
                        "message": "セリフ「{}」が繰り返されています".format(text),
                    })
                seen_dialogue[text] = seen_dialogue.get(text, 0) + 1
                # 語の二重重ね（例:「投げて投げた」）
                if re.search(r"(.{2,4})て\1", text):
                    warnings.append({
                        "page": page_no, "panel": panel_no, "code": "repeated_word",
                        "message": "セリフ「{}」に語の重複があります".format(text),
                    })
                speaker = str(item.get("speaker", "")).strip()
                if known_characters and speaker and speaker not in known_characters:
                    warnings.append({
                        "page": page_no, "panel": panel_no, "code": "unknown_speaker",
                        "message": "話者「{}」が登場人物一覧にいません".format(speaker),
                    })

            for name in panel.get("characters") or []:
                name = str(name).strip()
                if known_characters and name and name not in known_characters:
                    warnings.append({
                        "page": page_no, "panel": panel_no, "code": "unknown_character",
                        "message": "登場人物「{}」が人物一覧にいません。表記ゆれの可能性があります".format(name),
                    })

        # 話者がそのコマの登場人物にいない（絵にいないのに喋る）
        for panel_no, panel in enumerate(panels, start=1):
            if not isinstance(panel, dict):
                continue
            cast = {str(c).strip() for c in (panel.get("characters") or [])}
            for item in _panel_dialogues(panel):
                speaker = str(item.get("speaker", "")).strip()
                if cast and speaker and speaker not in cast:
                    warnings.append({
                        "page": page_no, "panel": panel_no,
                        "code": "speaker_not_in_panel",
                        "message": "{}ページ目コマ{}の話者「{}」が登場人物にいません".format(
                            page_no, panel_no, speaker),
                    })
        # オノマトペが全コマにあると騒がしい
        dict_panels_all = [p for p in panels if isinstance(p, dict)]
        if len(dict_panels_all) >= 5 and all(
            str(p.get("sfx", "") or "").strip() for p in dict_panels_all
        ):
            warnings.append({
                "page": page_no, "panel": None, "code": "sfx_density",
                "message": "{}ページ目は全コマにオノマトペがあります。音のないコマも混ぜてください".format(page_no),
            })

        # 同一ページ内で場面が頻繁に切り替わる（公園と庭の混在など）
        if len(set(scenes)) >= 4 and len(scenes) >= 5:
            warnings.append({
                "page": page_no, "panel": None, "code": "scene_jumps",
                "message": "{}ページ目の場面が{}種類に切り替わっています。場所の矛盾がないか確認してください".format(
                    page_no, len(set(scenes))),
            })

        # --- 演出チェック（漫画技法の一般論をルール化したもの） ---
        dict_panels = [p for p in panels if isinstance(p, dict)]
        compositions = [str(p.get("composition", "") or "") for p in dict_panels]

        # 隣り合うコマで同じ構図が続くと単調になる（寄りと引きの緩急）
        for index in range(1, len(compositions)):
            if compositions[index] and compositions[index] == compositions[index - 1]:
                warnings.append({
                    "page": page_no, "panel": index + 1,
                    "code": "same_composition_adjacent",
                    "message": "{}ページ目コマ{}と{}の構図が同じ（{}）です。寄りと引きを交互にして緩急をつけてください".format(
                        page_no, index, index + 1, compositions[index]),
                })

        # 寄りが3コマ以上続くと場所が分からなくなる
        close_streak = 0
        for index, composition in enumerate(compositions, start=1):
            close_streak = close_streak + 1 if composition in _CLOSE_COMPOSITIONS else 0
            if close_streak == 3:
                warnings.append({
                    "page": page_no, "panel": index, "code": "close_up_streak",
                    "message": "{}ページ目で寄りの構図が3コマ続いています。引きのコマで場所と状況を見せ直してください".format(
                        page_no),
                })

        # 1ページ目の最初は状況提示（引き）が基本。いきなり寄りだと場所が伝わらない
        if page_no == 1 and compositions and compositions[0] in _CLOSE_COMPOSITIONS:
            warnings.append({
                "page": page_no, "panel": 1, "code": "weak_establishing",
                "message": "1コマ目が寄りの構図です。最初は引きで場所と状況を見せると読みやすくなります",
            })

        # 見せ場の大ゴマがないページは山場が伝わらない
        if len(dict_panels) >= 5 and any(
            "size" in p or "effect" in p for p in dict_panels
        ):
            has_showcase = any(
                p.get("size") == "large" or p.get("effect") in _SHOWCASE_EFFECTS
                for p in dict_panels
            )
            if not has_showcase:
                warnings.append({
                    "page": page_no, "panel": None, "code": "no_showcase_panel",
                    "message": "{}ページ目に見せ場の大ゴマ（size=large等）がありません。1ページに1つ主役のコマを作ってください".format(
                        page_no),
                })

        # ぶち抜き・裁ち切りは1ページ1回までの限定演出。多用すると効かなくなる
        showcase_effects = [
            p for p in dict_panels if p.get("effect") in _SHOWCASE_EFFECTS
        ]
        if len(showcase_effects) >= 2:
            warnings.append({
                "page": page_no, "panel": None, "code": "showcase_overuse",
                "message": "{}ページ目でぶち抜き・裁ち切りが{}回使われています。見せ場は1ページ1回に絞ると効きます".format(
                    page_no, len(showcase_effects)),
            })

        # 場面転換コマは引きで場所を見せ直す。寄りのままだと切り替わりが伝わらない
        for index, panel in enumerate(dict_panels, start=1):
            if panel.get("transition") in {"scene_change", "time_skip", "flashback"}:
                if panel.get("composition") in _CLOSE_COMPOSITIONS:
                    warnings.append({
                        "page": page_no, "panel": index,
                        "code": "transition_close_up",
                        "message": "{}ページ目コマ{}は場面転換なのに寄りの構図です。引き・風景コマで場所と時間を見せ直してください".format(
                            page_no, index),
                    })
                if len(_panel_dialogues(panel)) >= 3:
                    warnings.append({
                        "page": page_no, "panel": index,
                        "code": "transition_dialogue_heavy",
                        "message": "{}ページ目コマ{}は場面転換なのにセリフが多いです。転換コマは絵で見せてセリフを減らしてください".format(
                            page_no, index),
                    })

        # 場面が変わっているのに転換フラグがない（読者が置いていかれる）
        page_scenes = [str(p.get("scene", "")).strip() for p in dict_panels]
        for index in range(1, len(page_scenes)):
            if (page_scenes[index] and page_scenes[index - 1]
                    and page_scenes[index] != page_scenes[index - 1]
                    and dict_panels[index].get("transition", "none") == "none"
                    and len(set(page_scenes)) >= 3):
                warnings.append({
                    "page": page_no, "panel": index + 1,
                    "code": "unmarked_scene_change",
                    "message": "{}ページ目コマ{}で場面が「{}」に変わっています。transitionで転換を明示してください".format(
                        page_no, index + 1, page_scenes[index]),
                })
                break

        # 全コマにセリフが詰まっていると「間」がなく読み疲れる
        if len(dict_panels) >= 5 and all(
            len(_panel_dialogues(p)) >= 2 for p in dict_panels
        ):
            warnings.append({
                "page": page_no, "panel": None, "code": "no_silent_beat",
                "message": "{}ページ目は全コマにセリフが詰まっています。台詞のないコマ（間）を1つ入れると緩急がつきます".format(
                    page_no),
            })

    return warnings


def quality_score(scenario: Dict) -> int:
    """警告から0〜100の簡易スコア。重い崩れは-25点、通常警告は-5点。"""
    score = 100
    for warning in check_scenario_quality(scenario):
        score -= 25 if warning["code"] in SEVERE_CODES else 5
    return max(0, score)


# 生成直後に再試行させるほど重い崩れ
SEVERE_CODES = {"no_dialogue", "duplicate_dialogue", "explanatory_sfx", "empty_field", "unknown_speaker", "stage_direction_dialogue"}


def severe_warnings(scenario: Dict) -> List[Dict]:
    """再試行対象の重い警告だけを返す。"""
    return [w for w in check_scenario_quality(scenario) if w["code"] in SEVERE_CODES]
