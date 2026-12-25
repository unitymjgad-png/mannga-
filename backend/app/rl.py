"""漫画クオリティを目的変数にした強化学習ループ（バンディット方策）。

重いモデルの重みは更新しない。生成パラメータ（プロンプト規則の有無、
温度、コマ数、セリフ量、修正回数）の組み合わせを「腕（arm）」として、
生成結果の報酬から UCB / epsilon-greedy で良い組み合わせを選ぶよう学習する。

報酬は既存の2系統を組み合わせる:
- quality.py のルールベース品質チェック（モデル不要、即時）
- evaluate.py の VLM 採点5項目（顔70/手体70/吹き出し80/読み順90/話60）

経験は JSONL / SQLite に記録し、高報酬と低報酬のペアを
Adaption Preference 形式・DPO 形式で書き出して、将来の本格的な
RLHF/DPO（モデル重みの更新）へ接続できるようにする。
"""
import csv
import hashlib
import io
import json
import math
import random
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from backend.app.evaluate import DEFAULT_THRESHOLDS, SCORE_KEYS
from backend.app.quality import check_scenario_quality, quality_score, severe_warnings

# 報酬の重み: VLM採点がある場合はそちらを重くする（絵の崩れを見られるため）
QUALITY_WEIGHT = 0.4
VLM_WEIGHT = 0.6
SEVERE_PENALTY = 15.0   # 重い崩れ（セリフなし・重複・説明文オノマトペ）1件ごと
ALL_PASS_BONUS = 5.0    # 5項目すべてしきい値以上


@dataclass
class Arm:
    """生成パラメータの組み合わせ1つ。バンディットの腕。"""
    name: str
    params: Dict = field(default_factory=dict)

    def to_dict(self) -> Dict:
        return {"name": self.name, "params": dict(self.params)}


# 既定の腕。まず「規則あり・中温度・5コマ」を基準に、1要素ずつ振る。
DEFAULT_ARMS: List[Arm] = [
    Arm("baseline", {"prompt_rules": True, "temperature": 0.7,
                     "panel_count": 5, "dialogue_density": "normal",
                     "repair_attempts": 3}),
    Arm("no_rules", {"prompt_rules": False, "temperature": 0.7,
                     "panel_count": 5, "dialogue_density": "normal",
                     "repair_attempts": 3}),
    Arm("low_temp", {"prompt_rules": True, "temperature": 0.4,
                     "panel_count": 5, "dialogue_density": "normal",
                     "repair_attempts": 3}),
    Arm("high_temp", {"prompt_rules": True, "temperature": 1.0,
                      "panel_count": 5, "dialogue_density": "normal",
                      "repair_attempts": 3}),
    Arm("few_panels", {"prompt_rules": True, "temperature": 0.7,
                       "panel_count": 4, "dialogue_density": "normal",
                       "repair_attempts": 3}),
    Arm("many_panels", {"prompt_rules": True, "temperature": 0.7,
                        "panel_count": 6, "dialogue_density": "normal",
                        "repair_attempts": 3}),
    Arm("rich_dialogue", {"prompt_rules": True, "temperature": 0.7,
                          "panel_count": 5, "dialogue_density": "rich",
                          "repair_attempts": 3}),
    Arm("lean_dialogue", {"prompt_rules": True, "temperature": 0.7,
                          "panel_count": 5, "dialogue_density": "lean",
                          "repair_attempts": 3}),
]


def compute_reward(scenario: Dict, scores: Optional[Dict] = None) -> Dict:
    """シナリオ（と任意でVLM採点）から報酬0〜100と内訳を返す。

    scores が無い場合は品質チェックのみで評価する（画像生成前の段階）。
    """
    q = float(quality_score(scenario))
    severe = severe_warnings(scenario)
    breakdown = {
        "quality_score": q,
        "warning_count": len(check_scenario_quality(scenario)),
        "severe_count": len(severe),
        "severe_codes": sorted({w["code"] for w in severe}),
        "vlm_score": None,
        "failed_keys": [],
        "all_pass": False,
    }
    if scores:
        # しきい値で正規化: しきい値ちょうど=100相当とし、超過は頭打ち
        ratios = []
        for key in SCORE_KEYS:
            value = float(scores.get(key, 0))
            limit = float(DEFAULT_THRESHOLDS[key])
            ratios.append(min(value / limit, 1.0) * 100.0)
            if value < limit:
                breakdown["failed_keys"].append(key)
        vlm = sum(ratios) / len(ratios)
        breakdown["vlm_score"] = round(vlm, 2)
        breakdown["all_pass"] = not breakdown["failed_keys"]
        total = QUALITY_WEIGHT * q + VLM_WEIGHT * vlm
        if breakdown["all_pass"]:
            total += ALL_PASS_BONUS
    else:
        total = q
    total -= SEVERE_PENALTY * len(severe)
    breakdown["reward"] = round(max(0.0, min(100.0, total)), 2)
    return breakdown


