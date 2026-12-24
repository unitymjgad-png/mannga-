# Phase 1 backend

## Setup

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
OLLAMA_MODEL=qwen3:14b .venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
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
- `POST /api/works/{work_id}/dialogue/rewrite` (optional JSON body: `{"panel_no": 1}`)
- `GET /api/works/{work_id}/panels/{panel_no}/image`
- `GET /api/works/{work_id}/evaluations`
- `POST /api/works/{work_id}/evaluate`
- `POST /api/dataset/export`
- `GET /api/dataset/download`

既定の文章モデルは `qwen3:14b`（`OLLAMA_MODEL` で変更可能）、VLMは `qwen2.5vl:7b`（`VLM_MODEL` で変更可能）です。新規シナリオは5〜7コマで、確定セリフではなく `draft_dialogue` を生成します。画像生成後にIllustrious XLプロセスを終了してから、Qwen2.5-VLがコマ画像とYOLOv8アニメ顔座標を見て `dialogue` を清書し、ページを合成します。手動編集されたコマは `dialogue_manual` で保護されます。
Ollama呼び出しは工程後にモデルをアンロードします。Illustrious XL画像生成は別プロセスで実行し、完了時にPython/MPSのメモリを解放します。ページ座標は `app/layout_templates.json` にあり、日本漫画の右から左の読み順に配置します。`large` / `breakout` の前景切り抜きにはCPU版rembgを使います。

セリフは縦書きで、`normal` / `shout` / `thought` / `whisper` / `monologue` の吹き出しを描画します。YOLOv8アニメ顔検出で検出した顔位置は通常吹き出しの配置としっぽの方向決定に使います。
依存関係は、他のPythonプロジェクトと分離するため `.venv` にインストールしてください。
