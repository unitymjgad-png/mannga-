"""キャラクター一貫性と演出バジェットの補助モジュール。

同種アプリ調査（docs/competitor-research.md）で有効だった設計を取り入れる:
- キャラクターごとの固定プロンプトブロック（must_keep / must_avoid）を
  全コマのプロンプト先頭に注入する（TT_AutoManga / ComfyUI-Manga-Autopilot の方式）
- 名前が言及されたキャラは cast に無くても参照対象に含める（Panelsmith の方式）
- 同一キャラの重複出現を数えて再生成判定する（Panelsmith の方式）
- 吹き出し種別の「スタイルバジェット」で叫び・小声の乱用を抑える（TT_AutoManga）
- 固定 seed + バリアント番号で再現可能な候補生成計画を作る

実モデルには依存しない純粋関数だけを置く。画像生成側は戻り値を
プロンプト・ネガティブ・seed にそのまま使える。
"""

import hashlib
import re

# 吹き出し種別の上限比率。plain を基本とし、叫び・小声・心の声はアクセント。
BUBBLE_STYLE_BUDGET = {
    "shout": 0.2,
    "whisper": 0.2,
    "thought": 0.3,
}

SHOT_TYPES = ("wide", "medium", "close_up", "extreme_close_up", "splash")

# モノクロ前提の明度変換。髪色タグ（bright pink hair等）はコマごとに
# 明るい髪／暗い髪へ揺れて一貫性を壊すため、色名を決定的な明度指定へ
# 置き換える。設定画・固定ブロック・描写の全経路で同じ変換を通すことで
# 単独コマと複数コマの髪トーンを揃える。
_TONE_BY_COLOR = {
    "black": "dark-toned", "jet": "dark-toned", "navy": "dark-toned",
    "dark brown": "dark-toned", "brown": "medium-dark-toned",
    "auburn": "medium-dark-toned", "red": "medium-toned",
    "orange": "medium-toned", "green": "medium-toned",
    "blue": "medium-toned", "purple": "medium-toned",
    "violet": "medium-toned", "pink": "light-toned",
    "blonde": "light-toned", "blond": "light-toned",
    "silver": "light-toned", "white": "light-toned",
    "platinum": "light-toned", "gray": "medium-toned",
    "grey": "medium-toned", "golden": "light-toned",
}
_TONE_TARGET = (
    r"(hair|eyes|eye|sweater|shirt|dress|skirt|jacket|coat|pants|"
    r"uniform|ribbon|hat|scarf|hoodie|blazer|suit|kimono|apron)"
)


def monochrome_tone_text(text):
    """色名＋外見名詞を明度指定へ変換する（モノクロ生成用）。"""
    result = str(text or "")

    def replace(match):
        modifier = (match.group(1) or "").strip().lower()
        color = match.group(2).lower()
        middle = (match.group(3) or "").strip()
        target = match.group(4)
        tone = _TONE_BY_COLOR.get(color, "medium-toned")
        if modifier in ("bright", "light", "pale") and tone == "medium-toned":
            tone = "light-toned"
        if modifier in ("dark", "deep") and tone == "medium-toned":
            tone = "medium-dark-toned"
        if modifier in ("dark", "deep") and color == "brown":
            tone = "dark-toned"
        return " ".join(p for p in (tone, middle, target) if p)

    colors = "|".join(sorted(_TONE_BY_COLOR, key=len, reverse=True))
    pattern = re.compile(
        r"\b(?:(bright|light|pale|dark|deep)\s+)?({})\s+"
        r"((?:long|short|medium|straight|wavy|curly|knit)\s+)?{}".format(
            colors, _TONE_TARGET),
        re.IGNORECASE,
    )
    return pattern.sub(replace, result)


def strong_hair_tone_text(text):
    """明度指定の髪タグをモデルが知る強い語へ置換する（モノクロ用）。

    light-toned hair は学習データにほぼ無い造語で、候補6枚でも
    暗髪化した。white hair / black hair は Illustrious 系が強く
    学習しているタグで、モノクロではそのまま明度指定になる。
    medium は中間トーンを保つため置換しない。
    """
    result = str(text or "")
    length = r"(long|short|medium|straight|wavy|curly)"
    for tone, word in (("medium-dark-toned", "dark brown"),
                       ("light-toned", "white"),
                       ("dark-toned", "black")):
        # "light-toned long hair" と "long light-toned hair" の両語順
        result = re.sub(
            r"\b{}\s+(?:{}\s+)?hair\b".format(tone, length),
            lambda m, w=word: "{} {}hair".format(w, (m.group(1) + " ") if m.group(1) else ""),
            result, flags=re.I)
        result = re.sub(
            r"\b{}\s+{}\s+hair\b".format(length, tone),
            lambda m, w=word: "{} {} hair".format(w, m.group(1)),
            result, flags=re.I)
    return result