class BanditPolicy:
    """UCB1（既定）または epsilon-greedy で腕を選ぶ方策。

    状態は腕ごとの試行回数と報酬合計だけ。JSONに保存して
    アプリ再起動後も学習を引き継げる。
    """

    def __init__(self, arms: Sequence[Arm] = DEFAULT_ARMS,
                 strategy: str = "ucb", epsilon: float = 0.1,
                 exploration: float = 10.0, seed: Optional[int] = None):
        if strategy not in ("ucb", "epsilon_greedy"):
            raise ValueError("strategy は ucb か epsilon_greedy")
        self.arms = list(arms)
        self.strategy = strategy
        self.epsilon = epsilon
        self.exploration = exploration  # 報酬0〜100スケールに合わせた探索係数
        self.counts = [0] * len(self.arms)
        self.reward_sums = [0.0] * len(self.arms)
        self._rng = random.Random(seed)

    def mean_reward(self, index: int) -> float:
        if self.counts[index] == 0:
            return 0.0
        return self.reward_sums[index] / self.counts[index]

    def select(self) -> Arm:
        # 未試行の腕を先に一通り試す（UCBの前提）
        for i, count in enumerate(self.counts):
            if count == 0:
                return self.arms[i]
        if self.strategy == "epsilon_greedy":
            if self._rng.random() < self.epsilon:
                return self._rng.choice(self.arms)
            best = max(range(len(self.arms)), key=self.mean_reward)
            return self.arms[best]
        total = sum(self.counts)
        def ucb(i: int) -> float:
            return self.mean_reward(i) + self.exploration * math.sqrt(
                math.log(total) / self.counts[i])
        return self.arms[max(range(len(self.arms)), key=ucb)]

    def update(self, arm_name: str, reward: float) -> None:
        for i, arm in enumerate(self.arms):
            if arm.name == arm_name:
                self.counts[i] += 1
                self.reward_sums[i] += float(reward)
                return
        raise ValueError("未知の腕: {}".format(arm_name))

    def ranking(self) -> List[Dict]:
        rows = [{
            "arm": arm.name,
            "params": dict(arm.params),
            "trials": self.counts[i],
            "mean_reward": round(self.mean_reward(i), 2),
        } for i, arm in enumerate(self.arms)]
        return sorted(rows, key=lambda r: r["mean_reward"], reverse=True)

    def best_arm(self) -> Arm:
        tried = [i for i, c in enumerate(self.counts) if c > 0]
        if not tried:
            return self.arms[0]
        return self.arms[max(tried, key=self.mean_reward)]

    def to_dict(self) -> Dict:
        return {
            "strategy": self.strategy,
            "epsilon": self.epsilon,
            "exploration": self.exploration,
            "arms": [a.to_dict() for a in self.arms],
            "counts": list(self.counts),
            "reward_sums": list(self.reward_sums),
        }

    @classmethod
    def from_dict(cls, data: Dict, seed: Optional[int] = None) -> "BanditPolicy":
        arms = [Arm(a["name"], dict(a.get("params") or {}))
                for a in data.get("arms") or []]
        policy = cls(arms or DEFAULT_ARMS,
                     strategy=data.get("strategy", "ucb"),
                     epsilon=data.get("epsilon", 0.1),
                     exploration=data.get("exploration", 10.0), seed=seed)
        policy.counts = list(data.get("counts") or [0] * len(policy.arms))
        policy.reward_sums = list(
            data.get("reward_sums") or [0.0] * len(policy.arms))
        return policy

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                        encoding="utf-8")

    @classmethod
    def load(cls, path: Path, seed: Optional[int] = None) -> "BanditPolicy":
        path = Path(path)
        if not path.exists():
            return cls(seed=seed)
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")),
                             seed=seed)


