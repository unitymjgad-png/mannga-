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
