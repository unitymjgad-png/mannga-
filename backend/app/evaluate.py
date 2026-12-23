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


def clean_json(raw: str) -> Dict:
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match:
        text = match.group(0)
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    return json.loads(text)


def evaluate_page(
    image_path: Path,
    ollama_url: str,
    model: str,
    timeout: int = 180,
) -> Tuple[Optional[Dict], Optional[str]]:
    if not image_path.exists():
        return None, "完成ページ画像が見つかりません"

    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    prompt = (
        "この漫画ページを厳密に採点してください。\n"
        "次の5項目をそれぞれ0〜100の整数で採点し、JSONだけを返してください。\n"
        "顔の一貫性、手・体の崩れ、吹き出しの被り、読み順、話のつながり。\n"
        "さらにdetailに日本語で短く理由を書き、failed_panelsに基準未満のコマ番号配列を書いてください。\n"
        "形式例: "
        '{"顔の一貫性":75,"手・体の崩れ":80,"吹き出しの被り":90,"読み順":95,"話のつながり":70,'
        '"detail":"日本語の理由","failed_panels":[1]}'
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
                "keep_alive": "10m",
            },
            timeout=timeout,
        )
        response.raise_for_status()
        parsed = clean_json(response.json().get("response", ""))
        scores = {}
        for key in SCORE_KEYS:
            value = parsed.get(key)
            if not isinstance(value, int):
                raise ValueError("{}の採点値が整数ではありません".format(key))
            scores[key] = max(0, min(100, value))
        failed_panels = parsed.get("failed_panels", [])
        if not isinstance(failed_panels, list):
            failed_panels = []
        parsed["failed_panels"] = [
            int(panel) for panel in failed_panels
            if isinstance(panel, int) or str(panel).isdigit()
        ]
        return {"scores": scores, "detail": str(parsed.get("detail", "")), "failed_panels": parsed["failed_panels"]}, None
    except requests.RequestException as error:
        return None, "Qwen2.5-VL接続エラー: {}".format(error)
    except (json.JSONDecodeError, ValueError) as error:
        return None, "Qwen2.5-VL採点JSONエラー: {}".format(error)
