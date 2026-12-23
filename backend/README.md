# Phase 1 backend

## Setup

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
OLLAMA_MODEL=qwen2.5:7b .venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

## API

- `GET /api/health`
- `POST /api/scenario/generate`
- `POST /api/scenario/{work_id}/retry`
- `GET /api/works`
- `GET /api/works/{work_id}`
- `PUT /api/works/{work_id}/scenario`
- `DELETE /api/works/{work_id}`
- `GET /api/jobs/{job_id}`
- `GET /api/jobs/{job_id}/events` (SSE)
- `GET /api/layout/templates`
- `POST /api/works/{work_id}/layout`
- `GET /api/works/{work_id}/pages/{page_no}/image`
- `POST /api/works/{work_id}/images/generate`
- `POST /api/works/{work_id}/panels/{panel_no}/generate`
- `GET /api/works/{work_id}/panels/{panel_no}/image`
- `GET /api/works/{work_id}/evaluations`
- `POST /api/works/{work_id}/evaluate`
- `POST /api/dataset/export`
- `GET /api/dataset/download`

画像をページへ合成するときはMediaPipeで顔位置を検出し、顔との重なりが少ない位置へ吹き出しを配置します。
依存関係は、他のPythonプロジェクトと分離するため `.venv` にインストールしてください。
