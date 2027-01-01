from backend.app.consistency import (
    bubble_style_warnings,
    build_character_block,
    build_story_bible,
    deterministic_seed,
    duplicate_verdict,
    panel_cast,
    panel_prompt_blocks,
    shot_variety_warnings,
    variant_plan,
)


def _scenario():
    return {
        "title": "テスト",
        "style_profile": "monochrome manga, screentone",
        "character_designs": [
            {
                "name": "主人公",
                "name_en": "Hero",
                "design": "short black hair, school uniform",
                "must_keep": "red ribbon, round glasses",
                "must_avoid": "long hair, hat",
                "reference_image": "refs/hero.png",
            },
            {"name": "相手役", "name_en": "Partner", "design": "bob hair"},
        ],
        "pages": [{"panels": []}],
    }


def test_character_block_puts_must_keep_first_and_splits_negative():
    block = build_character_block(_scenario()["character_designs"][0])
    # 髪型タグは重み付きで先頭へ寄せる（コマごとの髪型の揺れ対策）
    assert block["prompt_block"].startswith(
        "1girl, Hero, (short black hair:1.25), red ribbon, round glasses")
    assert block["negative_block"] == "long hair, hat"
    assert block["reference_image"] == "refs/hero.png"


def test_panel_cast_includes_mentioned_but_unlisted_character():
    bible = build_story_bible(_scenario())
    panel = {"characters": ["主人公"], "scene": "相手役と再会する駅", "action": "", "dialogue": []}
    names = [b["name"] for b in panel_cast(panel, bible)]
    assert names == ["主人公", "相手役"]


def test_panel_prompt_blocks_include_style_and_references():
    bible = build_story_bible(_scenario())
    panel = {"characters": ["主人公"], "scene": "公園", "dialogue": []}
    blocks = panel_prompt_blocks(panel, bible)
    assert "monochrome manga, screentone" in blocks["positive_blocks"]
    assert blocks["reference_images"] == ["refs/hero.png"]
    assert blocks["negative_blocks"][0] == "long hair, hat"
    # 黒髪キャラ単独コマでは反対明度（明るい髪）もネガティブに入る。
    assert any("white hair" in n for n in blocks["negative_blocks"])


def test_seed_is_deterministic_and_variant_dependent():
    assert deterministic_seed("work", 1, 0) == deterministic_seed("work", 1, 0)
    assert deterministic_seed("work", 1, 0) != deterministic_seed("work", 1, 1)
    plan = variant_plan("work", 3, variants=9)
    assert len(plan) == 4
    assert len({p["seed"] for p in plan}) == 4


def test_duplicate_verdict_regenerates_then_keeps_best():
    counts = {"主人公": 2, "相手役": 0}
    assert duplicate_verdict(["主人公", "相手役"], counts, attempt=0)["action"] == "regenerate"
    assert duplicate_verdict(["主人公", "相手役"], counts, attempt=2)["action"] == "keep_best"
    ok = {"主人公": 1, "相手役": 1}
    assert duplicate_verdict(["主人公", "相手役"], ok)["action"] == "accept"


def test_bubble_style_budget_warns_on_shout_overuse():
    panels = [
        {"dialogue": [{"speaker": "主人公", "text": "わあ", "bubble": "shout"}]}
        for _ in range(5)
    ]
    warnings = bubble_style_warnings({"pages": [{"panels": panels}]})
    assert warnings and "shout" in warnings[0]


def test_shot_variety_warns_on_long_run():
    panels = [{"shot": "medium"} for _ in range(4)]
    warnings = shot_variety_warnings({"pages": [{"panels": panels}]})
    assert warnings
    varied = [{"shot": s} for s in ("wide", "medium", "close_up", "splash")]
    assert shot_variety_warnings({"pages": [{"panels": varied}]}) == []


