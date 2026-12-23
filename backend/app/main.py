import os
import json
import subprocess
import tempfile
from fastapi.responses import FileResponse
from pathlib import Path
from typing import Dict
import requests

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .db import Database
from .jobs import SerialJobQueue
from .models import LayoutRequest, ScenarioInput, WorkUpdate
from .models import EvaluationRequest
from .scenario import build_prompt, generate_scenario
from .layout import (
    TEMPLATES,
    choose_template,
    render_generated_page,
    render_placeholder_page,
)
from .evaluate import evaluate_page
from .dataset import export_adaption_csv


ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
DATABASE_PATH = DATA_DIR / "manga.db"
OUTPUT_DIR = ROOT / "output"
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")

database = Database(DATABASE_PATH)
job_queue = SerialJobQueue()

app = FastAPI(
    title="Local Manga Maker",
    version="0.1.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5174", "http://localhost:5174"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = ROOT / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/app", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")


@app.get("/api/health")
def health():
    ollama_status = "unreachable"
    try:
        response = requests.get(OLLAMA_URL.rstrip("/") + "/api/tags", timeout=3)
        if response.ok:
            ollama_status = "ok"
    except requests.RequestException:
        pass
    return {
        "status": "ok",
        "ollama_status": ollama_status,
        "ollama_url": OLLAMA_URL,
        "ollama_model": OLLAMA_MODEL,
        "database": str(DATABASE_PATH),
    }


@app.post("/api/scenario/generate")
def create_scenario(input_data: ScenarioInput):
    prompt = build_prompt(input_data.dict())
    work = database.create_work(prompt, input_data.dict())
    job = database.create_job(work["id"], "scenario")

    def run_generation():
        database.update_job(job["id"], "running", 10)
        database.update_job(job["id"], "running", 50)
        scenario, error = generate_scenario(prompt, OLLAMA_URL, OLLAMA_MODEL)
        if error:
            database.update_job(job["id"], "failed", 100, error)
            with database.connect() as connection:
                connection.execute(
                    "UPDATE works SET status = 'failed', updated_at = datetime('now') WHERE id = ?",
                    (work["id"],),
                )
            return
        database.update_work_scenario(work["id"], scenario)
        database.update_job(job["id"], "done", 100)

    job_queue.submit(run_generation)
    return {"work": work, "job": job}


@app.post("/api/scenario/{work_id}/retry")
def retry_scenario(work_id: str):
    work = database.get_work(work_id)
    if not work:
        raise HTTPException(status_code=404, detail="Work not found")
    job = database.create_job(work_id, "scenario")

    def run_generation():
        database.update_job(job["id"], "running", 10)
        database.update_job(job["id"], "running", 50)
        scenario, error = generate_scenario(work["prompt"], OLLAMA_URL, OLLAMA_MODEL)
        if error:
            database.update_job(job["id"], "failed", 100, error)
            with database.connect() as connection:
                connection.execute(
                    "UPDATE works SET status = 'failed', updated_at = datetime('now') WHERE id = ?",
                    (work_id,),
                )
            return
        database.update_work_scenario(work_id, scenario)
        database.update_job(job["id"], "done", 100)

    job_queue.submit(run_generation)
    return {"job": job}


@app.get("/api/works")
def list_works():
    return {"works": database.list_works()}


@app.post("/api/dataset/export")
def export_dataset():
    output_path = DATA_DIR / "adaption-dataset.csv"
    result = export_adaption_csv(database.list_works(), output_path)
    return result


@app.get("/api/dataset/download")
def download_dataset():
    output_path = DATA_DIR / "adaption-dataset.csv"
    if not output_path.exists():
        raise HTTPException(status_code=404, detail="Dataset not exported")
    return FileResponse(
        str(output_path),
        media_type="text/csv",
        filename="adaption-dataset.csv",
    )


@app.get("/api/works/{work_id}")
def get_work(work_id: str):
    work = database.get_work(work_id)
    if not work:
        raise HTTPException(status_code=404, detail="Work not found")
    work["jobs"] = database.list_jobs(work_id)
    work["pages"] = database.list_pages(work_id)
    work["panels"] = database.list_panels(work_id)
    work["evaluations"] = database.list_evaluations(work_id)
    return work


