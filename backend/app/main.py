import base64
import io
import os
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, Optional
import requests

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .db import Database
from .jobs import SerialJobQueue
from .models import (
    CharacterConceptRequest,
    FaceSwapDetectRequest,
    FaceSwapFacesUpdate,
    FaceSwapRequest,
    DialogueRewriteRequest,
    LayoutRequest,
    LetteringUpdate,
    ScenarioInput,
    SettingsConfig,
    WorkUpdate,
)
from .models import EvaluationRequest
from .scenario import (
    build_prompt,
    generate_character_concepts,
    generate_scenario,
    generate_story_text,
)
from .dialogue import rewrite_dialogue
from .layout import (
    PROPOSAL_LABELS,
    TEMPLATES,
    choose_template,
    layout_proposals,
    recommended_proposal,
    render_generated_page,
    render_placeholder_page,
)
from .evaluate import (
    evaluate_page,
    geometry_audits_for_panels,
    merge_geometry_audits,
    panels_to_regenerate,
)
from .backup import create_backup_zip
from .dataset import export_adaption_csv
from .quality import check_scenario_quality, quality_score
from .director import director_plan
from .integrations import check_image_backend, check_ollama
from . import face_swap as face_swap_module


ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
DATABASE_PATH = DATA_DIR / "manga.db"
OUTPUT_DIR = ROOT / "output"
SETTINGS_PATH = DATA_DIR / "settings.json"

DEFAULT_SETTINGS = SettingsConfig(
    ollama_url=os.getenv("OLLAMA_URL", "http://127.0.0.1:11434"),
    llm_model=os.getenv("OLLAMA_MODEL", "qwen3:14b"),
    vlm_model=os.getenv("VLM_MODEL", "qwen2.5vl:7b"),
    image_model=os.getenv(
        "MANGA_IMAGE_MODEL",
        "/Users/an/workspace/ComfyUI/models/checkpoints/illustriousXL_v01.safetensors",
    ),
    face_model=os.getenv(
        "MANGA_FACE_MODEL",
        "/Users/an/workspace/models/yolov8x6_animeface.pt",
    ),
)


def load_settings() -> SettingsConfig:
    if not SETTINGS_PATH.exists():
        return DEFAULT_SETTINGS
    try:
        stored = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        if not isinstance(stored, dict):
            return DEFAULT_SETTINGS
        return SettingsConfig(**{**DEFAULT_SETTINGS.dict(), **stored})
    except (json.JSONDecodeError, OSError, ValueError):
        return DEFAULT_SETTINGS


RUNTIME_SETTINGS = load_settings()
OLLAMA_URL = RUNTIME_SETTINGS.ollama_url
OLLAMA_MODEL = RUNTIME_SETTINGS.llm_model


def _apply_settings_env(settings: SettingsConfig) -> None:
    """設定を環境変数へ反映する唯一の場所。

    image_generate.py / lettering.py は subprocess や遅延importで
    環境変数を読むため、伝播はここに一元化する。
    """
    os.environ["OLLAMA_URL"] = settings.ollama_url.rstrip("/")
    os.environ["OLLAMA_MODEL"] = settings.llm_model
    os.environ["VLM_MODEL"] = settings.vlm_model
    os.environ["MANGA_IMAGE_MODEL"] = settings.image_model
    os.environ["MANGA_FACE_MODEL"] = settings.face_model
    os.environ["MANGA_FACE_CONFIDENCE"] = str(settings.face_confidence)


_apply_settings_env(RUNTIME_SETTINGS)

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

def repair_timeout_seconds(panel_count: int) -> int:
    """修正再生成のタイムアウト。候補選択（最大6枚/コマ）では
    5コマで15分を超え、固定900秒で失敗した（実機）。コマ数に
    比例させ、通常生成と同じ上限21600秒で頭打ちにする。"""
    return min(21600, max(900, 1200 * max(1, panel_count)))


FRONTEND_DIR = ROOT / "frontend"


@app.get("/favicon.ico", include_in_schema=False)
@app.get("/apple-touch-icon.png", include_in_schema=False)
@app.get("/apple-touch-icon-precomposed.png", include_in_schema=False)
def browser_touch_icon():
    favicon_path = FRONTEND_DIR / "favicon.svg"
    if favicon_path.exists():
        return FileResponse(favicon_path, media_type="image/svg+xml")
    return Response(status_code=204)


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


@app.get("/api/settings")
def get_settings():
    return RUNTIME_SETTINGS.dict()


@app.get("/api/integrations/status")
def integration_status():
    """Report configured local model availability without loading model weights."""
    ollama = check_ollama(
        RUNTIME_SETTINGS.ollama_url,
        [RUNTIME_SETTINGS.llm_model, RUNTIME_SETTINGS.vlm_model],
    )
    image = check_image_backend(
        RUNTIME_SETTINGS.image_model,
        os.getenv("MANGA_LORA_PATH", ""),
        os.getenv("MANGA_LORA_WEIGHT", "0"),
        environ=os.environ,
    )
    return {
        "ollama": ollama,
        "image_generation": image,
        "configured_models": {
            "llm": RUNTIME_SETTINGS.llm_model,
            "vlm": RUNTIME_SETTINGS.vlm_model,
        },
    }