def test_character_block_compresses_long_design_to_short_tags():
    from backend.app.consistency import compress_design_tags

    design = {
        "name": "美咲",
        "name_en": "Misaki",
        "design": (
            "a gentle woman in her late twenties with a warm smile, "
            "long straight black hair, brown eyes, beige knit sweater, "
            "long skirt, small silver earrings, kind and calm personality, "
            "soft spoken voice, loves reading books in quiet cafes"
        ),
        "must_keep": "long straight black hair, beige knit sweater",
        "must_avoid": "short hair",
    }
    block = build_character_block(design)
    # 重複タグは1回だけ、長い説明文は入らない
    assert block["prompt_block"].count("long straight black hair") == 1
    assert "personality" not in block["prompt_block"]
    assert "cafes" not in block["prompt_block"]
    assert len(block["prompt_block"].split()) <= 18
    tags = compress_design_tags(design["must_keep"], design["design"])
    assert tags[0] == "long straight black hair"
    assert len(tags) <= 6


def test_character_block_shortens_long_must_keep_clauses():
    design = {
        "name": "春樹",
        "name_en": "Haruki",
        "design": "Dark brown medium hair with a silver braid on the left, "
                  "grey knit sweater over a checkered shirt, khaki pants",
        "must_keep": "Dark brown medium hair with a silver braid on the left, "
                     "grey knit sweater over a checkered shirt, khaki pants",
    }
    block = build_character_block(design)
    assert "Dark brown medium hair" in block["prompt_block"]
    assert "grey knit sweater" in block["prompt_block"]
    assert "khaki pants" in block["prompt_block"]


def test_character_block_adds_count_gender_tag_from_clothing():
    girl = build_character_block({
        "name": "蒼音", "name_en": "Aoi",
        "design": "Bright pink long hair, light blue sweater, long skirt",
        "must_keep": "Bright pink long hair, long skirt",
    })
    assert girl["prompt_block"].startswith("1girl, Aoi")
    boy = build_character_block({
        "name": "春樹", "name_en": "Haruki",
        "design": "Dark brown medium hair, grey knit sweater, khaki pants",
        "must_keep": "Dark brown medium hair, khaki pants",
    })
    assert boy["prompt_block"].startswith("1boy, Haruki")


def test_character_block_weights_hair_tag_first():
    block = build_character_block({
        "name": "美咲", "name_en": "Misaki",
        "design": "long straight black hair, white sweater, long skirt",
        "must_keep": "white sweater, long straight black hair",
    })
    prompt = block["prompt_block"]
    assert "(long straight black hair:1.25)" in prompt
    assert prompt.index("hair") < prompt.index("white sweater")


def test_character_block_does_not_span_sentences():
    block = build_character_block({
        "name": "春樹", "name_en": "Haruki",
        "design": "Dark brown medium hair, khaki pants and leather shoes. "
                  "Natural hair texture, grey knit sweater",
        "must_keep": "Dark brown medium hair, grey knit sweater",
    })
    assert "shoes. Natural" not in block["prompt_block"]
    assert "(Dark brown medium hair:1.25)" in block["prompt_block"]


def test_monochrome_tone_text_converts_hair_color_to_tone():
    from backend.app.consistency import monochrome_tone_text
    assert monochrome_tone_text("Bright pink long hair") == "light-toned long hair"
    assert monochrome_tone_text("bright pink hair, long skirt") == \
        "light-toned hair, long skirt"
    assert monochrome_tone_text("dark brown hair") == "dark-toned hair"
    assert monochrome_tone_text("black hair, blue eyes") == \
        "dark-toned hair, medium-toned eyes"
    assert monochrome_tone_text("light blue sweater") == "light-toned sweater"
    # 色名でない語は変えない
    assert monochrome_tone_text("long straight hair") == "long straight hair"


def test_hair_tone_of_color_and_tone_names():
    from backend.app.consistency import hair_tone_of
    assert hair_tone_of("Bright pink long hair") == "light"
    assert hair_tone_of("(light-toned long hair:1.25)") == "light"
    assert hair_tone_of("dark brown medium hair") == "dark"
    assert hair_tone_of("long hair") == ""


