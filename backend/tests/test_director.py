from backend.app.director import build_director_prompt, director_plan, plan_pages


def test_one_page_plan():
    pages = plan_pages(1)
    assert len(pages) == 1
    assert pages[0]["role"] == "完結"
    assert pages[0]["page_turn_hook"] is False


def test_24_page_plan_has_climax_and_hooks():
    pages = plan_pages(24)
    assert len(pages) == 24
    assert sum(1 for p in pages if p["climax"]) == 1
    assert pages[-1]["role"] == "結末"
    assert pages[-1]["page_turn_hook"] is False
    assert all(p["page_turn_hook"] for p in pages[:-1])
    assert pages[0]["showcase_panel"] is True


def test_panel_counts_vary_by_role():
    pages = plan_pages(24)
    counts = {p["panel_count"] for p in pages}
    assert len(counts) > 1  # 固定コマ割りになっていない


def test_prompt_contains_plan():
    prompt = build_director_prompt("猫を拾う話", 4)
    assert "猫を拾う話" in prompt
    assert "4ページ" in prompt
    assert "クライマックス" in prompt


def test_director_plan_shape():
    plan = director_plan("あらすじ", 8)
    assert plan["page_count"] == 8
    assert len(plan["pages"]) == 8
    assert plan["prompt"]
