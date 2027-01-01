import base64
import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from PIL import Image

from .evaluate import clean_json
from .lettering import detect_face_boxes
from .models import Dialogue
from .quality import is_stage_direction_dialogue


BUBBLE_TYPES = {"normal", "shout", "thought", "whisper", "monologue"}
MAX_DIALOGUE_LENGTH = 20
SPACE_CANDIDATES = {
    "upper_left": (0.03, 0.03, 0.40, 0.30),
    "upper_right": (0.60, 0.03, 0.97, 0.30),
    "lower_left": (0.03, 0.70, 0.40, 0.97),
    "lower_right": (0.60, 0.70, 0.97, 0.97),
}


class DialogueRewriteError(Exception):
    pass


def _available_space(face_boxes: List[Tuple[float, float, float, float]]) -> List[dict]:
    regions = []
    for name, box in SPACE_CANDIDATES.items():
        overlaps_face = any(
            min(box[2], face[2]) > max(box[0], face[0])
            and min(box[3], face[3]) > max(box[1], face[1])
            for face in face_boxes
        )
        if not overlaps_face:
            regions.append({"name": name, "normalized_box": box})
    return regions


def _salvage_dialogue_items(parsed) -> List[dict]:
    """VLM清書結果の形式ゆれを救済してセリフ項目リストにする。

    実機で「清書結果のセリフ形式が正しくありません」が生成ジョブ
    全体を失敗させていた（コマ画像は保存済みなのに失敗表示）。
    配列そのもの・単一オブジェクト・未知のbubble値・空text項目など
    よくあるゆれは落とさず整え、使える項目だけ返す。
    """
    if isinstance(parsed, list):
        items = parsed
    elif isinstance(parsed, dict):
        dialogue = parsed.get("dialogue")
        if isinstance(dialogue, list):
            items = dialogue
        elif isinstance(dialogue, dict):
            items = [dialogue]
        elif isinstance(parsed.get("text"), str):
            items = [parsed]
        else:
            items = []
    else:
        items = []
    salvaged = []
    for item in items:
        if isinstance(item, str):
            item = {"speaker": "", "text": item, "bubble": "normal"}
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        speaker = item.get("speaker", "")
        if not isinstance(speaker, str):
            speaker = str(speaker)
        bubble = item.get("bubble", "normal")
        if bubble not in BUBBLE_TYPES:
            bubble = "normal"
        salvaged.append(
            {"speaker": speaker, "text": text.strip(), "bubble": bubble}
        )
    return salvaged


def _validated_dialogue(parsed, panel: Dict) -> List[dict]:
    """救済した項目をト書き除外・長文分割して確定セリフにする。"""
    validated = []
    for item in _salvage_dialogue_items(parsed):
        text = item["text"]
        # ト書き混入（感情・動作ラベル単独）は吹き出しに
        # 出さない。無言の間として落とす。
        if is_stage_direction_dialogue(text, panel):
            continue
        # 20字超は全体を失敗させず、句読点で2吹き出しに割る
        chunks = [text]
        if len(text) > MAX_DIALOGUE_LENGTH:
            cut = max(text.rfind(mark, 0, MAX_DIALOGUE_LENGTH + 1)
                      for mark in "、。！？…")
            if cut >= 4:
                chunks = [text[:cut + 1], text[cut + 1:]]
            else:
                chunks = [text[:MAX_DIALOGUE_LENGTH],
                          text[MAX_DIALOGUE_LENGTH:]]
            chunks = [c for c in chunks if c.strip()]
        for chunk in chunks:
            validated.append(
                Dialogue(
                    speaker=item["speaker"],
                    text=chunk,
                    bubble=item["bubble"],
                ).dict()
            )
    return validated


def _keep_draft_dialogue(panel: Dict) -> None:
    """清書できなかったコマは仮セリフを確定セリフとして残す。

    dialogueが空のままページ合成すると吹き出し自体が消えるため、
    仮セリフ（draft_dialogue）を救済パーサで整えて入れる。
    既に確定セリフがある場合は上書きしない。
    """
    if panel.get("dialogue"):
        return
    panel["dialogue"] = _validated_dialogue(
        {"dialogue": panel.get("draft_dialogue", [])}, panel
    )