def test_panel_blocks_opposite_hair_negative_single_tone_only():
    from backend.app.consistency import build_story_bible, panel_prompt_blocks
    scenario = {"character_designs": [
        {"name": "美咲", "name_en": "Misaki",
         "design": "Bright pink long hair, long skirt",
         "must_keep": "Bright pink long hair, long skirt"},
        {"name": "春樹", "name_en": "Haruki",
         "design": "Dark brown medium hair, khaki pants",
         "must_keep": "Dark brown medium hair, khaki pants"},
    ]}
    bible = build_story_bible(scenario)
    solo = panel_prompt_blocks({"characters": ["美咲"]}, bible)
    assert any("dark hair" in n for n in solo["negative_blocks"])
    both = panel_prompt_blocks({"characters": ["美咲", "春樹"]}, bible)
    assert not any("dark hair" in n or "white hair" in n
                   for n in both["negative_blocks"])


def test_strong_hair_tone_text_uses_known_tags():
    from backend.app.consistency import strong_hair_tone_text, hair_tone_of
    assert strong_hair_tone_text("(light-toned long hair:1.25)") == "(white long hair:1.25)"
    assert strong_hair_tone_text("dark-toned medium hair") == "black medium hair"
    assert strong_hair_tone_text("medium-dark-toned hair") == "dark brown hair"
    # 中間トーンと髪以外は変えない
    assert strong_hair_tone_text("medium-toned hair, light-toned sweater") == \
        "medium-toned hair, light-toned sweater"
    # 置換後も明度判定できる
    assert hair_tone_of(strong_hair_tone_text("light-toned long hair")) == "light"
    assert hair_tone_of(strong_hair_tone_text("dark-toned hair")) == "dark"


def test_panel_cast_ascii_name_needs_word_boundary():
    # 短い英名が composition の英単語に部分一致して、単独コマへ
    # 別キャラの固定ブロックが混入しないこと。
    bible = {"characters": [
        {"name": "春樹", "name_en": "up", "prompt_block": "1boy",
         "negative_block": "", "reference_image": "", "hair_tone": "dark"},
        {"name": "蒼音", "name_en": "Aoi", "prompt_block": "1girl",
         "negative_block": "", "reference_image": "", "hair_tone": "light"},
    ], "style_profile": "", "locations": []}
    panel = {"characters": ["蒼音"], "scene": "カフェ入り口",
             "action": "駆け寄る", "expression": "明るい",
             "composition": "close_up_eyes", "dialogue": []}
    assert [b["name"] for b in panel_cast(panel, bible)] == ["蒼音"]


def test_gender_tag_from_gender_words_and_solo_negative():
    """服装でなく性別語からも1boy/1girlを付け、単独コマは逆性別を止める。"""
    from backend.app.consistency import build_story_bible, panel_prompt_blocks
    scenario = {"character_designs": [
        {"name": "春樹", "name_en": "Haruki",
         "design": "A young man with black medium hair, sweater",
         "must_keep": "black medium hair, sweater"},
        {"name": "蒼音", "name_en": "Aoi",
         "design": "A young woman with white long hair, sweater",
         "must_keep": "white long hair, sweater"},
    ]}
    bible = build_story_bible(scenario)
    blocks = {b["name"]: b["prompt_block"] for b in bible["characters"]}
    assert blocks["春樹"].startswith("1boy"), blocks
    assert blocks["蒼音"].startswith("1girl"), blocks
    solo = panel_prompt_blocks({"characters": ["春樹"]}, bible)
    assert any("1girl" in n for n in solo["negative_blocks"])
    both = panel_prompt_blocks({"characters": ["春樹", "蒼音"]}, bible)
    assert not any("masculine" in n for n in both["negative_blocks"])
