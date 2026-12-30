import json

from backend.app.rl import (
    DEFAULT_ARMS,
    Arm,
    BanditPolicy,
    ExperienceLog,
    ExperienceStore,
    compute_reward,
    export_adaption_preference_csv,
    export_dpo_jsonl,
    preference_pairs,
    run_mock_loop,
)


def _scenario(dialogue=True, sfx="ドン"):
    panels = []
    for i in range(5):
        panels.append({
            "scene": "公園", "action": "歩く", "expression": "笑顔",
            "characters": ["主人公"],
            "draft_dialogue": (
                [{"speaker": "主人公", "text": "セリフ{}".format(i),
                  "bubble": "normal"}] if dialogue else []),
            "dialogue": [], "sfx": sfx if i == 0 else "",
        })
    return {"title": "テスト", "pages": [{"panels": panels}],
            "character_designs": [{"name": "主人公"}]}


def test_reward_quality_only_clean_scenario():
    result = compute_reward(_scenario())
    assert result["reward"] == 100.0
    assert result["severe_count"] == 0


def test_reward_penalizes_severe_warnings():
    result = compute_reward(_scenario(dialogue=False, sfx="紙の舞い散る音"))
    assert result["severe_count"] >= 2
    assert result["reward"] < 50.0


def test_reward_with_vlm_scores_all_pass_bonus():
    scores = {"顔の一貫性": 80, "手・体の崩れ": 80, "吹き出しの被り": 90,
              "読み順": 95, "話のつながり": 80}
    result = compute_reward(_scenario(), scores)
    assert result["all_pass"]
    assert result["failed_keys"] == []
    assert result["reward"] == 100.0


def test_reward_with_vlm_scores_below_thresholds():
    scores = {"顔の一貫性": 35, "手・体の崩れ": 35, "吹き出しの被り": 40,
              "読み順": 45, "話のつながり": 30}
    result = compute_reward(_scenario(), scores)
    assert len(result["failed_keys"]) == 5
    assert result["vlm_score"] == 50.0
    assert result["reward"] == 70.0  # 0.4*100 + 0.6*50


def test_bandit_tries_untried_arms_first():
    policy = BanditPolicy(seed=1)
    seen = []
    for _ in range(len(DEFAULT_ARMS)):
        arm = policy.select()
        seen.append(arm.name)
        policy.update(arm.name, 50.0)
    assert set(seen) == {a.name for a in DEFAULT_ARMS}


def test_bandit_learns_better_arm_ucb():
    result = run_mock_loop(episodes=200, seed=42, strategy="ucb")
    assert result["best_arm"] == "rich_dialogue"
    assert result["last_window_mean"] > result["first_window_mean"]
    top = result["ranking"][0]
    assert top["arm"] == "rich_dialogue"
    assert top["trials"] > 100  # 学習後は最良の腕に集中する


def test_bandit_learns_better_arm_epsilon_greedy():
    result = run_mock_loop(episodes=200, seed=42, strategy="epsilon_greedy")
    assert result["best_arm"] == "rich_dialogue"
    assert result["improvement"] > 0


def test_policy_save_load_roundtrip(tmp_path):
    policy = BanditPolicy(seed=1)
    policy.update("baseline", 80.0)
    policy.update("no_rules", 40.0)
    path = tmp_path / "policy.json"
    policy.save(path)
    loaded = BanditPolicy.load(path)
    assert loaded.counts == policy.counts
    assert loaded.best_arm().name == "baseline"


def test_experience_log_and_preference_pairs(tmp_path):
    log = ExperienceLog(tmp_path / "exp.jsonl")
    context = {"genre": "コメディ", "synopsis": "猫と朝ごはん"}
    log.append(context, DEFAULT_ARMS[0], {"reward": 90.0}, completion="良い台本")
    log.append(context, DEFAULT_ARMS[1], {"reward": 50.0}, completion="悪い台本")
    log.append({"genre": "恋愛"}, DEFAULT_ARMS[0], {"reward": 70.0},
               completion="単独")
    records = log.load()
    assert len(records) == 3
    pairs = preference_pairs(records, min_margin=10.0)
    assert len(pairs) == 1
    assert pairs[0]["chosen"] == "良い台本"
    assert pairs[0]["rejected"] == "悪い台本"


def test_experience_store_sqlite(tmp_path):
    store = ExperienceStore(tmp_path / "rl.db")
    store.append({"genre": "日常"}, Arm("baseline", {"temperature": 0.7}),
                 {"reward": 75.0}, completion="台本")
    records = store.load()
    assert len(records) == 1
    assert records[0]["reward"] == 75.0
    assert records[0]["params"]["temperature"] == 0.7


def test_preference_exports():
    pairs = [{"context": {"genre": "コメディ"}, "chosen": "良い",
              "rejected": "悪い"}]
    dpo = export_dpo_jsonl(pairs)
    row = json.loads(dpo.strip())
    assert row["chosen"] == "良い" and row["rejected"] == "悪い"
    csv_text = export_adaption_preference_csv(pairs)
    assert csv_text.startswith("prompt,chosen_completion,rejected_completion")
    assert "良い" in csv_text and "悪い" in csv_text
