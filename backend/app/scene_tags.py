"""場面タグとコマ割り・カメラ・緩急の対応付け。

場面の種類を構造タグとして選び、推奨カメラ・コマサイズ・セリフ上限へ
機械的に対応付ける。ジャンルを問わない汎用の仕組み。
"""

from typing import Dict, List

SCENE_TAGS: Dict[str, Dict] = {
    "introduction": {
        "label": "導入",
        "camera": "wide_shot",
        "size": "medium",
        "max_dialogues": 2,
        "pacing": "calm",
    },
    "daily": {
        "label": "日常",
        "camera": "medium_shot",
        "size": "small",
        "max_dialogues": 2,
        "pacing": "calm",
    },
    "approach": {
        "label": "接近",
        "camera": "medium_shot",
        "size": "medium",
        "max_dialogues": 2,
        "pacing": "rising",
    },
    "tension": {
        "label": "緊張",
        "camera": "close_up_eyes",
        "size": "medium",
        "max_dialogues": 1,
        "pacing": "rising",
    },
    "climax": {
        "label": "山場",
        "camera": "medium_shot",
        "size": "large",
        "max_dialogues": 1,
        "pacing": "peak",
    },
    "afterglow": {
        "label": "余韻",
        "camera": "wide_shot",
        "size": "medium",
        "max_dialogues": 1,
        "pacing": "calm",
    },
    "transition": {
        "label": "転換",
        "camera": "wide_shot",
        "size": "small",
        "max_dialogues": 1,
        "pacing": "calm",
    },
    "silent_beat": {
        "label": "間",
        "camera": "detail",
        "size": "small",
        "max_dialogues": 0,
        "pacing": "calm",
    },
}


def scene_tag_spec(tag: str) -> Dict:
    """タグの推奨設定を返す。未知のタグは空 dict。"""
    return dict(SCENE_TAGS.get(str(tag or "").strip(), {}))


def check_scene_tags(panels: List[Dict]) -> List[Dict]:
    """コマ列の場面タグと実際の設定の不整合を警告として返す。"""
    warnings = []
    silent_count = 0
    for index, panel in enumerate(panels, start=1):
        tag = str(panel.get("scene_tag") or "").strip()
        if not tag:
            continue
        spec = SCENE_TAGS.get(tag)
        if spec is None:
            warnings.append({
                "panel": index,
                "code": "unknown_scene_tag",
                "message": "コマ{}の場面タグ「{}」は未定義です".format(index, tag),
            })
            continue
        if tag == "silent_beat":
            silent_count += 1
        dialogues = panel.get("dialogue") or []
        if len(dialogues) > spec["max_dialogues"]:
            warnings.append({
                "panel": index,
                "code": "scene_tag_dialogue_over",
                "message": "コマ{}は{}タグなのにセリフが{}件あります（推奨{}件まで）".format(
                    index, spec["label"], len(dialogues), spec["max_dialogues"]
                ),
            })
        size = str(panel.get("size") or "").strip()
        if tag == "climax" and size and size not in {"large", "showcase"}:
            warnings.append({
                "panel": index,
                "code": "climax_not_large",
                "message": "コマ{}は山場タグなのにコマが大きくありません".format(index),
            })
    if silent_count > 1:
        warnings.append({
            "panel": None,
            "code": "too_many_silent_beats",
            "message": "間のコマが{}件あります（1ページ1件まで推奨）".format(silent_count),
        })
    return warnings