@app.post("/api/works/{work_id}/images/generate")
def generate_panel_images(work_id: str, seed: int = 2026):
    work = database.get_work(work_id)
    if not work or not work.get("scenario_json"):
        raise HTTPException(status_code=404, detail="Work or scenario not found")
    job = database.create_job(work_id, "image")
    script_path = Path(__file__).with_name("image_generate.py")
    python_path = Path("/Users/an/workspace/ComfyUI/.venv/bin/python")
    output_dir = OUTPUT_DIR / "works" / work_id

    def run_generation():
        database.update_job(job["id"], "running", 10)
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                suffix=".json",
                encoding="utf-8",
                delete=False,
            ) as work_file:
                json.dump(work, work_file, ensure_ascii=False)
                work_path = work_file.name

            result = subprocess.run(
                [
                    str(python_path),
                    str(script_path),
                    "--work-json",
                    work_path,
                    "--output-dir",
                    str(output_dir),
                    "--seed",
                    str(seed),
                ],
                capture_output=True,
                text=True,
                timeout=900,
            )
            if result.returncode != 0:
                error = result.stderr.strip() or result.stdout.strip()
                raise RuntimeError(error[-4000:])

            generated = json.loads(result.stdout.strip().splitlines()[-1])
            for panel in generated:
                database.save_panel(
                    work_id,
                    panel["panel_no"],
                    panel["prompt"],
                    panel["seed"],
                    panel["image_path"],
                )
                database.update_job(
                    job["id"],
                    "running",
                    10 + int(panel["panel_no"] * 80 / len(generated)),
                )
            database.update_job(job["id"], "done", 100)
        except Exception as error:
            database.update_job(job["id"], "failed", 100, str(error))
        finally:
            try:
                Path(work_path).unlink()
            except (NameError, FileNotFoundError):
                pass

    job_queue.submit(run_generation)
    return {"work": work, "job": job}