def context_key(context: Dict) -> str:
    """選好ペアを作るための文脈キー（ジャンル・あらすじ等のハッシュ）。"""
    raw = json.dumps(context or {}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class ExperienceLog:
    """生成ごとの経験（文脈・腕・報酬・出力）をJSONLに追記する。"""

    def __init__(self, path: Path):
        self.path = Path(path)

    def append(self, context: Dict, arm: Arm, reward: Dict,
               completion: str = "") -> Dict:
        record = {
            "context_key": context_key(context),
            "context": context,
            "arm": arm.name,
            "params": dict(arm.params),
            "reward": reward.get("reward"),
            "breakdown": reward,
            "completion": completion,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def load(self) -> List[Dict]:
        if not self.path.exists():
            return []
        records = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                records.append(json.loads(line))
        return records


class ExperienceStore:
    """経験をSQLiteにも残す版。既存DBとは別ファイルで衝突を避ける。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(self.path)) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS rl_experiences ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "context_key TEXT, context_json TEXT, arm TEXT, "
                "params_json TEXT, reward REAL, breakdown_json TEXT, "
                "completion TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)")

    def append(self, context: Dict, arm: Arm, reward: Dict,
               completion: str = "") -> None:
        with sqlite3.connect(str(self.path)) as conn:
            conn.execute(
                "INSERT INTO rl_experiences "
                "(context_key, context_json, arm, params_json, reward, "
                "breakdown_json, completion) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (context_key(context),
                 json.dumps(context, ensure_ascii=False), arm.name,
                 json.dumps(arm.params, ensure_ascii=False),
                 reward.get("reward"),
                 json.dumps(reward, ensure_ascii=False), completion))

    def load(self) -> List[Dict]:
        with sqlite3.connect(str(self.path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM rl_experiences ORDER BY id").fetchall()
        return [{
            "context_key": row["context_key"],
            "context": json.loads(row["context_json"] or "{}"),
            "arm": row["arm"],
            "params": json.loads(row["params_json"] or "{}"),
            "reward": row["reward"],
            "breakdown": json.loads(row["breakdown_json"] or "{}"),
            "completion": row["completion"] or "",
        } for row in rows]


def preference_pairs(records: Sequence[Dict],
                     min_margin: float = 10.0) -> List[Dict]:
    """同じ文脈で報酬差が min_margin 以上の高/低ペアを作る。

    将来のDPO/Adaption Preference学習の材料。completion が空の記録は除く。
    """
    by_context: Dict[str, List[Dict]] = {}
    for record in records:
        if record.get("completion") and record.get("reward") is not None:
            by_context.setdefault(record["context_key"], []).append(record)
    pairs = []
    for key, group in by_context.items():
        if len(group) < 2:
            continue
        best = max(group, key=lambda r: r["reward"])
        worst = min(group, key=lambda r: r["reward"])
        if best["reward"] - worst["reward"] >= min_margin:
            pairs.append({
                "context_key": key,
                "context": best.get("context") or {},
                "chosen": best["completion"],
                "rejected": worst["completion"],
                "chosen_reward": best["reward"],
                "rejected_reward": worst["reward"],
                "chosen_arm": best.get("arm"),
                "rejected_arm": worst.get("arm"),
            })
    return pairs


def export_dpo_jsonl(pairs: Sequence[Dict]) -> str:
    """DPO用の {prompt, chosen, rejected} JSONL文字列。"""
    lines = []
    for pair in pairs:
        prompt = json.dumps(pair.get("context") or {},
                            ensure_ascii=False, sort_keys=True)
        lines.append(json.dumps({
            "prompt": prompt,
            "chosen": pair["chosen"],
            "rejected": pair["rejected"],
        }, ensure_ascii=False))
    return "\n".join(lines) + ("\n" if lines else "")


def export_adaption_preference_csv(pairs: Sequence[Dict]) -> str:
    """Adaption Preference形式のCSV文字列（prompt,chosen,rejected）。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["prompt", "chosen_completion", "rejected_completion"])
    for pair in pairs:
        prompt = json.dumps(pair.get("context") or {},
                            ensure_ascii=False, sort_keys=True)
        writer.writerow([prompt, pair["chosen"], pair["rejected"]])
    return buffer.getvalue()


# --- モック環境（実モデルなしでループの学習を検証する） ---

# 腕ごとの「真の」平均報酬。規則あり・中温度・セリフ豊富が良い、という仮定。
MOCK_TRUE_REWARDS = {
    "baseline": 72.0,
    "no_rules": 48.0,
    "low_temp": 66.0,
    "high_temp": 55.0,
    "few_panels": 63.0,
    "many_panels": 60.0,
    "rich_dialogue": 80.0,
    "lean_dialogue": 52.0,
}


def mock_reward(arm: Arm, rng: random.Random) -> float:
    mean = MOCK_TRUE_REWARDS.get(arm.name, 50.0)
    return max(0.0, min(100.0, rng.gauss(mean, 6.0)))


def run_mock_loop(episodes: int = 200, seed: int = 42,
                  strategy: str = "ucb") -> Dict:
    """モック環境でバンディットを回し、報酬推移の要約を返す。"""
    rng = random.Random(seed)
    policy = BanditPolicy(strategy=strategy, seed=seed)
    history = []
    for _ in range(episodes):
        arm = policy.select()
        reward = mock_reward(arm, rng)
        policy.update(arm.name, reward)
        history.append({"arm": arm.name, "reward": round(reward, 2)})
    window = max(1, episodes // 4)
    first_mean = sum(h["reward"] for h in history[:window]) / window
    last_mean = sum(h["reward"] for h in history[-window:]) / window
    return {
        "episodes": episodes,
        "strategy": strategy,
        "first_window_mean": round(first_mean, 2),
        "last_window_mean": round(last_mean, 2),
        "improvement": round(last_mean - first_mean, 2),
        "best_arm": policy.best_arm().name,
        "ranking": policy.ranking(),
        "history": history,
    }