def hair_tone_of(text):
    """髪タグの明度区分（light/medium/dark）を返す。無ければ空文字。

    色名（bright pink hair）と明度指定（light-toned hair）の両方を受ける。
    生成側で反対明度のネガティブを入れるための判定に使う。
    """
    converted = monochrome_tone_text(str(text or "")).lower()
    match = re.search(r"(light|medium-dark|medium|dark)-toned[^,]*hair", converted)
    if not match:
        return ""
    return "dark" if match.group(1) in ("dark", "medium-dark") else match.group(1)


# 反対明度の髪をネガティブで抑える。候補採点の減点だけでは
# 候補3枚とも髪明度が外れるコマがあり、生成側の制御が必要だった。
_OPPOSITE_HAIR_NEGATIVE = {
    "light": "dark hair, black hair",
    "dark": "light hair, white hair, blonde hair",
}


def opposite_hair_negative(tone):
    """髪明度と反対側の髪タグ（ネガティブ用）。無ければ空文字。"""
    return _OPPOSITE_HAIR_NEGATIVE.get(str(tone or ""), "")


def _tokens(text):
    # 文区切りでも分ける。"leather shoes. Natural hair" のような
    # 文をまたいだタグが髪タグとして重み付けされる事故を防ぐ。
    return [t.strip() for t in re.split(r"[,、/.。]", str(text or "")) if t.strip()]


# 固定ブロックに残す外見キーワード。髪・目・服装が一貫性の核で、
# それ以外の長い説明文はCLIPの77トークンを圧迫し複数キャラコマを崩壊させる。
_APPEARANCE_KEYWORDS = (
    "hair", "eyes", "eye", "glasses", "ribbon", "uniform", "dress", "shirt",
    "jacket", "coat", "skirt", "pants", "suit", "sweater", "hat", "cap",
    "ponytail", "twintails", "braid", "bob", "bangs", "beard", "mole",
    "earring", "necklace", "scarf", "apron", "kimono", "hoodie", "blazer",
)


def compress_design_tags(must_keep, body, max_tags=5, max_words=12):
    """キャラ設計を短いタグ列に圧縮する。

    must_keep を優先し、design 本文からは外見キーワードを含む短い句だけを
    重複なく補う。長い設計文をそのまま注入すると、描写側の設計注入と
    合わせて三重になり、複数キャラコマが群衆化・顔タイル化する。
    """
    tags = []
    seen = set()
    words = 0

    def add(tag):
        nonlocal words
        key = tag.lower()
        if not key or key in seen or len(tags) >= max_tags:
            return
        # 包含関係の重複タグは落とす（例: white long hair があるのに
        # white hair を重ねるとトークンを浪費する。実機プロンプトで確認）。
        key_words = set(key.split())
        if any(key_words <= set(t.lower().split())
               or set(t.lower().split()) <= key_words for t in tags):
            return
        count = len(tag.split())
        if words + count > max_words:
            return
        seen.add(key)
        tags.append(tag)
        words += count

    def shorten(clause):
        # 長い句は外見キーワードを含む部分だけを残す。
        # 例: "Dark brown medium hair with a silver braid on the left"
        #   -> "Dark brown medium hair"（キーワード直後で切る）
        words = clause.split()
        if len(words) <= 5:
            return clause
        for i, word in enumerate(words):
            if word.lower().strip(".,") in _APPEARANCE_KEYWORDS and i >= 1:
                return " ".join(words[max(0, i - 3):i + 1])
        return ""

    for tag in _tokens(must_keep):
        add(shorten(tag.strip(" .")))
    for clause in _tokens(body):
        clause = clause.strip(" .")
        if clause and any(k in clause.lower() for k in _APPEARANCE_KEYWORDS):
            add(shorten(clause))
    return [t for t in tags if t]


