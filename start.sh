#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$ROOT_DIR/.venv/bin/python"
OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"
APP_URL="http://127.0.0.1:8000"

if [[ ! -x "$PYTHON" ]]; then
  echo "仮想環境がありません。先に次を実行してください:" >&2
  echo "  cd \"$ROOT_DIR\"" >&2
  echo "  python3 -m venv .venv" >&2
  echo "  .venv/bin/python -m pip install -r backend/requirements.txt" >&2
  exit 1
fi

if ! curl -fsS --max-time 2 "${OLLAMA_URL%/}/api/tags" >/dev/null 2>&1; then
  if [[ "$OLLAMA_URL" != "http://127.0.0.1:11434" ]]; then
    echo "Ollamaに接続できません: $OLLAMA_URL" >&2
    exit 1
  fi

  echo "Ollamaを起動しています..."
  if ! open -a Ollama; then
    echo "Ollamaアプリを起動できません。インストール済みか確認してください。" >&2
    exit 1
  fi

  attempt=0
  until curl -fsS --max-time 2 "${OLLAMA_URL%/}/api/tags" >/dev/null 2>&1; do
    if (( attempt >= 30 )); then
      echo "Ollamaが起動しませんでした: $OLLAMA_URL" >&2
      exit 1
    fi
    sleep 1
    attempt=$((attempt + 1))
  done
fi

echo "漫画メーカーを起動しています..."
(
  cd "$ROOT_DIR"
  OLLAMA_URL="$OLLAMA_URL" \
    OLLAMA_MODEL="${OLLAMA_MODEL:-qwen2.5:14b}" \
    VLM_MODEL="${VLM_MODEL:-qwen2.5vl:7b}" \
    "$PYTHON" -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
) &
server_pid=$!

cleanup() {
  if kill -0 "$server_pid" 2>/dev/null; then
    kill "$server_pid"
    wait "$server_pid" || true
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

attempt=0
until curl -fsS --max-time 2 "$APP_URL/api/health" >/dev/null 2>&1; do
  if ! kill -0 "$server_pid" 2>/dev/null; then
    wait "$server_pid"
    echo "バックエンドを起動できませんでした。" >&2
    exit 1
  fi
  if (( attempt >= 30 )); then
    echo "バックエンドの起動がタイムアウトしました。上のエラーを確認してください。" >&2
    exit 1
  fi
  sleep 1
  attempt=$((attempt + 1))
done

echo "起動しました: $APP_URL/app/"
open "$APP_URL/app/"
echo "停止するには、このターミナルで Control+C を押してください。"
wait "$server_pid"
