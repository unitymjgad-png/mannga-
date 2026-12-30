"""上位漫画AI: 全体構成を決める層。

シナリオAIがコマを書く前に、ページ数配分・見せ場（大ゴマ）・
ページめくりフック・クライマックス位置を決める。まずはルールベースで
構成JSONを作り、LLM（Qwen3.6 27B共用）への指示文も生成する。
固定コマ割りでページ数を増やすと違和感が出る問題への対策。
"""
from typing import Dict, List

# 物語の山場配分: 序盤/中盤/終盤の比率
_PHASES = [
    ("導入", 0.20),
    ("展開", 0.35),
    ("山場", 0.30),
    ("結末", 0.15),
]


def plan_pages(page_count: int) -> List[Dict]:
    """ページ数から各ページの役割・コマ数・見せ場を決める。"""
    page_count = max(1, int(page_count))
    pages: List[Dict] = []
    # 役割の割り当て
    roles: List[str] = []
    for name, ratio in _PHASES:
        roles.extend([name] * max(1, round(page_count * ratio)))
    roles = (roles + ["展開"] * page_count)[:page_count]
    if page_count == 1:
        roles = ["完結"]
    elif page_count >= 4:
        roles[-1] = "結末"

    climax_page = max(1, round(page_count * 0.8)) if page_count > 1 else 1
    for index in range(1, page_count + 1):
        role = roles[index - 1]
        is_climax = index == climax_page
        is_last = index == page_count
        if is_climax and page_count > 1:
            panel_count = 5          # 大ゴマ中心でコマ数を減らす（生成仕様の下限5）
            showcase = True
        elif role == "導入":
            panel_count = 5
            showcase = index == 1    # 1ページ目は掴みの大ゴマ
        elif is_last:
            panel_count = 5
            showcase = True          # 決めゴマで締める
        else:
            panel_count = 6
            showcase = False
        pages.append({
            "page": index,
            "role": role,
            "panel_count": panel_count,
            "showcase_panel": showcase,
            # 最終ページ以外は、次を読みたくなる引きで終える
            "page_turn_hook": not is_last,
            "climax": is_climax,
            # 見開き設計: 奇数ページは左、偶数ページは右（右開き）。
            # 見せ場はめくった直後（偶数→奇数の境目）に置くと効く。
            "spread_side": "left" if index % 2 == 1 else "right",
            "after_page_turn": index > 1 and index % 2 == 1,
        })
    return pages


def build_director_prompt(synopsis: str, page_count: int) -> str:
    """上位AI（LLM）に構成JSONを出させる指示文。"""
    plan = plan_pages(page_count)
    lines = [
        "あなたは漫画の編集者です。次のあらすじを{}ページの漫画構成にしてください。".format(page_count),
        "あらすじ: {}".format(synopsis.strip()),
        "ページ配分は次に従ってください:",
    ]
    for page in plan:
        notes = []
        if page["showcase_panel"]:
            notes.append("見せ場の大ゴマを1つ入れる")
        if page["page_turn_hook"]:
            notes.append("最後のコマは次ページへの引きにする")
        if page["climax"]:
            notes.append("ここがクライマックス")
        if page.get("after_page_turn"):
            notes.append("めくった直後のページ。冒頭に見せ場を置ける")
        lines.append("- {}ページ目（{}）: {}コマ。{}".format(
            page["page"], page["role"], page["panel_count"], "、".join(notes)))
    lines.append("出力はJSONのみ。各ページに role, panel_count, summary を含めてください。")
    return "\n".join(lines)


def director_plan(synopsis: str, page_count: int) -> Dict:
    return {
        "page_count": max(1, int(page_count)),
        "pages": plan_pages(page_count),
        "prompt": build_director_prompt(synopsis, page_count),
    }