def rewrite_dialogue(
    scenario: Dict,
    panel_images: List[Dict],
    ollama_url: str,
    model: str,
    panel_numbers: Optional[List[int]] = None,
    timeout: int = 180,
) -> Tuple[Dict, List[int], List[int]]:
    pages = scenario.get("pages", [])
    if not isinstance(pages, list) or not pages:
        raise DialogueRewriteError("セリフ清書対象のコマがありません")

    total_panels = sum(
        len(page.get("panels", []))
        for page in pages
        if isinstance(page, dict) and isinstance(page.get("panels"), list)
    )
    selected = set(panel_numbers or range(1, total_panels + 1))
    if any(panel_no < 1 or panel_no > total_panels for panel_no in selected):
        raise DialogueRewriteError("セリフ清書のコマ番号が範囲外です")

    image_by_number = {item["panel_no"]: item for item in panel_images}
    rewritten = []
    skipped = []
    model_used = False
    panel_offset = 0

    try:
        for page in pages:
            if not isinstance(page, dict) or not isinstance(page.get("panels"), list):
                raise DialogueRewriteError("ページのコマ情報が正しくありません")
            panels = page["panels"]
            page_context = [
                {
                    "panel_no": index,
                    "scene": panel.get("scene", ""),
                    "action": panel.get("action", ""),
                    "expression": panel.get("expression", ""),
                    "draft_dialogue": panel.get("draft_dialogue", panel.get("dialogue", [])),
                    "final_dialogue": panel.get("dialogue", []),
                }
                for index, panel in enumerate(panels, start=1)
            ]
            for local_no, panel in enumerate(panels, start=1):
                panel_no = panel_offset + local_no
                if panel_no not in selected:
                    continue
                if panel.get("dialogue_manual"):
                    skipped.append(panel_no)
                    continue
                image_record = image_by_number.get(panel_no)
                image_path = Path(image_record["image_path"]) if image_record else None
                if image_path is None or not image_path.is_file():
                    # 画像がないコマだけ仮セリフのまま残し、全体は止めない。
                    _keep_draft_dialogue(panel)
                    skipped.append(panel_no)
                    continue

                with Image.open(image_path) as source:
                    image = source.convert("RGB")
                    face_boxes = detect_face_boxes(image)
                    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")

                target_context = {
                    "panel_no": local_no,
                    "characters": panel.get("characters", []),
                    "scene": panel.get("scene", ""),
                    "action": panel.get("action", ""),
                    "expression": panel.get("expression", ""),
                    "composition": panel.get("composition", ""),
                    "draft_dialogue": panel.get(
                        "draft_dialogue", panel.get("dialogue", [])
                    ),
                    "face_boxes_normalized": face_boxes,
                    "candidate_bubble_regions": _available_space(face_boxes),
                }
                prompt = (
                    "あなたは漫画のセリフ編集者です。添付画像は指定コマの完成イラストです。"
                    "画像の表情・ポーズ・視線とページ全体の会話の流れを読み、"
                    "仮セリフの意図を保ちながら自然で短い確定セリフに書き直してください。"
                    "絵で分かる説明を繰り返さず、吹き出し1つあたり日本語20文字以内を目安にし、"
                    "長い説明は削るか会話として簡潔にしてください。"
                    "顔座標と候補領域を参照し、顔に被らない余白を使ってください。"
                    "出力はJSONのみ。形式は "
                    '{"dialogue":[{"speaker":"話者","text":"短いセリフ","bubble":"normal"}]}。'
                    "bubbleはnormal、shout、thought、whisper、monologueから選びます。"
                    "不要なセリフは空配列にできます。"
                    "吹き出しは原則2つまでとし、読む順（右上から左下）に並べてください。"
                    "叫び・小声・心の声はアクセントとして全体の2割以下に抑え、基本はnormalにしてください。"
                    "話者は対象コマの登場人物の中から選び、絵にいない人物に喋らせないでください。"
                    "感情の山場のコマでは、説明より短い一言か無言の間を優先してください。"
                    "textは声に出す言葉のみです。「戸惑い」「驚く」のような感情・動作の説明（ト書き）をtextに入れるのは禁止です。無言なら空配列にしてください。"
                    "\nページ全体: "
                    + json.dumps(page_context, ensure_ascii=False)
                    + "\n対象コマ: "
                    + json.dumps(target_context, ensure_ascii=False)
                )
                model_used = True
                try:
                    response = requests.post(
                        ollama_url.rstrip("/") + "/api/generate",
                        json={
                            "model": model,
                            "prompt": prompt,
                            "images": [encoded],
                            "stream": False,
                            "format": "json",
                            "keep_alive": "10m",
                            "options": {"temperature": 0.3},
                        },
                        timeout=timeout,
                    )
                    response.raise_for_status()
                    body = response.json()
                    if not isinstance(body, dict):
                        raise DialogueRewriteError(
                            "Qwen2.5-VLの応答形式が正しくありません"
                        )
                    parsed = clean_json(body.get("response", ""))
                    validated = _validated_dialogue(parsed, panel)
                except Exception:
                    # 1コマの清書失敗（形式ゆれ・接続断）で生成全体を
                    # 失敗にしない。そのコマは仮セリフのまま残す。
                    _keep_draft_dialogue(panel)
                    skipped.append(panel_no)
                    continue
                panel["dialogue"] = validated
                panel["dialogue_manual"] = False
                page_context[local_no - 1]["final_dialogue"] = validated
                rewritten.append(panel_no)
            panel_offset += len(panels)
    except requests.RequestException as error:
        raise DialogueRewriteError("Qwen2.5-VL接続エラー: {}".format(error)) from error
    finally:
        if model_used:
            try:
                requests.post(
                    ollama_url.rstrip("/") + "/api/generate",
                    json={
                        "model": model,
                        "prompt": "",
                        "stream": False,
                        "keep_alive": 0,
                    },
                    timeout=30,
                )
            except Exception:
                pass  # アンロード失敗で清書結果を失敗にしない

    return scenario, rewritten, skipped