def build_character_block(design):
    """character_designs の1件から固定プロンプトブロックを作る。

    must_keep は先頭に置き、design 本文より優先させる。
    本文は短いタグ列に圧縮し、長い設計文は注入しない。
    must_avoid はネガティブ用に分離する。
    """
    name = str(design.get("name_en") or design.get("name") or "").strip()
    must_avoid = _tokens(design.get("must_avoid"))
    body = str(design.get("design") or design.get("appearance") or "").strip()
    parts = []
    # Illustrious系は人数・性別タグが効く。設計文の服装キーワードから推定し、
    # 曖昧な場合は付けない（誤った性別固定を避ける）。
    lowered = (body + " " + str(design.get("must_keep") or "")).lower()
    # 服装だけだとセーター等の男性に性別タグが付かず、単独コマで
    # 女性化した（実機コマ1）。性別語・代名詞・日本語の性別表現も見る。
    female_keys = ("skirt", "dress", "pumps", "ribbon", "blouse",
                   "1girl", "girl", "woman", "female", "she ", "her ",
                   "女性", "少女", "彼女", "女の子")
    male_keys = ("pants", "suit", "blazer", "trousers",
                 "1boy", "boy", "man", "male", "he ", "his ",
                 "男性", "少年", "彼", "男の子")
    # "woman" が "man" を含むため英単語は単語境界で数える。
    def _hits(keys):
        total = 0
        for k in keys:
            if k.isascii():
                total += bool(re.search(r"\b" + re.escape(k.strip()) + r"\b",
                                        lowered))
            else:
                total += k in lowered
        return total
    female_hits = _hits(female_keys)
    male_hits = _hits(male_keys)
    if female_hits > male_hits:
        parts.append("1girl")
    elif male_hits > female_hits:
        parts.append("1boy")
    if name:
        parts.append(name)
    tags = compress_design_tags(design.get("must_keep"), body)
    # 髪型はコマごとに最も揺れる要素。髪タグを先頭へ寄せて重みを付け、
    # CLIPの前方トークンと強調記法の両方で固定する。
    hair_tags = [t for t in tags if "hair" in t.lower()
                 or any(k in t.lower() for k in
                        ("ponytail", "twintails", "braid", "bob", "bangs"))]
    other_tags = [t for t in tags if t not in hair_tags]
    parts.extend("({}:1.25)".format(t) for t in hair_tags[:2])
    parts.extend(hair_tags[2:] + other_tags)
    return {
        "name": str(design.get("name") or name),
        "name_en": name,
        "prompt_block": ", ".join(parts),
        "negative_block": ", ".join(must_avoid),
        "hair_tone": hair_tone_of(" ".join(hair_tags) or lowered),
        "reference_image": design.get("reference_image") or "",
        "lora": design.get("lora") or "",
        "lora_weight": design.get("lora_weight"),
        "ip_adapter_weight": design.get("ip_adapter_weight"),
    }


def build_story_bible(scenario):
    """作品全体で使い回す設定集（キャラ・場所・画風）を組み立てる。"""
    designs = scenario.get("character_designs") or []
    characters = [build_character_block(d) for d in designs if isinstance(d, dict)]
    return {
        "characters": characters,
        "style_profile": str(scenario.get("style_profile") or "").strip(),
        "locations": [str(x).strip() for x in (scenario.get("locations") or []) if str(x).strip()],
    }


def panel_cast(panel, bible):
    """コマに登場させるキャラブロックを決める。

    characters に無くても、場面・動作・セリフ話者に名前が出たら含める。
    含めないと画像モデルが別人（そっくりさん）を発明するため。
    """
    listed = [str(c) for c in (panel.get("characters") or [])]
    text = " ".join(
        str(panel.get(k) or "") for k in ("scene", "action", "expression", "composition")
    )
    speakers = [
        str(d.get("speaker") or "")
        for d in (panel.get("dialogue") or panel.get("draft_dialogue") or [])
        if isinstance(d, dict)
    ]
    def mentioned(name):
        # 英字名は単語境界で照合する。部分文字列だと短い英名が
        # composition 等の英単語に誤爆し、単独コマに別キャラの
        # 固定ブロックが混入して髪明度が入れ替わる（実機コマ2）。
        if re.fullmatch(r"[A-Za-z][A-Za-z' -]*", name):
            return len(name) >= 3 and bool(
                re.search(r"\b{}\b".format(re.escape(name)), text, re.I))
        return name in text

    cast = []
    seen_names = set()
    for block in bible.get("characters", []):
        # 英訳が同じ名前の設計を重複返した場合に二重注入しない。
        if block["name"] in seen_names:
            continue
        names = {block["name"], block["name_en"]} - {""}
        if names & set(listed) or names & set(speakers) or any(
                mentioned(n) for n in names):
            seen_names.add(block["name"])
            cast.append(block)
    return cast


