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


# 理由文に現れたら、その項目の上限を強制するキーワード。
# VLMが「髪型が変わっている」と書きながら顔の一貫性90点を付けるような
# 理由と点数の矛盾を、コード側で止めるための仕組み。
REASON_CAPS = {
    "顔の一貫性": [
        (("髪型が変わ", "髪色が変わ", "服装が変わ", "別人に見える", "同一人物に見えない"), 59),
        (("髪型にばらつき", "服装にばらつき", "顔立ちが少し違う"), 69),
    ],
    "手・体の崩れ": [
        (("指が6本", "指が融合", "関節が逆", "手が崩れ", "腕が3本"), 49),
        (("手が不自然", "指の形が曖昧"), 69),
    ],
    "吹き出しの被り": [
        (("顔に重な", "顔を隠", "目を隠"), 49),
        (("吹き出しが被", "文字が読みにくい"), 69),
    ],
    "読み順": [
        (("別の人物を指", "しっぽが交差", "順序が分からない"), 69),
        (("視線が逆", "流れが悪い"), 79),
    ],
    "話のつながり": [
        (("セリフがない", "結末が分からない", "動機が分からない"), 59),
        (("つながりが弱い", "説明不足"), 69),
    ],
}

# 全項目が同点で高得点のときは、VLMが個別に見ていない疑いが強い。
# 実機で全項目90点でも目視ではキャラが変わっていたため、減点して信頼度を下げる。
UNIFORM_HIGH_MIN = 80
UNIFORM_PENALTY = 15


def apply_score_caps(scores: dict, reasons: dict = None, detail: str = "") -> Tuple[Dict, list]:
    """理由文と矛盾する高得点に上限をかけ、(調整後スコア, 適用した上限の一覧)を返す。"""
    adjusted = dict(scores)
    caps = []
    reasons = reasons or {}
    for key in SCORE_KEYS:
        text = "{} {}".format(reasons.get(key, ""), detail)
        for keywords, cap in REASON_CAPS.get(key, []):
            hit = next((word for word in keywords if word in text), None)
            if hit and adjusted.get(key, 0) > cap:
                caps.append({"key": key, "cap": cap, "reason": hit,
                             "before": adjusted[key]})
                adjusted[key] = cap
                break
    values = [adjusted.get(key) for key in SCORE_KEYS]
    if len(set(values)) == 1 and values[0] is not None and values[0] >= UNIFORM_HIGH_MIN:
        for key in SCORE_KEYS:
            adjusted[key] = max(0, adjusted[key] - UNIFORM_PENALTY)
        caps.append({"key": "全項目", "cap": values[0] - UNIFORM_PENALTY,
                     "reason": "全項目同点の高得点は個別評価の疑い", "before": values[0]})
    return adjusted, caps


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


def geometry_audits_for_panels(panel_entries: list) -> list:
    """コマ画像ごとに顔検出＋分割顔監査を行い、警告一覧を返す。

    panel_entries: [(ページ内コマ番号, 画像パス, 登場人物数[, 構図]), ...]
    顔検出が使えない環境では空を返す（評価全体は止めない）。
    """
    from PIL import Image

    from .lettering import (
        audit_extreme_closeup,
        audit_face_cropped,
        audit_ghost_double,
        audit_hair_mass,
        audit_no_face,
        audit_oversized_face,
        audit_tiny_face,
        audit_split_faces,
        audit_split_screen,
        audit_stripe_collapse,
        audit_wavy_collapse,
        detect_face_boxes,
        face_detection_available,
    )

    face_available = face_detection_available()
    audits = []
    for entry in panel_entries:
        panel_no, image_path, expected_count = entry[:3]
        composition = entry[3] if len(entry) > 3 else ""
        path = Path(image_path)
        if not path.is_file():
            continue
        try:
            with Image.open(path) as image:
                width, height = image.size
                rgb = image.convert("RGB")
                normalized = detect_face_boxes(rgb)
                for warning in audit_split_screen(rgb):
                    audits.append({"panel_no": panel_no, **warning})
                for warning in audit_wavy_collapse(rgb):
                    audits.append({"panel_no": panel_no, **warning})
                for warning in audit_stripe_collapse(rgb):
                    audits.append({"panel_no": panel_no, **warning})
        except Exception:
            continue
        boxes = [
            (x0 * width, y0 * height, x1 * width, y1 * height)
            for x0, y0, x1, y1 in normalized
        ]
        for warning in audit_split_faces(boxes, expected_count, width):
            audits.append({"panel_no": panel_no, **warning})
        if face_available:
            for warning in audit_no_face(boxes, expected_count, composition):
                audits.append({"panel_no": panel_no, **warning})
            for warning in audit_extreme_closeup(
                    boxes, width, height, composition):
                audits.append({"panel_no": panel_no, **warning})
            for warning in audit_ghost_double(boxes, expected_count, width):
                audits.append({"panel_no": panel_no, **warning})
            for warning in audit_face_cropped(
                    boxes, width, height, composition):
                audits.append({"panel_no": panel_no, **warning})
            for warning in audit_tiny_face(
                    boxes, expected_count, width, height, composition):
                audits.append({"panel_no": panel_no, **warning})
            for warning in audit_oversized_face(
                    boxes, expected_count, width, height, composition):
                audits.append({"panel_no": panel_no, **warning})
            for warning in audit_hair_mass(
                    rgb, boxes, width, height, composition):
                audits.append({"panel_no": panel_no, **warning})
    return audits


