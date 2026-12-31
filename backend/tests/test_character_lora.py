from backend.app.character_lora import (
    build_dataset_manifest, lora_caption, training_plan, trigger_token)


def test_trigger_token_is_stable_and_unique():
    assert trigger_token("Misaki") == trigger_token("Misaki")
    assert trigger_token("Misaki") != trigger_token("Aoi")
    assert trigger_token("美咲").startswith("chr")


def test_caption_keeps_invariant_drops_variable():
    caption = lora_caption(
        "Misaki",
        "1girl, Misaki, (white long hair:1.25), blue eyes, "
        "smiling, classroom, looking at viewer")
    assert "white long hair" in caption
    assert "blue eyes" in caption
    assert "smiling" not in caption
    assert "classroom" not in caption
    assert caption.startswith(trigger_token("Misaki"))
    assert "monochrome" in caption


def test_manifest_readiness():
    few = build_dataset_manifest("Misaki", ["a.png"] * 5, "1girl, white long hair")
    assert few["ready"] is False
    enough = build_dataset_manifest(
        "Misaki", ["{}.png".format(i) for i in range(24)],
        "1girl, white long hair")
    assert enough["ready"] is True
    assert enough["count"] == 24


def test_training_plan_fits_32gb_at_768():
    plan = training_plan(24)
    assert plan["total_steps"] == 240
    assert plan["fits_32gb"] is True
    assert plan["batch_size"] == 1
    big = training_plan(24, resolution=1024)
    assert big["estimated_memory_gb"] > plan["estimated_memory_gb"]


def test_variations_cover_expression_angle_composition():
    from backend.app.character_lora import VARIATIONS, variation_prompt
    assert len(VARIATIONS) >= 20
    assert len(set(VARIATIONS)) == len(VARIATIONS)
    prompt = variation_prompt("1girl, (white long hair:1.25)", VARIATIONS[0])
    assert "white long hair" in prompt
    assert "solo" in prompt and "monochrome" in prompt


def test_trigger_map_and_injection():
    from backend.app.character_lora import inject_triggers, parse_trigger_map
    trigger_map = parse_trigger_map("春樹:chrharuki123, 蒼音:chraoi456,壊れた")
    assert trigger_map == {"春樹": "chrharuki123", "蒼音": "chraoi456"}
    blocks = inject_triggers(
        ["1boy, black medium hair", "1girl, white long hair"],
        ["春樹", "蒼音"], trigger_map)
    assert blocks[0].startswith("chrharuki123, 1boy")
    assert blocks[1].startswith("chraoi456, 1girl")
    # 二重注入しない・対応なしはそのまま
    again = inject_triggers(blocks, ["春樹", "別人"], trigger_map)
    assert again[0].count("chrharuki123") == 1
    assert again[1] == blocks[1]


def test_lora_train_helpers(tmp_path):
    import json
    import sqlite3
    from backend.app.lora_train import fixed_block_for, load_designs
    db = tmp_path / "manga.db"
    con = sqlite3.connect(str(db))
    con.execute("create table works (id text, scenario_json text)")
    scenario = {"character_designs": [{
        "name": "蒼音", "name_en": "Aoi",
        "design": "bright pink long hair, light blue sweater, pumps",
        "must_keep": "bright pink long hair, light blue sweater, pumps"}]}
    con.execute("insert into works values (?, ?)",
                ("w1", json.dumps(scenario, ensure_ascii=False)))
    con.commit()
    designs = load_designs(db, "w1")
    assert designs[0]["name"] == "蒼音"
    block_text, block = fixed_block_for(designs[0])
    # モノクロ変換で白髪ロングとして固定される
    assert "white long hair" in block_text
    assert block["hair_tone"] == "light"


def test_select_items_for_character_lora():
    from backend.app.lora_train import select_items
    items = [
        {"character": "春樹", "name_en": "Haruki"},
        {"character": "蒼音", "name_en": "Aoi"},
        {"character": "春樹", "name_en": "Haruki"},
    ]
    assert len(select_items(items)) == 3
    assert len(select_items(items, "春樹")) == 2
    assert len(select_items(items, "Aoi")) == 1
    try:
        select_items(items, "不在")
        raise AssertionError("should raise")
    except ValueError:
        pass


def test_variations_composition_dispersed():
    from backend.app.character_lora import composition_counts
    counts = composition_counts()
    # 寄り偏重を避け、引き・横顔・後ろ姿を混ぜる
    assert counts["close"] <= 8
    assert counts["wide"] >= 5
    assert counts["profile"] >= 2
    assert counts["back"] >= 2
