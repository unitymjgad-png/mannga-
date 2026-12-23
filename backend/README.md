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
- `GET /api/works/{work_id}/pages/{page_no}/download`
- `POST /api/works/{work_id}/images/generate`
- `POST /api/works/{work_id}/panels/{panel_no}/generate`
- `GET /api/works/{work_id}/panels/{panel_no}/image`
- `GET /api/works/{work_id}/evaluations`
- `POST /api/works/{work_id}/evaluate`
- `POST /api/dataset/export`
- `GET /api/dataset/download`

新規シナリオは5〜7コマで生成します。ページ座標は `app/layout_templates.json` にあり、日本漫画の右から左の読み順に配置します。`large` / `breakout` の前景切り抜きにはCPU版rembgを使います。初回はモデル取得が発生する場合があり、切り抜きは画像生成パイプラインを終了した後に行うためGPUメモリを共有しません。

セリフは縦書きで、`normal` / `shout` / `thought` / `whisper` / `monologue` の吹き出しを描画します。MediaPipeで検出した顔位置は通常吹き出しの配置としっぽの方向決定に使います。
依存関係は、他のPythonプロジェクトと分離するため `.venv` にインストールしてください。