# 幾何監査の警告コードごとに、顔の一貫性へかける上限。
GEOMETRY_SCORE_CAPS = {
    "split_face": 59,
    "too_many_faces": 69,
    "split_screen": 59,
    "no_face": 59,
    "extreme_closeup": 59,
    "ghost_double": 69,
    "face_cropped": 69,
    "tiny_face": 69,
    "wavy_collapse": 59,
    "stripe_collapse": 59,
    "hair_swap": 69,
    "hair_tone": 69,
    "oversized_face": 69,
    "hair_mass": 69,
}


def merge_geometry_audits(result: dict, audits: list) -> dict:
    """幾何監査の警告をVLM評価へ合流させる。

    分割顔・顔過多のコマは不合格コマへ追加し、再生成振り分け
    （regenerate_panels）の対象にする。VLMが高得点を付けていても
    幾何判定が優先する。
    """
    if not audits:
        return result
    merged = dict(result)
    scores = dict(merged.get("scores") or {})
    caps = list(merged.get("score_caps") or [])
    for audit in audits:
        cap = GEOMETRY_SCORE_CAPS.get(audit.get("code"))
        if cap is not None and scores.get("顔の一貫性", 0) > cap:
            caps.append({"key": "顔の一貫性", "cap": cap,
                         "reason": audit.get("message", audit.get("code", "")),
                         "before": scores["顔の一貫性"]})
            scores["顔の一貫性"] = cap
    merged["scores"] = scores
    merged["score_caps"] = caps
    merged["geometry_audits"] = audits
    merged["failed_panels"] = sorted(
        set(merged.get("failed_panels") or [])
        | {audit["panel_no"] for audit in audits}
    )
    merged["failed_keys"] = failed_keys(scores)
    actions = repair_actions(scores)
    if not any(action["action"] == "regenerate_panels" for action in actions):
        actions.insert(0, {"action": "regenerate_panels",
                           "keys": ["幾何監査"]})
    merged["repair_actions"] = actions
    notes = "、".join(
        "コマ{}: {}".format(audit["panel_no"], audit.get("message", ""))
        for audit in audits
    )
    merged["detail"] = (merged.get("detail", "") + " 幾何監査: " + notes).strip()
    return merged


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
        "この漫画はモノクロ前提です。色が残っている、階調が潰れてベタとトーンが読み分けられない場合は減点してください。\n"
        "各コマは一つの場面を描いた単独イラストでなければなりません。\n"
        "一つのコマ内に複数の場面・分割画面・コマ枠がある場合、または絵に文字や吹き出しが描き込まれている場合は不合格です。\n"
        "吹き出しとセリフはアプリが後から合成するため、絵に描き込まれた文字・吹き出しだけを不合格にしてください。\n"
        "さらにdetailに日本語で短く理由を書き、failed_panelsに品質基準未満または上記条件に違反したコマ番号をすべて書いてください。\n"
        "reasonsには項目ごとに減点理由を必ず書いてください。問題がなければ「問題なし」と書いてください。"
        "髪型・髪色・服装がコマ間で変わっている場合は顔の一貫性を59以下にしてください。"
        "表情が場面の感情（穏やか・接近・緊張・山場・余韻）と合っていない、顔アップで表情が読み取れない場合は顔の一貫性を減点し、reasonsに書いてください。"
        "コマ画像が枠を埋めず白い帯が残っている、人物が二重に描かれている、絵に文字が描き込まれている場合は、"
        "該当コマをfailed_panelsに入れてください。全項目を同じ点数にしないでください。\n"
        "failed_panelsの番号はシナリオのpanels配列順で、1から始まります。不合格がなければ空配列にしてください。\n"
        "形式例: "
        '{"顔の一貫性":75,"手・体の崩れ":80,"吹き出しの被り":90,"読み順":95,"話のつながり":70,'
        '"reasons":{"顔の一貫性":"問題なし","手・体の崩れ":"問題なし","吹き出しの被り":"問題なし",'
        '"読み順":"問題なし","話のつながり":"問題なし"},'
        '"detail":"全コマの人物と吹き出しを確認した","failed_panels":[]}'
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
        raw_reasons = parsed.get("reasons")
        reasons = {}
        if isinstance(raw_reasons, dict):
            reasons = {key: str(raw_reasons.get(key, "")) for key in SCORE_KEYS}
        detail = str(parsed.get("detail", ""))
        adjusted, caps = apply_score_caps(scores, reasons, detail)
        return {
            "scores": adjusted,
            "raw_scores": scores,
            "reasons": reasons,
            "score_caps": caps,
            "detail": detail,
            "failed_panels": parsed["failed_panels"],
            "failed_keys": failed_keys(adjusted),
            "repair_actions": repair_actions(adjusted),
        }, None
    except requests.RequestException as error:
        return None, "Qwen2.5-VL接続エラー: {}".format(error)
    except (json.JSONDecodeError, ValueError) as error:
        return None, "Qwen2.5-VL採点JSONエラー: {}".format(error)