@app.put("/api/settings")
def update_settings(request: SettingsConfig):
    global RUNTIME_SETTINGS, OLLAMA_URL, OLLAMA_MODEL
    threshold_keys = [
        "顔の一貫性",
        "手・体の崩れ",
        "吹き出しの被り",
        "読み順",
        "話のつながり",
    ]
    normalized_thresholds = {}
    for key in threshold_keys:
        value = request.thresholds.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100:
            raise HTTPException(status_code=422, detail=f"{key}は0〜100の整数で指定してください")
        normalized_thresholds[key] = value

    RUNTIME_SETTINGS = request.copy(update={"thresholds": normalized_thresholds})
    OLLAMA_URL = RUNTIME_SETTINGS.ollama_url.rstrip("/")
    OLLAMA_MODEL = RUNTIME_SETTINGS.llm_model
    _apply_settings_env(RUNTIME_SETTINGS)

    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(
        json.dumps(RUNTIME_SETTINGS.dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return RUNTIME_SETTINGS.dict()


@app.post("/api/characters/generate")
def create_character_concepts(request: CharacterConceptRequest):
    characters, error = generate_character_concepts(
        request,
        OLLAMA_URL,
        OLLAMA_MODEL,
    )
    if error:
        raise HTTPException(status_code=502, detail=error)
    return {"characters": characters}


@app.post("/api/scenario/generate")
def create_scenario(input_data: ScenarioInput):
    prompt = build_prompt(input_data.dict())
    work = database.create_work(prompt, input_data.dict())
    job = database.create_job(work["id"], "scenario")

    def run_generation():
        database.update_job(job["id"], "running", 10)
        page_count = max(1, min(24, input_data.page_count))
        story_text, error = generate_story_text(
            prompt,
            OLLAMA_URL,
            OLLAMA_MODEL,
            page_count=page_count,
        )
        if not error:
            database.update_job(job["id"], "running", 45)
            scenario, error = generate_scenario(
                prompt,
                OLLAMA_URL,
                OLLAMA_MODEL,
                story_text=story_text,
                page_count=page_count,
            )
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
        page_count = 1
        try:
            page_count = max(1, min(24, int(str(work.get("format", "1-page")).split("-", 1)[0])))
        except (TypeError, ValueError):
            page_count = 1
        story_text, error = generate_story_text(
            work["prompt"],
            OLLAMA_URL,
            OLLAMA_MODEL,
            page_count=page_count,
        )
        if not error:
            database.update_job(job["id"], "running", 45)
            scenario, error = generate_scenario(
                work["prompt"],
                OLLAMA_URL,
                OLLAMA_MODEL,
                story_text=story_text,
                page_count=page_count,
            )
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


@app.post("/api/backup/export")
def export_backup():
    """作品DBと生成画像を一括バックアップzipにまとめる。"""
    output_path = DATA_DIR / "manga-backup.zip"
    try:
        return create_backup_zip(DATABASE_PATH, OUTPUT_DIR, output_path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Database not found")


@app.get("/api/backup/download")
def download_backup():
    output_path = DATA_DIR / "manga-backup.zip"
    if not output_path.exists():
        raise HTTPException(status_code=404, detail="Backup not exported")
    return FileResponse(
        str(output_path),
        media_type="application/zip",
        filename="manga-backup.zip",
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


@app.get("/api/works/{work_id}/quality")
def work_quality(work_id: str):
    """編集AI的チェック: セリフ不足・説明文オノマトペ・重複などを警告する。"""
    work = database.get_work(work_id)
    if not work or not work.get("scenario_json"):
        raise HTTPException(status_code=404, detail="Work or scenario not found")
    scenario = work["scenario_json"]
    return {
        "score": quality_score(scenario),
        "warnings": check_scenario_quality(scenario),
    }

@app.get("/api/works/{work_id}/audit")
def work_audit(work_id: str):
    """生成前audit: 画像生成前に直せる問題（キャラ設計不足など）を出す。"""
    from .audit import audit_scenario
    work = database.get_work(work_id)
    if not work or not work.get("scenario_json"):
        raise HTTPException(status_code=404, detail="Work or scenario not found")
    return audit_scenario(work["scenario_json"])


@app.post("/api/works/{work_id}/reference-images/generate")
def generate_reference_images(work_id: str, seed: int = 2026):
    """設定画（IP-Adapter参照画像）をキャラごとに生成するジョブ。"""
    work = database.get_work(work_id)
    if not work or not work.get("scenario_json"):
        raise HTTPException(status_code=404, detail="Work or scenario not found")
    designs = work["scenario_json"].get("character_designs") or []
    if not designs:
        # 画像生成前はcharacter_designsが空のことがある。キャラ案から補完する。
        import re as _re
        designs = []
        for character in work.get("characters_json") or []:
            name = _re.sub(r"（.*?）|\(.*?\)", "",
                           str(character.get("name", ""))).strip()
            if not name:
                continue
            design_text = ", ".join(
                str(character.get(key, "")).strip()
                for key in ("hairstyle", "clothing", "visual_design")
                if str(character.get(key, "")).strip()
            )
            designs.append({"name": name, "design": design_text,
                            "must_keep": design_text, "provisional": True})
        if designs:
            work["scenario_json"]["character_designs"] = designs
            database.update_work_scenario(work_id, work["scenario_json"])
    if not designs:
        raise HTTPException(status_code=422, detail="character_designsがありません")
    job = database.create_job(work_id, "reference")

    def run_generation():
        database.update_job(job["id"], "running", 10)
        script_path = Path(__file__).with_name("image_generate.py")
        python_path = Path(os.getenv("MANGA_IMAGE_PYTHON", sys.executable))
        output_dir = OUTPUT_DIR / "works" / work_id
        output_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", encoding="utf-8", delete=False
        ) as work_file:
            json.dump(work, work_file, ensure_ascii=False)
            work_path = work_file.name
        try:
            completed = subprocess.run(
                [str(python_path), str(script_path), "--work-json", work_path,
                 "--output-dir", str(output_dir), "--seed", str(seed),
                 "--reference-only"],
                capture_output=True, text=True, timeout=1800,
            )
            if completed.returncode != 0:
                database.update_job(
                    job["id"], "failed", 100,
                    (completed.stderr or completed.stdout)[-500:])
                return
            result = json.loads(completed.stdout.strip().splitlines()[-1])
            references = {
                item["name"]: item["reference_image"]
                for item in result.get("references", [])
            }
            scenario = work["scenario_json"]
            for design in scenario.get("character_designs") or []:
                if design.get("name") in references:
                    design["reference_image"] = references[design["name"]]
            database.update_work_scenario(work_id, scenario)
            database.update_job(job["id"], "done", 100)
        except Exception as error:  # ジョブ失敗として記録し、アプリは止めない
            database.update_job(job["id"], "failed", 100, str(error)[-500:])

    job_queue.submit(run_generation)
    return {"work": work, "job": job}


@app.get("/api/director/plan")
def get_director_plan(synopsis: str = "", page_count: int = 1):
    """上位漫画AI: ページ配分・見せ場・めくりフックの構成計画を返す。"""
    return director_plan(synopsis, page_count)


@app.post("/api/works/{work_id}/images/generate")
def generate_panel_images(work_id: str, seed: int = 2026, stage: str = "final"):
    if stage not in {"rough", "draft", "line", "final"}:
        raise HTTPException(status_code=422, detail="stageはrough/draft/line/finalにしてください")
    work = database.get_work(work_id)
    if not work or not work.get("scenario_json"):
        raise HTTPException(status_code=404, detail="Work or scenario not found")
    job = database.create_job(work_id, "image")
    _queue_panel_image_generation(work, job, seed, stage=stage)
    return {"work": work, "job": job}


@app.post("/api/works/{work_id}/panels/{panel_no}/generate")
def regenerate_panel_image(work_id: str, panel_no: int, seed: int = 2026):
    work = database.get_work(work_id)
    if not work or not work.get("scenario_json"):
        raise HTTPException(status_code=404, detail="Work or scenario not found")
    pages = work["scenario_json"].get("pages", [])
    panels = [panel for page in pages for panel in page.get("panels", [])]
    if panel_no < 1 or panel_no > len(panels):
        raise HTTPException(status_code=404, detail="Panel not found")
    # 再生成で同じseedだと同じ絵が返る。既存コマのseedからずらす。
    existing = [p for p in database.list_panels(work_id)
                if p.get("panel_no") == panel_no]
    if existing and existing[0].get("seed") is not None:
        seed = int(existing[0]["seed"]) + 1000 - (panel_no - 1)
    job = database.create_job(work_id, "image")
    _queue_panel_image_generation(work, job, seed, panel_no)
    return {"work": work, "job": job}


@app.post("/api/works/{work_id}/dialogue/rewrite")
def rewrite_work_dialogue(
    work_id: str,
    request: DialogueRewriteRequest,
):
    work = database.get_work(work_id)
    if not work or not work.get("scenario_json"):
        raise HTTPException(status_code=404, detail="Work or scenario not found")
    pages = work["scenario_json"].get("pages", [])
    page_index = request.page_no - 1
    if page_index < 0 or page_index >= len(pages):
        raise HTTPException(status_code=404, detail="Page not found")
    panels = pages[page_index].get("panels", [])
    page_offset = sum(
        len(page.get("panels", []))
        for page in pages[:page_index]
    )
    if request.panel_no is not None and not 1 <= request.panel_no <= len(panels):
        raise HTTPException(status_code=404, detail="Panel not found")

    job = database.create_job(work_id, "dialogue")
    selected = (
        [page_offset + request.panel_no]
        if request.panel_no is not None
        else list(range(page_offset + 1, page_offset + len(panels) + 1))
    )

    def run_rewrite():
        database.update_job(job["id"], "running", 10)
        try:
            scenario, _, dialogue_skipped = rewrite_dialogue(
                work["scenario_json"],
                list(database.list_panels(work_id)),
                OLLAMA_URL,
                os.getenv("VLM_MODEL", "qwen2.5vl:7b"),
                selected,
            )
            database.update_work_scenario(work_id, scenario)
            _render_saved_work_page(work_id, scenario, request.page_no)
            note = (
                "清書できなかったコマ{}は仮セリフのままです".format(dialogue_skipped)
                if dialogue_skipped else None
            )
            database.update_job(job["id"], "done", 100, note)
        except Exception as error:
            database.update_job(job["id"], "failed", 100, str(error))

    job_queue.submit(run_rewrite)
    return {"job": job}


def _queue_panel_image_generation(
    work: dict,
    job: dict,
    seed: int,
    panel_no: Optional[int] = None,
    stage: str = "final",
) -> None:
    work_id = work["id"]
    script_path = Path(__file__).with_name("image_generate.py")
    python_path = Path(os.getenv("MANGA_IMAGE_PYTHON", sys.executable))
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

            command = [
                str(python_path),
                str(script_path),
                "--work-json",
                work_path,
                "--output-dir",
                str(output_dir),
                "--seed",
                str(seed),
                "--stage",
                stage,
            ]
            if panel_no is not None:
                command.extend(["--panel-no", str(panel_no)])

            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=21600,
            )
            if result.returncode != 0:
                error = result.stderr.strip() or result.stdout.strip()
                raise RuntimeError(error[-4000:])

            generation_result = json.loads(result.stdout.strip().splitlines()[-1])
            if not isinstance(generation_result, dict):
                raise RuntimeError("画像生成結果のJSON形式が正しくありません")
            generated = generation_result.get("panels")
            if not isinstance(generated, list):
                raise RuntimeError("画像生成結果にpanelsがありません")
            total_panels = 1 if panel_no is not None else len(generated)
            for completed, panel in enumerate(generated, start=1):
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
                    10 + int(completed * 80 / total_panels),
                )
            scenario = work["scenario_json"]
            character_designs = generation_result.get("character_designs", [])
            if character_designs:
                scenario["character_designs"] = character_designs
            dialogue_note = None
            if stage == "final":
                try:
                    scenario, _, dialogue_skipped = rewrite_dialogue(
                        scenario,
                        list(database.list_panels(work_id)),
                        OLLAMA_URL,
                        os.getenv("VLM_MODEL", "qwen2.5vl:7b"),
                        [panel["panel_no"] for panel in generated],
                    )
                    if dialogue_skipped:
                        dialogue_note = (
                            "セリフ清書できなかったコマ{}は仮セリフのままです"
                            .format(dialogue_skipped)
                        )
                except Exception as error:
                    # コマ画像は保存済み。清書失敗で生成ジョブ全体を
                    # 失敗表示にせず、仮セリフでページ合成まで進める。
                    dialogue_note = "セリフ清書に失敗し仮セリフのままです: {}".format(error)
                database.update_work_scenario(work_id, scenario)
            database.update_job(job["id"], "running", 95)
            page_numbers = (
                range(1, len(scenario["pages"]) + 1)
                if panel_no is None
                else [
                    page_no
                    for page_no, page in enumerate(scenario["pages"], start=1)
                    if sum(
                        len(item.get("panels", []))
                        for item in scenario["pages"][:page_no - 1]
                    ) < panel_no <= sum(
                        len(item.get("panels", []))
                        for item in scenario["pages"][:page_no]
                    )
                ]
            )
            for page_no in page_numbers:
                _render_saved_work_page(work_id, scenario, page_no)
            database.update_job(job["id"], "done", 100, dialogue_note)
        except Exception as error:
            database.update_job(job["id"], "failed", 100, str(error))
        finally:
            try:
                Path(work_path).unlink()
            except (NameError, FileNotFoundError):
                pass

    job_queue.submit(run_generation)


def _render_saved_work_page(
    work_id: str,
    scenario: dict,
    page_no: int = 1,
) -> dict:
    pages = scenario.get("pages", [])
    page_index = page_no - 1
    if page_index < 0 or page_index >= len(pages):
        raise ValueError("Page number is outside the scenario")
    page = database.get_page(work_id, page_no)
    panels = pages[page_index].get("panels", [])
    template_id = page["template_id"] if page else choose_template(len(panels))
    image_path = (
        Path(page["image_path"])
        if page
        else OUTPUT_DIR / "{}-page-{}.png".format(work_id, page_no)
    )
    offset = sum(
        len(item.get("panels", []))
        for item in pages[:page_index]
    )
    page_images = [
        {
            **item,
            "panel_no": item["panel_no"] - offset,
        }
        for item in database.list_panels(work_id)
        if offset < item["panel_no"] <= offset + len(panels)
    ]
    render_generated_page(
        {"title": scenario.get("title", ""), "pages": [pages[page_index]]},
        template_id,
        page_images,
        image_path,
    )
    return database.save_page(work_id, page_no, template_id, str(image_path))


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

    if request.page_no > len(work["scenario_json"].get("pages", [])):
        raise HTTPException(status_code=404, detail="Page not found")
    page = database.get_page(work_id, request.page_no)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")

    job = database.create_job(work_id, "evaluate")
    script_path = Path(__file__).with_name("image_generate.py")
    python_path = Path(os.getenv("MANGA_IMAGE_PYTHON", sys.executable))
    vlm_model = os.getenv("VLM_MODEL", "qwen2.5vl:7b")

    def run_evaluation():
        database.update_job(job["id"], "running", 5)
        best_evaluation = None
        best_total = -1
        best_page_snapshot = None
        best_panel_snapshots = None
        best_scenario_snapshot = None

        for attempt in range(1, max(1, request.max_attempts) + 1):
            database.update_job(
                job["id"],
                "running",
                10 + int((attempt - 1) * 70 / max(1, request.max_attempts)),
            )
            page_image = Path(page["image_path"])
            scenario_page = work["scenario_json"]["pages"][request.page_no - 1]
            result, error = evaluate_page(
                page_image,
                OLLAMA_URL,
                vlm_model,
                {"title": work["scenario_json"].get("title", ""), "pages": [scenario_page]},
                page["template_id"],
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

            scenario_panels = scenario_page["panels"]
            panel_offset = sum(
                len(item.get("panels", []))
                for item in work["scenario_json"]["pages"][:request.page_no - 1]
            )
            panel_images = {
                panel["panel_no"] - panel_offset: panel["image_path"]
                for panel in database.list_panels(work_id)
                if panel_offset < panel["panel_no"] <= panel_offset + len(scenario_panels)
            }
            audits = geometry_audits_for_panels([
                (
                    index + 1,
                    panel_images[index + 1],
                    len(panel.get("characters") or []),
                    panel.get("composition", ""),
                )
                for index, panel in enumerate(scenario_panels)
                if index + 1 in panel_images
            ])
            result = merge_geometry_audits(result, audits)
            scores = result["scores"]
            failed_panels = [
                panel_no
                for panel_no in result["failed_panels"]
                if 1 <= panel_no <= len(scenario_panels)
            ]
            scores_passed = all(
                scores[key] >= int(request.thresholds.get(key, threshold))
                for key, threshold in [
                    ("顔の一貫性", 70),
                    ("手・体の崩れ", 70),
                    ("吹き出しの被り", 80),
                    ("読み順", 90),
                    ("話のつながり", 60),
                ]
            )
            passed = scores_passed and not failed_panels
            detail = result["detail"]
            if failed_panels:
                detail += " 不合格コマ: {}".format(
                    "、".join(map(str, failed_panels))
                )
            evaluation = database.save_evaluation(
                work_id,
                attempt,
                scores,
                passed,
                detail,
            )
            total = sum(scores.values())
            if total > best_total:
                best_total = total
                best_evaluation = evaluation
                best_page_snapshot = page_image.read_bytes()
                best_scenario_snapshot = json.loads(
                    json.dumps(work["scenario_json"], ensure_ascii=False)
                )
                panel_offset = sum(
                    len(item.get("panels", []))
                    for item in work["scenario_json"]["pages"][:request.page_no - 1]
                )
                best_panel_snapshots = [
                    (panel, Path(panel["image_path"]).read_bytes())
                    for panel in database.list_panels(work_id)
                    if panel_offset < panel["panel_no"] <= panel_offset + len(scenario_panels)
                ]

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
                local_panel_numbers = panels_to_regenerate(
                    failed_panels,
                    len(scenario_panels),
                )
                target_panel_numbers = [
                    panel_offset + panel_no
                    for panel_no in local_panel_numbers
                ]
                command = [
                    str(python_path),
                    str(script_path),
                    "--work-json",
                    work_path,
                    "--output-dir",
                    str(output_dir),
                    "--seed",
                    str(3000 + attempt * 100),
                ]
                for panel_no in target_panel_numbers:
                    command.extend(["--panel-no", str(panel_no)])
                repaired = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=repair_timeout_seconds(len(target_panel_numbers)),
                )
                if repaired.returncode != 0:
                    raise RuntimeError(
                        repaired.stderr.strip() or repaired.stdout.strip()
                    )
                repair_result = json.loads(repaired.stdout.strip().splitlines()[-1])
                if not isinstance(repair_result, dict) or not isinstance(
                    repair_result.get("panels"), list
                ):
                    raise RuntimeError("画像修正結果のJSON形式が正しくありません")
                for panel in repair_result["panels"]:
                    database.save_panel(
                        work_id,
                        panel["panel_no"],
                        panel["prompt"],
                        panel["seed"],
                        panel["image_path"],
                    )

                if repair_result.get("character_designs"):
                    work["scenario_json"]["character_designs"] = repair_result[
                        "character_designs"
                    ]
                try:
                    work["scenario_json"], _, _ = rewrite_dialogue(
                        work["scenario_json"],
                        list(database.list_panels(work_id)),
                        OLLAMA_URL,
                        vlm_model,
                        target_panel_numbers,
                    )
                except Exception:
                    # 修正コマは保存済み。清書失敗で修正全体を
                    # 失敗にせず仮セリフのまま再合成する。
                    pass
                database.update_work_scenario(work_id, work["scenario_json"])
                _render_saved_work_page(work_id, work["scenario_json"], request.page_no)
            except Exception as error:
                database.update_job(job["id"], "failed", 100, str(error))
                return
            finally:
                try:
                    Path(work_path).unlink()
                except (NameError, FileNotFoundError):
                    pass

        if (
            best_page_snapshot is not None
            and best_panel_snapshots is not None
            and best_scenario_snapshot is not None
        ):
            work["scenario_json"] = best_scenario_snapshot
            database.update_work_scenario(work_id, best_scenario_snapshot)
            for panel, image_bytes in best_panel_snapshots:
                Path(panel["image_path"]).write_bytes(image_bytes)
                database.save_panel(
                    work_id,
                    panel["panel_no"],
                    panel["prompt"],
                    panel["seed"],
                    panel["image_path"],
                )
            page_image.write_bytes(best_page_snapshot)
            database.save_page(
                work_id,
                request.page_no,
                page["template_id"],
                str(page_image),
            )
        database.update_job(
            job["id"],
            "done",
            100,
            "基準未達。最良版を採用しました。",
        )

    job_queue.submit(run_evaluation)
    return {
        "job": job,
        "max_attempts": request.max_attempts,
        "page_no": request.page_no,
    }


@app.get("/api/layout/templates")
def layout_templates():
    return {
        "templates": [
            {
                "id": template_id,
                "panel_count": len(frames),
                "frames": [
                    {
                        "x": frame.x,
                        "y": frame.y,
                        "width": frame.width,
                        "height": frame.height,
                    }
                    for frame in frames
                ],
            }
            for template_id, frames in TEMPLATES.items()
        ]
    }


@app.post("/api/works/{work_id}/layout/proposals")
def create_layout_proposals(work_id: str, request: LayoutRequest):
    """生成前にレイアウト3案（標準/セリフ優先/見せ場優先）を提示する。"""
    work = database.get_work(work_id)
    if not work or not work.get("scenario_json"):
        raise HTTPException(status_code=404, detail="Work or scenario not found")
    pages = work["scenario_json"].get("pages", [])
    page_index = max(0, request.page_no - 1)
    if page_index >= len(pages):
        raise HTTPException(status_code=404, detail="Page not found")
    panels = pages[page_index].get("panels", [])
    template_id = choose_template(len(panels), request.template_id)
    return {
        "template_id": template_id,
        "recommended": recommended_proposal(panels),
        "selected": pages[page_index].get("layout_proposal", ""),
        "proposals": layout_proposals(panels, template_id),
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
    # 案の確定: リクエスト指定 > 保存済み選択 > 推奨案。選択は作品に保存し
    # 再レイアウト・生成時のコマ枠（縦横比）でも同じ案を使う。
    proposal = request.proposal
    if proposal not in PROPOSAL_LABELS:
        proposal = pages[page_index].get("layout_proposal", "")
    if proposal not in PROPOSAL_LABELS:
        proposal = recommended_proposal(panels)
    if pages[page_index].get("layout_proposal") != proposal:
        pages[page_index]["layout_proposal"] = proposal
        database.update_work_scenario(work_id, scenario)
    image_path = OUTPUT_DIR / "{}-page-{}.png".format(work_id, request.page_no)
    panel_images = list(database.list_panels(work_id))
    if page_index > 0:
        offset = sum(
            len(page.get("panels", []))
            for page in pages[:page_index]
        )
        page_panel_count = len(panels)
        panel_images = [
            {
                **panel,
                "panel_no": panel["panel_no"] - offset,
            }
            for panel in panel_images
            if offset < panel["panel_no"] <= offset + page_panel_count
        ]
    if panel_images:
        render_generated_page(
            page_scenario, template_id, panel_images, image_path,
            proposal=proposal)
    else:
        render_placeholder_page(
            page_scenario, template_id, image_path, proposal=proposal)
    page = database.save_page(
        work_id,
        request.page_no,
        template_id,
        str(image_path),
    )
    return {"template_id": template_id, "proposal": proposal, "page": page}


@app.get("/api/works/{work_id}/pages/{page_no}/image")
def get_layout_image(work_id: str, page_no: int):
    page = database.get_page(work_id, page_no)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    image_path = Path(page["image_path"])
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Page image not found")
    return FileResponse(str(image_path), media_type="image/png")


@app.get("/api/works/{work_id}/pages/{page_no}/download")
def download_layout_image(work_id: str, page_no: int):
    page = database.get_page(work_id, page_no)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    image_path = Path(page["image_path"])
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="Page image not found")
    return FileResponse(
        str(image_path),
        media_type="image/png",
        filename="manga-page-{}.png".format(page_no),
    )



@app.put("/api/works/{work_id}/lettering")
def update_lettering(work_id: str, update: LetteringUpdate):
    """漫画編集画面の吹き出し・オノマトペ編集を保存し、ページを再レタリングする。"""
    work = database.get_work(work_id)
    if not work or not work.get("scenario_json"):
        raise HTTPException(status_code=404, detail="Work or scenario not found")
    scenario = work["scenario_json"]
    pages = scenario.get("pages", [])
    page_index = update.page_no - 1
    if page_index < 0 or page_index >= len(pages):
        raise HTTPException(status_code=404, detail="Page not found")
    panels = pages[page_index].get("panels", [])
    for panel_update in update.panels:
        if panel_update.panel_index >= len(panels):
            raise HTTPException(status_code=404, detail="Panel not found")
        panel = panels[panel_update.panel_index]
        panel["dialogue"] = [item.dict() for item in panel_update.dialogue]
        panel["dialogue_manual"] = True
        panel["sfx"] = panel_update.sfx
        panel["sfx_x"] = panel_update.sfx_x
        panel["sfx_y"] = panel_update.sfx_y
    database.update_work_scenario(work_id, scenario)
    if update.template_id:
        page = database.get_page(work_id, update.page_no)
        template_id = choose_template(len(panels), update.template_id)
        database.save_page(
            work_id,
            update.page_no,
            template_id,
            page["image_path"] if page else str(
                OUTPUT_DIR / "{}-page-{}.png".format(work_id, update.page_no)
            ),
        )
    try:
        rendered = _render_saved_work_page(work_id, scenario, update.page_no)
    except Exception:
        # コマ画像が無い場合はプレースホルダーで再レタリングする。
        page_scenario = {"title": scenario.get("title", ""), "pages": [pages[page_index]]}
        template_id = choose_template(len(panels), update.template_id)
        image_path = OUTPUT_DIR / "{}-page-{}.png".format(work_id, update.page_no)
        render_placeholder_page(page_scenario, template_id, image_path)
        rendered = database.save_page(
            work_id, update.page_no, template_id, str(image_path)
        )
    return {"work": database.get_work(work_id), "page": rendered}


@app.put("/api/works/{work_id}/scenario")
def update_scenario(work_id: str, update: WorkUpdate):
    work = database.get_work(work_id)
    if not work:
        raise HTTPException(status_code=404, detail="Work not found")
    database.update_work_scenario(work_id, update.scenario.dict())
    return database.get_work(work_id)


@app.delete("/api/works/{work_id}")
def delete_work(work_id: str):
    work = database.get_work(work_id)
    if not work:
        raise HTTPException(status_code=404, detail="Work not found")
    if any(job["status"] in ("queued", "running") for job in database.list_jobs(work_id)):
        raise HTTPException(status_code=409, detail="Cannot delete a work while a job is active")
    asset_paths = {
        row["image_path"]
        for row in [*database.list_pages(work_id), *database.list_panels(work_id)]
        if row.get("image_path")
    }
    if not database.delete_work(work_id):
        raise HTTPException(status_code=404, detail="Work not found")

    cleanup_errors = []
    output_root = OUTPUT_DIR.resolve()
    for asset_path in asset_paths:
        path = Path(asset_path)
        try:
            path.resolve().relative_to(output_root)
        except ValueError:
            cleanup_errors.append("出力フォルダー外のファイルは保護のため残しました")
            continue
        except (OSError, RuntimeError) as error:
            cleanup_errors.append("{}: {}".format(path.name, error))
            continue
        try:
            path.unlink(missing_ok=True)
        except (OSError, RuntimeError) as error:
            cleanup_errors.append("{}: {}".format(path.name, error))
    return {"deleted": True, "cleanup_errors": cleanup_errors}



# ---------------------------------------------------------- 顔変更（追加機能）
# 既存の生成フローには触れない追加段階。土台ページ（またはアップロード
# 画像）の髪色・目の色だけを差し替え、吹き出し・セリフ・構図は変えない。
# 最終目標「別イラストを入れてヒロインを変更」の第一段階として、
# 参照イラストから髪色・目の色を抽出して適用できる。

def _face_swap_dir(work_id: str) -> Path:
    path = OUTPUT_DIR / "works" / work_id / "face-swap"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _decode_image_base64(value: str):
    from PIL import Image as PILImage
    raw = value.split(",", 1)[-1] if value.startswith("data:") else value
    try:
        data = base64.b64decode(raw, validate=True)
        image = PILImage.open(io.BytesIO(data))
        image.load()
    except Exception as error:
        raise HTTPException(status_code=422,
                            detail="画像を読み取れませんでした") from error
    return image.convert("RGB")


def _face_swap_source(work_id: str, page_no: int, source_b64: str):
    """土台画像を返す。アップロードがあれば保存してそれを使う。"""
    if source_b64:
        image = _decode_image_base64(source_b64)
        path = _face_swap_dir(work_id) / f"page-{page_no}-base.png"
        image.save(path)
        return path, image
    page = database.get_page(work_id, page_no)
    if not page or not Path(page["image_path"]).exists():
        raise HTTPException(
            status_code=404,
            detail="土台ページがありません（先に漫画生成するか画像を入れてください）")
    from PIL import Image as PILImage
    return Path(page["image_path"]), PILImage.open(page["image_path"]).convert("RGB")


def _saved_face_rects(work_id: str, page_no: int) -> list:
    path = _face_swap_dir(work_id) / f"page-{page_no}-faces.json"
    if not path.exists():
        return []
    try:
        return [face_swap_module.rect_from_dict(item)
                for item in json.loads(path.read_text(encoding="utf-8"))]
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return []


def _save_face_rects(work_id: str, page_no: int, faces: list) -> None:
    path = _face_swap_dir(work_id) / f"page-{page_no}-faces.json"
    path.write_text(json.dumps([f.to_dict() for f in faces],
                               ensure_ascii=False), encoding="utf-8")


@app.post("/api/face-swap/start")
def face_swap_start():
    """入口「既存漫画の顔を変えますか」用の単独開始。空の作品を作る。"""
    work = database.create_work(
        "顔変更（追加機能）",
        {"genre": "顔変更", "synopsis": "既存漫画の顔を変更する"})
    return {"work": work}


@app.get("/api/face-swap/presets")
def face_swap_presets():
    return {"presets": {name: {"hair_color": hair, "eye_color": eyes}
                        for name, (hair, eyes)
                        in face_swap_module.PRESETS.items()}}


@app.post("/api/works/{work_id}/face-swap/detect")
def face_swap_detect(work_id: str, request: FaceSwapDetectRequest):
    if not database.get_work(work_id):
        raise HTTPException(status_code=404, detail="Work not found")
    _, image = _face_swap_source(work_id, request.page_no,
                                 request.source_image_base64)
    faces = face_swap_module.detect_faces(image)
    if faces:
        _save_face_rects(work_id, request.page_no, faces)
    return {
        "page_no": request.page_no,
        "image_size": list(image.size),
        "faces": [f.to_dict() for f in faces],
        "panels": [p.to_dict() for p in face_swap_module.detect_panels(image)],
        "note": ("顔を検出しました" if faces else
                 "顔を検出できませんでした。矩形を手動で指定してください"),
    }


@app.put("/api/works/{work_id}/face-swap/faces")
def face_swap_update_faces(work_id: str, update: FaceSwapFacesUpdate):
    if not database.get_work(work_id):
        raise HTTPException(status_code=404, detail="Work not found")
    faces = [face_swap_module.Rect(f.x0, f.y0, f.x1, f.y1, "manual")
             for f in update.faces if f.x1 > f.x0 and f.y1 > f.y0]
    _save_face_rects(work_id, update.page_no, faces)
    return {"page_no": update.page_no,
            "faces": [f.to_dict() for f in faces]}


@app.post("/api/works/{work_id}/face-swap/reference")
def face_swap_reference(work_id: str, request: FaceSwapRequest):
    """参照イラストから髪色・目の色を抽出する（ヒロイン変更の入力）。"""
    if not database.get_work(work_id):
        raise HTTPException(status_code=404, detail="Work not found")
    if not request.reference_image_base64:
        raise HTTPException(status_code=422, detail="参照イラストがありません")
    image = _decode_image_base64(request.reference_image_base64)
    return face_swap_module.extract_reference_attributes(image)


def _run_face_swap_job(work_id: str, job_id: str,
                       request: FaceSwapRequest) -> None:
    try:
        database.update_job(job_id, "running", 10)
        _, image = _face_swap_source(work_id, request.page_no,
                                     request.source_image_base64)
        faces = [face_swap_module.Rect(f.x0, f.y0, f.x1, f.y1, f.source)
                 for f in request.faces]
        if not faces:
            faces = _saved_face_rects(work_id, request.page_no)
        if not faces:
            faces = face_swap_module.detect_faces(image)
        hair_color, eye_color = request.hair_color, request.eye_color
        reference = None
        if request.reference_image_base64:
            reference = face_swap_module.extract_reference_attributes(
                _decode_image_base64(request.reference_image_base64))
            hair_color = hair_color or reference.get("hair_color") or ""
            eye_color = eye_color or reference.get("eye_color") or ""
        if request.preset:
            preset = face_swap_module.PRESETS.get(request.preset)
            if not preset:
                raise ValueError(f"unknown preset: {request.preset}")
            hair_color = hair_color or preset[0]
            eye_color = eye_color or preset[1]
        hair_color = hair_color or face_swap_module.PRESETS["blonde_red"][0]
        eye_color = eye_color or face_swap_module.PRESETS["blonde_red"][1]
        database.update_job(job_id, "running", 50)
        result = face_swap_module.apply_face_swap(
            image, faces, hair_color, eye_color,
            hair_strength=request.hair_strength,
            eye_strength=request.eye_strength)
        out_dir = _face_swap_dir(work_id)
        result_path = out_dir / f"page-{request.page_no}-result.png"
        result.image.save(result_path)
        metrics = dict(result.metrics)
        metrics["reference"] = reference
        metrics["faces_rects"] = [f.to_dict() for f in faces]
        (out_dir / f"page-{request.page_no}-result.json").write_text(
            json.dumps(metrics, ensure_ascii=False), encoding="utf-8")
        _save_face_rects(work_id, request.page_no, faces)
        database.update_job(job_id, "done", 100)
    except Exception as error:  # ジョブ失敗として記録し、アプリは止めない
        database.update_job(job_id, "failed", 0, str(error))


@app.post("/api/works/{work_id}/face-swap")
def face_swap_apply(work_id: str, request: FaceSwapRequest):
    if not database.get_work(work_id):
        raise HTTPException(status_code=404, detail="Work not found")
    job = database.create_job(work_id, "face_swap")
    job_queue.submit(
        lambda: _run_face_swap_job(work_id, job["id"], request))
    return {"job": job, "page_no": request.page_no}


@app.get("/api/works/{work_id}/face-swap/result")
def face_swap_result(work_id: str, page_no: int = 1):
    path = _face_swap_dir(work_id) / f"page-{page_no}-result.json"
    image_path = _face_swap_dir(work_id) / f"page-{page_no}-result.png"
    if not path.exists() or not image_path.exists():
        raise HTTPException(status_code=404, detail="顔変更の結果がありません")
    return {"page_no": page_no,
            "metrics": json.loads(path.read_text(encoding="utf-8")),
            "image_url": f"/api/works/{work_id}/face-swap/image?page_no={page_no}"}


@app.get("/api/works/{work_id}/face-swap/image")
def face_swap_image(work_id: str, page_no: int = 1):
    image_path = _face_swap_dir(work_id) / f"page-{page_no}-result.png"
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="顔変更の結果がありません")
    return FileResponse(str(image_path), media_type="image/png")


@app.post("/api/works/{work_id}/face-swap/apply")
def face_swap_commit(work_id: str, request: FaceSwapDetectRequest):
    """顔変更の結果を完成ページへ反映する（明示操作時のみ）。"""
    page = database.get_page(work_id, request.page_no)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    result_path = (_face_swap_dir(work_id)
                   / f"page-{request.page_no}-result.png")
    if not result_path.exists():
        raise HTTPException(status_code=404, detail="顔変更の結果がありません")
    target = Path(page["image_path"])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(result_path.read_bytes())
    saved = database.save_page(work_id, request.page_no,
                               page.get("template_id", ""), str(target))
    return {"page": saved}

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
