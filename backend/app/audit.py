"""生成前audit: 画像生成に進む前に、シナリオとキャラ設計の問題を検出する。

画像生成は1ページでも数分かかる。生成してから崩れに気づくより、
生成前に「直せる問題」を全部出す方が速い。stockedge/manga-generatorの
生成前チェックの考え方を参考に、ルールベースで実装したもの。
"""
from typing import Dict, List

from .quality import SEVERE_CODES, check_scenario_quality, quality_score

# キャラ固定に最低限ほしい要素。欠けるとコマごとに別人になる
_DESIGN_KEYWORDS = {
    "髪": ("髪", "hair"),
    "服装": ("服", "シャツ", "ワンピース", "スーツ", "制服", "コート", "outfit", "shirt", "dress"),
    "目": ("目", "eye"),
}
MAX_CAST_PER_PANEL = 3
MAX_DIALOGUE_CHARS_PER_PAGE = 160


def audit_scenario(scenario: Dict) -> Dict:
    """生成前チェック。blockersが空なら生成に進んでよい。"""
    blockers: List[Dict] = []
    warnings: List[Dict] = []

    for warning in check_scenario_quality(scenario):
        if warning["code"] in SEVERE_CODES:
            blockers.append(warning)
        else:
            warnings.append(warning)

    designs = scenario.get("character_designs") or []
    pages = scenario.get("pages") or []
    cast_names = set()
    for page in pages:
        for panel in (page.get("panels") or []) if isinstance(page, dict) else []:
            if isinstance(panel, dict):
                cast_names.update(str(c).strip() for c in panel.get("characters") or [])

    if cast_names and not designs:
        blockers.append({
            "page": 1, "panel": None, "code": "no_character_designs",
            "message": "登場人物の設計（character_designs）がありません。キャラがコマごとに変わります",
        })

    for design in designs:
        if not isinstance(design, dict):
            continue
        name = str(design.get("name", "")).strip() or "無名"
        text = "{} {}".format(design.get("design", ""), design.get("must_keep", ""))
        if not str(design.get("name_en", "")).strip():
            warnings.append({
                "page": 1, "panel": None, "code": "no_name_en",
                "message": "「{}」の英語名がありません。英訳で名前がぶれる可能性があります".format(name),
            })
        if not str(design.get("must_keep", "")).strip():
            blockers.append({
                "page": 1, "panel": None, "code": "no_must_keep",
                "message": "「{}」のmust_keep（固定要素）が空です。髪型・服装がコマごとに変わります".format(name),
            })
        for label, keywords in _DESIGN_KEYWORDS.items():
            if not any(word in text for word in keywords):
                warnings.append({
                    "page": 1, "panel": None, "code": "design_missing_{}".format(label),
                    "message": "「{}」の設計に{}の指定がありません".format(name, label),
                })

    for page_no, page in enumerate(pages, start=1):
        panels = page.get("panels") if isinstance(page, dict) else None
        if not isinstance(panels, list):
            continue
        dialogue_chars = 0
        compositions = set()
        for panel_no, panel in enumerate(panels, start=1):
            if not isinstance(panel, dict):
                continue
            cast = panel.get("characters") or []
            if len(cast) > MAX_CAST_PER_PANEL:
                warnings.append({
                    "page": page_no, "panel": panel_no, "code": "crowded_panel",
                    "message": "{}ページ目コマ{}に人物が{}人います。顔が崩れやすくなります".format(
                        page_no, panel_no, len(cast)),
                })
            compositions.add(str(panel.get("composition", "")))
            for key in ("dialogue", "draft_dialogue"):
                for item in panel.get(key) or []:
                    if isinstance(item, dict):
                        dialogue_chars += len(str(item.get("text", "")))
                break
        if dialogue_chars > MAX_DIALOGUE_CHARS_PER_PAGE:
            warnings.append({
                "page": page_no, "panel": None, "code": "dialogue_budget",
                "message": "{}ページ目のセリフ合計が{}文字です。吹き出しで絵が埋まります".format(
                    page_no, dialogue_chars),
            })
        if len(panels) >= 5 and len(compositions) <= 2:
            warnings.append({
                "page": page_no, "panel": None, "code": "composition_variety",
                "message": "{}ページ目の構図が{}種類しかありません。寄りと引きで緩急をつけてください".format(
                    page_no, len(compositions)),
            })

    return {
        "ready": not blockers,
        "score": quality_score(scenario),
        "blockers": blockers,
        "warnings": warnings,
    }
