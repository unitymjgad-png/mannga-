# 完全ローカル漫画作成メーカー ウェブアプリ

M6 mini（メモリ32GB）上で完全ローカル動作する、1ページ完結漫画の自動生成ウェブアプリ。
商用化・配布・公開はしない個人利用前提。

## 方針

- まず既存モデルだけで1ページ通し、崩れる所を見てから学習対象を決める
- シナリオ側と漫画側を分離し、つなぎ目はJSONデータ形式
- 重いモデルは同時実行せず、順番に載せ替えて実行する（32GB制約）
- 全部自動で回す。ただし各工程の結果は画面で確認・編集できる

## 文書案内

| 文書 | 内容 |
|---|---|
| [BEGINNER_GUIDE.md](BEGINNER_GUIDE.md) | 初心者向けの起動・操作・トラブルシューティング |
| [tech-stack.md](tech-stack.md) | 技術スタックと選定理由、システム構成、メモリ配分 |
| [requirements.md](requirements.md) | 要件定義（機能・非機能・画面・データモデル） |
| [plan.md](plan.md) | 開発計画（フェーズ分け、完了条件、リスク） |

## モックUIの起動

```powershell
cd frontend
npm install
npm run dev
```

ブラウザで `http://127.0.0.1:5174/` を開く。専用ポートを固定しているため、他アプリの画面へ誤接続しない。

## Phase 1 バックエンドの起動

```bash
python3 -m pip install --user -r backend/requirements.txt
OLLAMA_MODEL=qwen2.5:7b python3 -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

ヘルス確認:

```bash
curl http://127.0.0.1:8000/api/health
```

APIの詳細は [backend/README.md](backend/README.md) を参照。

## Phase 2 プレビュー画面

バックエンド起動後、ブラウザで `http://127.0.0.1:8000/app/` を開きます。
シナリオ生成後、「ページを合成」するとプレースホルダー漫画ページをPNGで生成します。

## Phase 3 コマ画像生成

AnimaベースモデルとV1 LoRAを使って、シナリオの各コマを実画像生成します。

```text
POST /api/works/{work_id}/images/generate?seed=2026
GET  /api/works/{work_id}/panels/{panel_no}/image
POST /api/works/{work_id}/layout
```

## Phase 4 再構成ループ

完成ページをQwen2.5-VLで採点し、基準未達なら最大3回までコマ画像を再生成します。

```text
GET  /api/works/{work_id}/evaluations
POST /api/works/{work_id}/evaluate
```

## Phase 5 学習データ出力

保存済み作品から、Adaption形式の `prompt,completion` CSVを出力します。

```text
POST /api/dataset/export
GET  /api/dataset/download
```

## 構成AIと担当

| 役割 | 実体 | 学習 |
|---|---|---|
| シナリオAI（セリフ一体化） | Qwen系LLM（Ollama実行） | Adaptionで学習予定（後回し） |
| 画像生成AI | Illustrious XL＋作風LoRA（ComfyUI連携） | 作風LoRA（後回し） |
| コマ割り | ルールベース（テンプレート10〜20種） | なし |
| 吹き出し・オノマトペ後載せ | Pillow描画＋MediaPipe顔検出＋辞書 | なし |
| 再構成AI（評価・修正） | Qwen2.5-VL（プロンプト採点） | まずプロンプト |

## データ形式（つなぎ目）

- prompt：ジャンル・雰囲気・形式・結末のタグ＋キャラ属性＋あらすじ
- completion：JSON（title、pages[].panels[] に size / scene / characters / action / expression / composition / dialogue / sfx）
- dialogue は speaker / text / bubble（normal / shout / thought / whisper）
- セリフ文はシナリオ段階で確定、吹き出し配置は漫画側で最終調整

## 既存資産

`~/workspace/your_files/local-manga-maker/` 配下。

| 資産 | パス | 用途 |
|---|---|---|
| 種データ50件CSV | `scenario-seed-dataset/scenario-seed-50.csv` | Adaption学習、形式の正解例 |
| PDF→シナリオ変換 | `pdf-to-scenario/pdf_to_scenario.py` | 素材PDFから学習データ生成（画像PDF対応済み） |
| オノマトペ辞書110語 | `~/workspace/proactivity/local-manga-onomatopoeia-20261222/` | sfx選択、後載せ |
| 報告書 | Word / PDF | 決定事項の記録 |

## 採点基準（仮置き）

再構成AIが各100点満点で採点し、全項目が基準以上で完成。

| 項目 | 基準 |
|---|---|
| 顔の一貫性 | 70点以上 |
| 手・体の崩れ | 70点以上 |
| 吹き出しの被り | 80点以上（顔に被ったら即不合格） |
| 読み順 | 90点以上 |
| 話のつながり | 60点以上 |

修正は最大3回。3回直しても基準未満なら一番点数が高い版を採用。
合計点が下がったら前の版に戻す。点数と修正履歴はログに残す。