def panel_prompt_blocks(panel, bible):
    """コマ用プロンプトへ注入する固定ブロックとネガティブを返す。"""
    cast = panel_cast(panel, bible)
    positive = [b["prompt_block"] for b in cast if b["prompt_block"]]
    if bible.get("style_profile"):
        positive.append(bible["style_profile"])
    negative = [b["negative_block"] for b in cast if b["negative_block"]]
    # 明暗両方のキャラがいるコマでは反対明度ネガティブが互いに打ち消し合う
    # ため入れない。全員同じ明度方向のときだけ生成側で髪明度を寄せる。
    tones = {b.get("hair_tone") for b in cast if b.get("hair_tone")}
    if len(tones) == 1:
        opposite = _OPPOSITE_HAIR_NEGATIVE.get(next(iter(tones)))
        if opposite:
            negative.append(opposite)
    # 単独コマは逆性別を名指しで止める（設定画と同じ対策）。
    # 2人コマでは互いに打ち消し合うため入れない。
    if len(cast) == 1:
        block = cast[0].get("prompt_block") or ""
        if block.startswith("1girl"):
            negative.append("1boy, male, man, masculine")
        elif block.startswith("1boy"):
            negative.append("1girl, female, woman, dress, skirt")
    return {
        "cast": [b["name"] for b in cast],
        "positive_blocks": positive,
        "negative_blocks": negative,
        "reference_images": [b["reference_image"] for b in cast if b["reference_image"]],
    }


def deterministic_seed(work_key, panel_no, variant=0, base_seed=2026):
    """作品・コマ・候補番号から再現可能な seed を作る。"""
    raw = "{}:{}:{}:{}".format(work_key, panel_no, variant, base_seed)
    return int(hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8], 16) % (2**31)


def variant_plan(work_key, panel_no, variants=4, base_seed=2026):
    """候補生成（1〜4枚）と比較選択のための計画を返す。"""
    count = max(1, min(4, int(variants)))
    return [
        {
            "variant": i,
            "seed": deterministic_seed(work_key, panel_no, i, base_seed),
            "panel_no": panel_no,
        }
        for i in range(count)
    ]


def duplicate_verdict(expected_cast, detected_counts, max_retries=2, attempt=0):
    """同一キャラの重複出現に対する再生成判定。

    detected_counts: {キャラ名: 検出回数}（VLM/顔検出の結果を想定）
    重複があれば再生成し、上限到達後は最良候補採用に回す。
    """
    duplicates = {
        name: count
        for name, count in (detected_counts or {}).items()
        if name in expected_cast and int(count) > 1
    }
    missing = [name for name in expected_cast if int((detected_counts or {}).get(name, 0)) == 0]
    if not duplicates and not missing:
        return {"action": "accept", "duplicates": {}, "missing": []}
    if attempt < max_retries:
        return {"action": "regenerate", "duplicates": duplicates, "missing": missing}
    return {"action": "keep_best", "duplicates": duplicates, "missing": missing}


def bubble_style_warnings(scenario):
    """吹き出し種別の比率がバジェットを超えたら警告する。"""
    counts = {}
    total = 0
    for page in scenario.get("pages") or []:
        for panel in page.get("panels") or []:
            for line in panel.get("dialogue") or panel.get("draft_dialogue") or []:
                if not isinstance(line, dict):
                    continue
                kind = str(line.get("bubble") or "normal")
                counts[kind] = counts.get(kind, 0) + 1
                total += 1
    warnings = []
    if total >= 5:
        for kind, limit in BUBBLE_STYLE_BUDGET.items():
            ratio = counts.get(kind, 0) / total
            if ratio > limit:
                warnings.append(
                    "{}吹き出しが{:.0%}で上限{:.0%}を超えています".format(kind, ratio, limit)
                )
    return warnings


def shot_variety_warnings(scenario):
    """同じショットが連続しすぎるページを警告する。"""
    warnings = []
    for page_no, page in enumerate(scenario.get("pages") or [], start=1):
        shots = [
            str(p.get("shot") or p.get("composition") or "")
            for p in (page.get("panels") or [])
        ]
        run = 1
        for prev, cur in zip(shots, shots[1:]):
            run = run + 1 if cur and cur == prev else 1
            if run >= 4:
                warnings.append(
                    "{}ページ目で同じ構図が{}コマ連続しています".format(page_no, run)
                )
                break
    return warnings
