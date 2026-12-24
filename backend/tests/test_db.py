import json
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.app.db import Database


def test_delete_work_removes_associated_records():
    with TemporaryDirectory() as directory:
        database = Database(Path(directory) / "manga.db")
        work = database.create_work(
            "genre=日常",
            {
                "genre": "日常",
                "synopsis": "テスト",
                "characters": [],
            },
        )
        work_id = work["id"]
        database.update_work_scenario(
            work_id,
            {"title": "テスト", "pages": [{"panels": [{"scene": "部屋"}]}]},
        )
        database.create_job(work_id, "scenario")
        database.save_panel(work_id, 1, "prompt", 10, "/tmp/panel.png")
        database.save_page(work_id, 1, "4-grid", "/tmp/page.png")
        database.save_evaluation(work_id, 1, {"score": 90}, True, "ok")

        assert database.delete_work(work_id)
        assert database.get_work(work_id) is None
        assert list(database.list_panels(work_id)) == []
        assert list(database.list_pages(work_id)) == []
        assert list(database.list_jobs(work_id)) == []
        assert list(database.list_evaluations(work_id)) == []


def test_database_migrates_legacy_dialogue_without_losing_existing_text():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "manga.db"
        database = Database(path)
        work = database.create_work(
            "genre=日常",
            {"genre": "日常", "synopsis": "テスト", "characters": []},
        )
        legacy_scenario = {
            "title": "旧作品",
            "pages": [{
                "panels": [{
                    "dialogue": [{
                        "speaker": "主人公",
                        "text": "既存セリフ",
                        "bubble": "normal",
                    }],
                }],
            }],
        }
        with database.connect() as connection:
            connection.execute(
                "UPDATE works SET scenario_json = ? WHERE id = ?",
                (json.dumps(legacy_scenario, ensure_ascii=False), work["id"]),
            )

        migrated = Database(path).get_work(work["id"])["scenario_json"]
        panel = migrated["pages"][0]["panels"][0]
        assert panel["dialogue"][0]["text"] == "既存セリフ"
        assert panel["draft_dialogue"][0]["text"] == "既存セリフ"
        assert panel["dialogue_manual"] is False
