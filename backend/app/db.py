import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, Optional
from uuid import uuid4


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path), timeout=30)
        connection.row_factory = sqlite3.Row
        return connection

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS panels (
                    id TEXT PRIMARY KEY,
                    work_id TEXT NOT NULL,
                    panel_no INTEGER NOT NULL,
                    prompt TEXT,
                    seed INTEGER,
                    image_path TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(work_id) REFERENCES works(id)
                );

                CREATE TABLE IF NOT EXISTS pages (
                    id TEXT PRIMARY KEY,
                    work_id TEXT NOT NULL,
                    page_no INTEGER NOT NULL,
                    template_id TEXT NOT NULL,
                    image_path TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(work_id) REFERENCES works(id)
                );

                CREATE TABLE IF NOT EXISTS evaluations (
                    id TEXT PRIMARY KEY,
                    work_id TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    scores_json TEXT NOT NULL,
                    total INTEGER NOT NULL,
                    passed INTEGER NOT NULL,
                    detail TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(work_id) REFERENCES works(id)
                );

                CREATE TABLE IF NOT EXISTS works (
                    id TEXT PRIMARY KEY,
                    title TEXT,
                    prompt TEXT NOT NULL,
                    genre TEXT,
                    mood TEXT,
                    format TEXT,
                    ending TEXT,
                    characters_json TEXT,
                    synopsis TEXT,
                    scenario_json TEXT,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    work_id TEXT NOT NULL,
                    type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    progress INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    finished_at TEXT,
                    FOREIGN KEY(work_id) REFERENCES works(id)
                );
                """
            )
            self._migrate_scenario_dialogue(connection)

    @staticmethod
    def _migrate_scenario_dialogue(connection: sqlite3.Connection) -> None:
        rows = connection.execute(
            "SELECT id, scenario_json FROM works WHERE scenario_json IS NOT NULL"
        ).fetchall()
        for row in rows:
            try:
                scenario = json.loads(row["scenario_json"])
            except json.JSONDecodeError:
                continue
            if not isinstance(scenario, dict) or not isinstance(
                scenario.get("pages"), list
            ):
                continue
            changed = False
            for page in scenario.get("pages", []):
                if not isinstance(page, dict) or not isinstance(
                    page.get("panels"), list
                ):
                    continue
                for panel in page.get("panels", []):
                    if not isinstance(panel, dict):
                        continue
                    if "draft_dialogue" not in panel:
                        panel["draft_dialogue"] = json.loads(
                            json.dumps(panel.get("dialogue", []), ensure_ascii=False)
                        )
                        changed = True
                    if "dialogue_manual" not in panel:
                        panel["dialogue_manual"] = False
                        changed = True
            if changed:
                connection.execute(
                    "UPDATE works SET scenario_json = ? WHERE id = ?",
                    (json.dumps(scenario, ensure_ascii=False), row["id"]),
                )

    def create_work(self, prompt: str, input_data: Dict[str, Any]) -> Dict[str, Any]:
        work_id = str(uuid4())
        now = "CURRENT_TIMESTAMP"
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO works (
                    id, title, prompt, genre, mood, format, ending,
                    characters_json, synopsis, scenario_json, status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))
                """,
                (
                    work_id,
                    None,
                    prompt,
                    input_data["genre"],
                    input_data.get("mood", ""),
                    input_data.get("format", "1-page"),
                    input_data.get("ending", ""),
                    json.dumps(input_data.get("characters", []), ensure_ascii=False),
                    input_data["synopsis"],
                    None,
                    "queued",
                ),
            )
        return self.get_work(work_id)

    def create_job(self, work_id: str, job_type: str) -> Dict[str, Any]:
        job_id = str(uuid4())
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO jobs (id, work_id, type, status, progress, created_at)
                VALUES (?, ?, ?, 'queued', 0, datetime('now'))
                """,
                (job_id, work_id, job_type),
            )
        return self.get_job(job_id)

    def update_job(self, job_id: str, status: str, progress: int = 0, error: Optional[str] = None) -> None:
        finished = "datetime('now')" if status in ("done", "failed") else "NULL"
        with self.connect() as connection:
            connection.execute(
                f"""
                UPDATE jobs
                SET status = ?, progress = ?, error = ?, finished_at = {finished}
                WHERE id = ?
                """,
                (status, progress, error, job_id),
            )

    def update_work_scenario(self, work_id: str, scenario: Dict[str, Any], status: str = "done") -> None:
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE works
                SET title = ?, scenario_json = ?, status = ?, updated_at = datetime('now')
                WHERE id = ?
                """,
                (scenario["title"], json.dumps(scenario, ensure_ascii=False), status, work_id),
            )

    def get_work(self, work_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM works WHERE id = ?", (work_id,)).fetchone()
        return self._work_dict(row) if row else None

    def list_works(self) -> Iterable[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM works ORDER BY created_at DESC").fetchall()
        return [self._work_dict(row) for row in rows]

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def list_jobs(self, work_id: str) -> Iterable[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM jobs WHERE work_id = ? ORDER BY created_at ASC", (work_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def save_page(
        self,
        work_id: str,
        page_no: int,
        template_id: str,
        image_path: str,
    ) -> Dict[str, Any]:
        page_id = str(uuid4())
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM pages WHERE work_id = ? AND page_no = ?",
                (work_id, page_no),
            )
            connection.execute(
                """
                INSERT INTO pages (
                    id, work_id, page_no, template_id, image_path, created_at
                ) VALUES (?, ?, ?, ?, ?, datetime('now'))
                """,
                (page_id, work_id, page_no, template_id, image_path),
            )
        return self.get_page(work_id, page_no)

    def get_page(self, work_id: str, page_no: int) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM pages
                WHERE work_id = ? AND page_no = ?
                """,
                (work_id, page_no),
            ).fetchone()
        return dict(row) if row else None

    def list_pages(self, work_id: str) -> Iterable[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM pages WHERE work_id = ? ORDER BY page_no ASC",
                (work_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_panel(
        self,
        work_id: str,
        panel_no: int,
        prompt: str,
        seed: int,
        image_path: str,
    ) -> Dict[str, Any]:
        panel_id = str(uuid4())
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM panels WHERE work_id = ? AND panel_no = ?",
                (work_id, panel_no),
            )
            connection.execute(
                """
                INSERT INTO panels (
                    id, work_id, panel_no, prompt, seed, image_path, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
                """,
                (panel_id, work_id, panel_no, prompt, seed, image_path),
            )
            row = connection.execute(
                "SELECT * FROM panels WHERE id = ?", (panel_id,)
            ).fetchone()
        return dict(row)

    def list_panels(self, work_id: str) -> Iterable[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM panels WHERE work_id = ? ORDER BY panel_no ASC",
                (work_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_evaluation(
        self,
        work_id: str,
        attempt: int,
        scores: Dict[str, int],
        passed: bool,
        detail: str,
    ) -> Dict[str, Any]:
        evaluation_id = str(uuid4())
        total = sum(scores.values())
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO evaluations (
                    id, work_id, attempt, scores_json, total, passed, detail, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))
                """,
                (
                    evaluation_id,
                    work_id,
                    attempt,
                    json.dumps(scores, ensure_ascii=False),
                    total,
                    1 if passed else 0,
                    detail,
                ),
            )
            row = connection.execute(
                "SELECT * FROM evaluations WHERE id = ?", (evaluation_id,)
            ).fetchone()
        result = dict(row)
        result["scores_json"] = json.loads(result["scores_json"])
        result["passed"] = bool(result["passed"])
        return result

    def list_evaluations(self, work_id: str) -> Iterable[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM evaluations WHERE work_id = ? ORDER BY attempt ASC",
                (work_id,),
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["scores_json"] = json.loads(item["scores_json"])
            item["passed"] = bool(item["passed"])
            results.append(item)
        return results

    def delete_work(self, work_id: str) -> bool:
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM evaluations WHERE work_id = ?", (work_id,)
            )
            connection.execute(
                "DELETE FROM panels WHERE work_id = ?", (work_id,)
            )
            connection.execute(
                "DELETE FROM pages WHERE work_id = ?", (work_id,)
            )
            connection.execute("DELETE FROM jobs WHERE work_id = ?", (work_id,))
            cursor = connection.execute("DELETE FROM works WHERE id = ?", (work_id,))
        return cursor.rowcount > 0

    def _work_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        work = dict(row)
        for key in ("characters_json", "scenario_json"):
            value = work.get(key)
            if value:
                try:
                    work[key] = json.loads(value)
                except json.JSONDecodeError:
                    pass
        return work
