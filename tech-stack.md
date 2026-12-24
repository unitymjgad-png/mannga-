# 技術スタック

## 全体構成

```text
ブラウザ（HTML / CSS / JavaScript）
  │ HTTP / SSE（進捗）
FastAPI（Python）── ジョブキュー（直列実行）
  ├─ Ollama API ── Qwen3 14B（仮シナリオ）／ Qwen2.5-VL 7B（セリフ清書・評価）
  ├─ Diffusers ── Illustrious XL＋任意LoRA（コマ画像生成）
  ├─ Pillow / YOLOv8アニメ顔検出 ── コマ割り合成、吹き出し・オノマトペ後載せ
  └─ SQLite ── 作品、生成履歴、採点ログ
```

## 選定

### フロントエンド：HTML + CSS + JavaScript

- ローカル単独実行が前提で、SSR・SEO・配信最適化は不要。Next.jsの利点が活きない
- FastAPIのStaticFilesで配信し、Node.jsのビルド工程なしでローカル利用できる
- UI部品は自前CSSとJavaScriptで足りる規模

### バックエンド：Python + FastAPI

- モデル実行・画像処理・既存コード（PDF変換、検証スクリプト）が全部Python
- Ollama / ComfyUI へのHTTP連携、Pillow描画、YOLOv8アニメ顔検出をそのまま使える
- 型ヒント＋Pydanticで、シナリオJSONのスキーマ検証を型として書ける
- 進捗通知はSSE（Server-Sent Events）で十分。WebSocketは不要

### ジョブキュー：自前の直列キュー（初期）

- 生成は数十秒〜数分単位の非同期処理。HTTPリクエストを塞がない
- 32GB制約のため、重いモデルを使うジョブは同時に1つだけ実行する
- 初期はプロセス内キュー（asyncio.Queue）で足りる。Redis / Celeryは過剰
- ジョブ状態はSQLiteに記録し、再起動後も履歴が残る

### LLM / VLM実行：Ollama

- Qwen系LLM（シナリオ）とQwen2.5-VL（評価）を同一基盤で切り替えられる
- モデルのロード・アンロードをOllama側が管理し、載せ替えが楽
- PDF→シナリオ変換コードもOllama前提で作ってあり、接続方式を統一できる
- Adaptionで学習したWeightsも、GGUF化すればOllamaに載せられる想定

### 画像生成：Diffusers + Illustrious XL

- Illustrious XLを別プロセスで実行し、任意のLoRAとseedを適用する
- Ollamaの翻訳/清書工程とは順番に実行し、Illustrious XLの終了時にMPSメモリを解放する
- ComfyUIサーバーは使わず、既存のComfyUI Python環境からDiffusersスクリプトを起動する

### 画像処理：Pillow + YOLOv8アニメ顔検出

- コマ割り合成、吹き出し描画、縦書き文字入れ、オノマトペ描画はPillow
- 吹き出しが顔に被らないよう、YOLOv8アニメ顔検出 Face Detection（数MB、CPU動作）で顔位置を取る
- フォントは漫画用フォントをローカルに置く（配布しないのでライセンス確認は個人利用範囲）

### DB：SQLite

- 単一ユーザー・ローカル実行。サーバ型DBは不要
- 作品、ジョブ、採点ログの記録と履歴表示に十分
- ファイル1つでバックアップできる

## メモリ配分（32GB）

同時実行を諦め、工程ごとにモデルを載せ替える。

| 工程 | モデル | 目安 |
|---|---|---|
| シナリオ生成 | Qwen3 14B（`OLLAMA_MODEL`で変更可） | モデル量子化/設定に依存 |
| 画像生成 | Illustrious XL（＋任意LoRA） | モデル設定に依存 |
| セリフ清書・再構成評価 | Qwen2.5-VL 7B（`VLM_MODEL`で変更可） | モデル量子化/設定に依存 |
| 後載せ・コマ割り | YOLOv8アニメ顔検出＋Pillow | 1GB未満 |

- 32B級LLM（約20GB）は画像生成と同時実行が厳しいため使わない
- ジョブ実行順序：上位構成 → シナリオ生成 → 編集確認 → Illustrious XL画像生成 → VLMセリフ清書 → 後載せ → VLM採点 → （修正なら該当コマだけ再生成）
- Ollama呼び出し後にモデルをアンロードし、Illustrious XLは別プロセス終了後に解放する

## ディレクトリ構成（案）

```text
local-manga-maker/
  frontend/          # HTML + CSS + JavaScript
  backend/
    app/
      main.py        # FastAPIエントリ
      jobs.py        # 直列ジョブキュー
      scenario.py    # Ollama連携、JSON検証・修復
      layout.py      # コマ割りテンプレート、合成
      lettering.py   # 吹き出し・オノマトペ後載せ
      dialogue.py    # Qwen2.5-VLによる画像ベースのセリフ清書
      evaluate.py    # Qwen2.5-VL採点、修正ループ
      db.py          # SQLite
    data/
      onomatopoeia.csv
      templates/     # コマ割りテンプレート定義
  output/            # 生成した漫画画像、ログ
```

## 開発環境

- Python 3.11以上、Node.js 20以上
- Ollama（既定モデル `qwen3:14b` と `qwen2.5vl:7b` をpull済みであること）
- Illustrious XLモデルと、Diffusers実行用Python環境
- 起動は2コマンド（backend: uvicorn、frontend: npm run dev）。慣れたら起動スクリプトにまとめる
