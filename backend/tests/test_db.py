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
