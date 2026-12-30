import base64
import json
import re
from pathlib import Path
from typing import Dict, Optional, Tuple

import requests


SCORE_KEYS = [
    "顔の一貫性",
    "手・体の崩れ",
    "吹き出しの被り",
    "読み順",
    "話のつながり",
]

READING_ORDER_HINTS = {
    "4-grid": "右上、左上、右下、左下",
    "featured": "上段の大コマの後、下段を右から左",
    "story-vertical": "上から下",
    "dynamic-5": "右上、左上、中段右、中段左、下段の大コマ",
    "dynamic-6": "上段から下段まで各段を右から左",
    "dynamic-7": "上段から下段まで各段を右から左、最後は下段の大コマ",
}

# 採点の目安（VLMの採点ブレを減らすため、点数帯の意味を固定する）
SCORE_RUBRIC = (
    "採点の目安: 90〜100=そのまま掲載できる水準、70〜89=軽微な崩れはあるが読める、"
    "50〜69=崩れが目立ち直しが必要、0〜49=読めない・成立していない。"
    "顔の一貫性は、髪型・髪色・目の色・服装がコマ間で同一人物と分かるかで判断する。"
    "吹き出しが顔に重なっている場合は、吹き出しの被りを49以下にする。"
    "話のつながりは、セリフと絵だけであらすじの出来事・動機・結末が伝わるかで判断し、"
    "セリフが全くないページは話のつながりを69以下にする。"
    "手の指が6本以上・融合・関節の向きが逆の場合は、手・体の崩れを49以下にする。"
    "読み順は、吹き出しの並びと人物の視線が右上から左下へ自然に流れるかで判断し、"
    "しっぽが別の人物を指している場合は読み順を69以下にする。"
)
DEFAULT_THRESHOLDS = {
    "顔の一貫性": 70,
    "手・体の崩れ": 70,
    "吹き出しの被り": 80,
    "読み順": 90,
    "話のつながり": 60,
}


def failed_keys(scores: dict, thresholds: dict = None) -> list:
    """しきい値未満の項目名を返す。修正ループの振り分けに使う。"""
    limits = thresholds or DEFAULT_THRESHOLDS
    return [key for key in SCORE_KEYS if scores.get(key, 0) < limits.get(key, 0)]


# 不合格項目ごとの修正方法。全部作り直さず、悪い部分だけ直す
REPAIR_ACTIONS = {
    "顔の一貫性": "regenerate_panels",   # 該当コマの画像再生成
    "手・体の崩れ": "inpaint_hands",   # 手だけ部分修正（未対応環境では再生成に落とす）
    "吹き出しの被り": "reletter",        # 吹き出し配置だけ直す
    "読み順": "relayout",                # コマ割りだけ直す
    "話のつながり": "propose_only",      # 自動で書き換えず提案ログのみ
}


def repair_actions(scores: dict, thresholds: dict = None) -> list:
    """不合格項目を修正方法に振り分ける。優先順位順に返す。"""
    failed = failed_keys(scores, thresholds)
    order = ["inpaint_hands", "regenerate_panels", "reletter", "relayout", "propose_only"]
    actions = []
    for action in order:
        keys = [key for key in failed if REPAIR_ACTIONS.get(key) == action]
        if keys:
            actions.append({"action": action, "keys": keys})
    return actions


def clean_json(raw: str) -> Dict:
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match:
        text = match.group(0)
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    return json.loads(text)


def panels_to_regenerate(failed_panels: list, panel_count: int) -> list:
    failed = sorted(
        {
            panel_no
            for panel_no in failed_panels
            if isinstance(panel_no, int)
            and not isinstance(panel_no, bool)
            and 1 <= panel_no <= panel_count
        }
    )
    return failed or list(range(1, panel_count + 1))


def evaluate_page(
    image_path: Path,
    ollama_url: str,
    model: str,
    scenario: Optional[Dict] = None,
    template_id: str = "",
    timeout: int = 180,
) -> Tuple[Optional[Dict], Optional[str]]:
    if not image_path.exists():
        return None, "完成ページ画像が見つかりません"

    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    prompt = (
        "この漫画ページを厳密に採点してください。\n"
        "次の5項目をそれぞれ0〜100の整数で採点し、JSONだけを返してください。\n"
        + SCORE_RUBRIC + "\n"
        "顔の一貫性、手・体の崩れ、吹き出しの被り、読み順、話のつながり。\n"
        "各コマは一つの場面を描いた単独イラストでなければなりません。\n"
        "一つのコマ内に複数の場面・分割画面・コマ枠がある場合、または絵に文字や吹き出しが描き込まれている場合は不合格です。\n"
        "吹き出しとセリフはアプリが後から合成するため、絵に描き込まれた文字・吹き出しだけを不合格にしてください。\n"
        "さらにdetailに日本語で短く理由を書き、failed_panelsに品質基準未満または上記条件に違反したコマ番号をすべて書いてください。\n"
        "failed_panelsの番号はシナリオのpanels配列順で、1から始まります。不合格がなければ空配列にしてください。\n"
        "形式例: "
        '{"顔の一貫性":75,"手・体の崩れ":80,"吹き出しの被り":90,"読み順":95,"話のつながり":70,'
        '"detail":"日本語の理由","failed_panels":[1]}'
    )
    if scenario:
        prompt += "\n制作シナリオ: " + json.dumps(scenario, ensure_ascii=False)
    if template_id in READING_ORDER_HINTS:
        prompt += (
            "\nこのページの読み順は"
            + READING_ORDER_HINTS[template_id]
            + "です。シナリオ配列の順番に対応させてください。"
        )
    try:
        response = requests.post(
            ollama_url.rstrip("/") + "/api/generate",
            json={
                "model": model,
                "prompt": prompt,
                "images": [encoded],
                "stream": False,
                "format": "json",
                "keep_alive": 0,
                "options": {"temperature": 0.1},
            },
            timeout=timeout,
        )
        response.raise_for_status()
        parsed = clean_json(response.json().get("response", ""))
        scores = {}
        for key in SCORE_KEYS:
            value = parsed.get(key)
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError("{}の採点値が整数ではありません".format(key))
            scores[key] = max(0, min(100, value))
        failed_panels = parsed.get("failed_panels")
        if not isinstance(failed_panels, list):
            raise ValueError("failed_panelsが配列ではありません")
        normalized_failures = []
        for panel in failed_panels:
            if isinstance(panel, int) and not isinstance(panel, bool):
                normalized_failures.append(panel)
            elif isinstance(panel, str) and panel.isdigit():
                normalized_failures.append(int(panel))
            else:
                raise ValueError("failed_panelsに整数以外が含まれています")
        parsed["failed_panels"] = normalized_failures
        return {
            "scores": scores,
            "detail": str(parsed.get("detail", "")),
            "failed_panels": parsed["failed_panels"],
            "failed_keys": failed_keys(scores),
            "repair_actions": repair_actions(scores),
        }, None
    except requests.RequestException as error:
        return None, "Qwen2.5-VL接続エラー: {}".format(error)
    except (json.JSONDecodeError, ValueError) as error:
        return None, "Qwen2.5-VL採点JSONエラー: {}".format(error)
