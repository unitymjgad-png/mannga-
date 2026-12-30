import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.app import main


class FakeDatabase:
    def __init__(self):
        self.saved_panels = []
        self.updated_scenarios = []
        self.job_updates = []

    def get_work(self, work_id):
        return {"id": work_id, "scenario_json": {"title": "test", "pages": [{"panels": [{}]}]}}

    def create_job(self, work_id, kind):
        return {"id": "job-1", "work_id": work_id, "kind": kind}

    def update_job(self, *args):
        self.job_updates.append(args)

    def save_panel(self, *args):
        self.saved_panels.append(args)

    def list_panels(self, work_id):
        return []

    def update_work_scenario(self, work_id, scenario):
        self.updated_scenarios.append((work_id, scenario))


def test_image_generation_route_passes_rough_stage(monkeypatch):
    database = FakeDatabase()
    captured = {}
    monkeypatch.setattr(main, "database", database)
    monkeypatch.setattr(
        main,
        "_queue_panel_image_generation",
        lambda work, job, seed, panel_no=None, stage="final": captured.update(
            work=work, seed=seed, panel_no=panel_no, stage=stage
        ),
    )

    response = TestClient(main.app).post("/api/works/work-1/images/generate?seed=83&stage=rough")

    assert response.status_code == 200
    assert captured["stage"] == "rough"
    assert captured["seed"] == 83
    assert captured["panel_no"] is None


def test_image_generation_route_rejects_unknown_stage():
    response = TestClient(main.app).post(
        "/api/works/work-1/images/generate?stage=thumbnail"
    )

    assert response.status_code == 422


def test_rough_job_saves_rough_asset_without_running_dialogue_rewrite(monkeypatch):
    database = FakeDatabase()
    queued = []
    commands = []
    monkeypatch.setattr(main, "database", database)
    monkeypatch.setattr(main.job_queue, "submit", lambda function: queued.append(function))

    def fake_run(command, **kwargs):
        commands.append(command)
        payload = {
            "stage": "rough",
            "panels": [{
                "panel_no": 1,
                "prompt": "pencil rough",
                "seed": 2026,
                "image_path": "/tmp/panel-1-rough.png",
            }],
            "character_designs": [],
        }
        return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(main.subprocess, "run", fake_run)
    monkeypatch.setattr(main, "_render_saved_work_page", lambda *args: {})
    monkeypatch.setattr(
        main,
        "rewrite_dialogue",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("rough drafts must not trigger VLM dialogue rewrite")
        ),
    )

    work = {"id": "work-1", "scenario_json": {"title": "test", "pages": [{"panels": [{}]}]}}
    job = {"id": "job-1"}
    main._queue_panel_image_generation(work, job, 2026, stage="rough")
    assert len(queued) == 1
    queued[0]()

    assert commands[0][-2:] == ["--stage", "rough"]
    assert database.saved_panels[0][-1] == "/tmp/panel-1-rough.png"
    assert database.updated_scenarios == []
    assert database.job_updates[-1][1:3] == ("done", 100)
