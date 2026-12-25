# UI・アーキテクチャ見直し

最終更新: 2026-12-26
前提: M6 mini（メモリ32GB）、完全ローカル、商用化・配布・公開なし。
目的変数は漫画のクオリティ。見直しは「崩れる場所を早く見つけ、直す単位を小さくする」ためのもの。

## 現状アーキテクチャ

```mermaid
flowchart TD
  UI["frontend/app.js (1015行)<br/>状態はグローバル変数"] -->|fetch / pollJob| API["backend/app/main.py (931行)<br/>全API + ジョブ実行 + 設定"]
  API --> DB["db.py / SQLite"]
  API --> Q["jobs.py SerialJobQueue<br/>単一スレッド直列実行"]
  API --> SC["scenario.py<br/>Ollama LLM"]
  API --> DI["director.py 上位AI構成計画"]
  API --> QU["quality.py 品質チェック"]
  API --> EV["evaluate.py<br/>Qwen2.5-VL採点"]
  API --> DL["dialogue.py セリフ清書"]
  API --> LA["layout.py コマ割り合成"]
  LA --> LE["lettering.py 吹き出し・顔検出"]
  Q -->|subprocess| IG["image_generate.py<br/>Illustrious XL（別venv）"]
  SC --> OL["Ollama"]
  EV --> OL
  DL --> OL
```

UI画面構成（1画面）:

```mermaid
flowchart LR
  A["入力フォーム"] --> B["キャラクター承認"] --> C["シナリオ生成"] --> D["コマ編集"] --> E["コマ画像生成"] --> F["合成・セリフ清書"] --> G["採点・修正"] --> H["PNG保存"]
  A -.-> I["作品履歴"]
  G -.-> D
```

## 問題点

### 1. main.py が全責任を持つ（931行）
API定義、設定読み込み、環境変数の書き換え、ジョブ実行（画像生成・セリフ清書・採点修正ループ）、ページ再描画が1ファイル。
直すたびに全体を読む必要があり、Manus等の並行編集で衝突しやすい（実際に衝突した）。

### 2. 設定が環境変数経由で伝播する
main.py が os.environ を書き換え、image_generate.py / lettering.py が os.getenv で読む。
誰がいつ変えたか追えず、テストで差し替えにくい。既定値に個人PCの絶対パス（/Users/an/...）が埋まっている。

### 3. ジョブ管理が最小限
SerialJobQueue は直列実行のみ。ジョブ内の例外は各所で握る前提で、握り漏れるとワーカースレッドが死に、以後のジョブが全部止まる。
キャンセル不可、優先度なし、進捗は各ジョブが手で update_job する方式で粒度がばらばら。

### 4. モデル載せ替えが暗黙
32GB制約のため LLM → 画像生成 → VLM の順に載せ替える必要があるが、明示的な管理がない。
Ollama側にモデルが残ったまま画像生成が始まるとメモリ競合で落ちる。アンロード確認の仕組みがない。

### 5. UIの状態管理がグローバル変数 + DOM直接操作
currentWorkId / currentScenario 等が散らばり、ボタンの有効・無効を各所で手作業で切り替える。
「今どの工程にいるか」が画面から分からず、エラーは status の1行に生の例外文が出る。
工程の順序（シナリオ前に画像生成は不可等）はボタンの disabled だけで守られている。

### 6. エラー処理の粒度
APIは detail 文字列のみ。フロントは response.text() をそのまま表示する。
「Ollamaが起動していない」「モデルがない」「JSONが壊れた」の区別がユーザーに伝わらず、次の一手が分からない。

### 7. director.py が未接続
上位AI構成計画はAPI単体で、シナリオ生成フローに入っていない。固定コマ割りの違和感は未解消。

## 提案アーキテクチャ

```mermaid
flowchart TD
  UI["frontend<br/>工程ステッパー + 状態オブジェクト"] --> API["api/ ルーター層<br/>works / jobs / settings / dataset"]
  API --> SVC["services/ 業務層<br/>scenario / images / evaluate / layout"]
  SVC --> CFG["config.py<br/>設定オブジェクト（環境変数は入口のみ）"]
  SVC --> JOBS["jobs.py<br/>直列キュー + 例外隔離 + キャンセル"]
  JOBS --> MODEL["model_manager.py<br/>載せ替え管理（LLM/画像/VLM排他）"]
  MODEL --> OL["Ollama"]
  MODEL --> IG["画像生成 subprocess"]
  SVC --> DB["db.py / SQLite"]
  SVC --> ERR["errors.py<br/>エラー種別 + 次の一手"]
```

方針:
- フレームワークは変えない（FastAPI + 素のJS）。32GB・個人利用では十分。
- 変えるのは「責任の置き場所」だけ。機能とAPIの形は維持する。
- 状態はサーバー（SQLite）が正、UIは表示と工程案内に徹する。

## 移行手順（壊さない順序）

| 段階 | 内容 | リスク |
|---|---|---|
| 1 | ジョブ例外隔離、設定伝播の一元化、絶対パスの環境変数化、UI工程ステッパー | 低（今回実施） |
| 2 | main.py から services/ へジョブ実行部を移す（APIの形は不変） | 中 |
| 3 | model_manager で載せ替えを明示化（生成前にOllamaアンロード確認） | 中 |
| 4 | errors.py でエラー種別化、UIに「次の一手」を表示 | 低〜中 |
| 5 | director.py をシナリオ生成フローへ接続（構成計画→シナリオ指示） | 中 |
| 6 | UI状態を1オブジェクト化、ボタン有効化を工程から自動導出 | 中 |

各段階でテスト68件（+追加分）が通ることを条件に進める。

## 判断が必要な大きな変更（選択肢）

1. フロントエンド: 素のJS維持（推奨）/ Vite+React化（保守性は上がるが移行コスト大）
2. ジョブ基盤: 自前直列キュー維持（推奨）/ 外部キュー導入（個人利用には過剰）
3. 画像生成: subprocess別venv維持 / ComfyUI API接続へ切替（載せ替え管理が楽になる可能性）