@app.get("/api/works/{work_id}/panels/{panel_no}/image")
def get_panel_image(work_id: str, panel_no: int):
    with database.connect() as connection:
        row = connection.execute(
            "SELECT * FROM panels WHERE work_id = ? AND panel_no = ?",
            (work_id, panel_no),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Panel image not found")
    image_path = Path(row["image_path"])
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Panel image not found")
    return FileResponse(str(image_path), media_type="image/png")


@app.get("/api/works/{work_id}/evaluations")
def list_evaluations(work_id: str):
    work = database.get_work(work_id)
    if not work:
        raise HTTPException(status_code=404, detail="Work not found")
    return {"evaluations": database.list_evaluations(work_id)}


@app.post("/api/works/{work_id}/evaluate")
def evaluate_and_repair(work_id: str, request: EvaluationRequest):
    work = database.get_work(work_id)
    if not work or not work.get("scenario_json"):
        raise HTTPException(status_code=404, detail="Work or scenario not found")

    page = database.get_page(work_id, 1)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")

    job = database.create_job(work_id, "evaluate")
    script_path = Path(__file__).with_name("image_generate.py")
    python_path = Path("/Users/an/workspace/ComfyUI/.venv/bin/python")
    vlm_model = os.getenv("VLM_MODEL", "qwen2.5vl:7b")

    def run_evaluation():
        database.update_job(job["id"], "running", 5)
        best_evaluation = None
        best_total = -1

        for attempt in range(1, max(1, request.max_attempts) + 1):
            database.update_job(
                job["id"],
                "running",
                10 + int((attempt - 1) * 70 / max(1, request.max_attempts)),
            )
            page_image = Path(page["image_path"])
            result, error = evaluate_page(
                page_image,
                OLLAMA_URL,
                vlm_model,
            )
            if error:
                database.save_evaluation(
                    work_id,
                    attempt,
                    {
                        "顔の一貫性": 0,
                        "手・体の崩れ": 0,
                        "吹き出しの被り": 0,
                        "読み順": 0,
                        "話のつながり": 0,
                    },
                    False,
                    error,
                )
                database.update_job(job["id"], "failed", 100, error)
                return

            scores = result["scores"]
            passed = all(
                scores[key] >= int(request.thresholds.get(key, threshold))
                for key, threshold in [
                    ("顔の一貫性", 70),
                    ("手・体の崩れ", 70),
                    ("吹き出しの被り", 80),
                    ("読み順", 90),
                    ("話のつながり", 60),
                ]
            )
            evaluation = database.save_evaluation(
                work_id,
                attempt,
                scores,
                passed,
                result["detail"],
            )
            total = sum(scores.values())
            if total > best_total:
                best_total = total
                best_evaluation = evaluation

            if passed:
                database.update_job(job["id"], "done", 100)
                return

            if attempt >= request.max_attempts:
                break

            try:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    suffix=".json",
                    encoding="utf-8",
                    delete=False,
                ) as work_file:
                    json.dump(work, work_file, ensure_ascii=False)
                    work_path = work_file.name

                output_dir = OUTPUT_DIR / "works" / work_id
                repaired = subprocess.run(
                    [
                        str(python_path),
                        str(script_path),
                        "--work-json",
                        work_path,
                        "--output-dir",
                        str(output_dir),
                        "--seed",
                        str(3000 + attempt * 100),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=900,
                )
                if repaired.returncode != 0:
                    raise RuntimeError(
                        repaired.stderr.strip() or repaired.stdout.strip()
                    )
                generated = json.loads(repaired.stdout.strip().splitlines()[-1])
                for panel in generated:
                    database.save_panel(
                        work_id,
                        panel["panel_no"],
                        panel["prompt"],
                        panel["seed"],
                        panel["image_path"],
                    )

                render_generated_page(
                    work["scenario_json"],
                    page["template_id"],
                    database.list_panels(work_id),
                    page_image,
                )
                database.save_page(
                    work_id,
                    1,
                    page["template_id"],
                    str(page_image),
                )
            except Exception as error:
                database.update_job(job["id"], "failed", 100, str(error))
                return
            finally:
                try:
                    Path(work_path).unlink()
                except (NameError, FileNotFoundError):
                    pass

        database.update_job(
            job["id"],
            "done",
            100,
            "基準未達。最良版を採用しました。",
        )

    job_queue.submit(run_evaluation)
    return {"job": job, "max_attempts": request.max_attempts}


@app.get("/api/layout/templates")
def layout_templates():
    return {
        "templates": [
            {"id": template_id, "panel_count": len(frames)}
            for template_id, frames in TEMPLATES.items()
        ]
    }


@app.post("/api/works/{work_id}/layout")
def create_layout(work_id: str, request: LayoutRequest):
    work = database.get_work(work_id)
    if not work or not work.get("scenario_json"):
        raise HTTPException(status_code=404, detail="Work or scenario not found")

    scenario = work["scenario_json"]
    pages = scenario.get("pages", [])
    page_index = max(0, request.page_no - 1)
    if page_index >= len(pages):
        raise HTTPException(status_code=404, detail="Page not found")

    page_scenario = {"title": scenario["title"], "pages": [pages[page_index]]}
    panels = pages[page_index].get("panels", [])
    template_id = choose_template(len(panels), request.template_id)
    image_path = OUTPUT_DIR / "{}-page-{}.png".format(work_id, request.page_no)
    panel_images = database.list_panels(work_id)
    if panel_images:
        render_generated_page(page_scenario, template_id, panel_images, image_path)
    else:
        render_placeholder_page(page_scenario, template_id, image_path)
    page = database.save_page(
        work_id,
        request.page_no,
        template_id,
        str(image_path),
    )
    return {"template_id": template_id, "page": page}


@app.get("/api/works/{work_id}/pages/{page_no}/image")
def get_layout_image(work_id: str, page_no: int):
    page = database.get_page(work_id, page_no)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    image_path = Path(page["image_path"])
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Page image not found")
    return FileResponse(str(image_path), media_type="image/png")


@app.put("/api/works/{work_id}/scenario")
def update_scenario(work_id: str, update: WorkUpdate):
    work = database.get_work(work_id)
    if not work:
        raise HTTPException(status_code=404, detail="Work not found")
    database.update_work_scenario(work_id, update.scenario.dict())
    return database.get_work(work_id)


@app.delete("/api/works/{work_id}")
def delete_work(work_id: str):
    if not database.delete_work(work_id):
        raise HTTPException(status_code=404, detail="Work not found")
    return {"deleted": True}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    job = database.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.get("/api/jobs/{job_id}/events")
def job_events(job_id: str):
    def stream():
        import time

        while True:
            job = database.get_job(job_id)
            if not job:
                yield "event: error\ndata: {\"detail\":\"Job not found\"}\n\n"
                break
            yield "event: progress\ndata: {}\n\n".format(
                __import__("json").dumps(job, ensure_ascii=False)
            )
            if job["status"] in ("done", "failed"):
                break
            time.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream")
