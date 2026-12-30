# 完全ローカル漫画作成メーカー ウェブアプリ

M6 mini（メモリ32GB）上で完全ローカル動作する、1〜24ページ漫画の自動生成ウェブアプリ。
商用化・配布・公開はしない個人利用前提。

## 方針

- まず既存モデルだけで1ページ通し、崩れる所を見てから学習対象を決める
- シナリオ側と漫画側を分離し、つなぎ目はJSONデータ形式
- 重いモデルは同時実行せず、順番に載せ替えて実行する（32GB制約）
- 全部自動で回す。ただし各工程の結果は画面で確認・編集できる

## 現状の完成状況

既存モデルを使った「入力から完成ページまで」の一連の処理と、ローカル保存・学習データ出力の土台は実装済みです。

| 項目 | 状態 | 内容 |
|---|---|---|
| 作成・プレビュー画面 | 完了 | あらすじからキャラクター案を作成・確認後、シナリオ生成。テンプレート選択、プレビュー、進捗表示 |
| シチュエーション・物語骨組み | 完了 | NTR、幼馴染、女教師、秘密の関係などを選択。テンプレート表示または場面カードの追加・並べ替え・結末選択ができ、内容を生成指示へ反映 |
| キャラクター案の承認 | 完了 | Qwen3が主人公・相手役の案を生成。成人年齢とボーイッシュ等の属性を編集し、確定外見を作品データへ保存 |
| シナリオ生成 | 完了 | 承認済みの名前・役割・外見を使い、Ollama `qwen3:14b`で物語文と5〜7コマ構成を生成 |
| 絵コンテ・ネーム確認 | 完了 | 清書前にページ／コマ順、場面、動作、表情、カメラ構図、仮セリフを編集・保存。コマ番号と吹き出しのラフ見本を見て確認 |
| ラフから清書 | 完了 | Diffusersで8ステップの鉛筆ラフを別PNGに生成して確認。承認後に35ステップの清書を生成し、ラフと清書を分離 |
| コマ割り・後載せ | 完了 | JSON座標の動的テンプレート（段ごとに区切り位置をずらす）、右から左の読み順、縦書き・感情別吹き出し。しっぽ交差回避とオノマトペの大きさ・配置回避あり |
| コマ画像生成 | 完了 | Illustrious XL、英語プロンプト生成、シード保存。コマ枠の縦横比に合わせた解像度で生成し、キャラ固定ブロック・人数・手の解剖学指示を注入。任意LoRAとinpainting版を環境変数で指定 |
| セリフ清書・再構成ループ | 完了 | 画像生成後にQwen2.5-VLで仮セリフを清書し、採点・最大3回の再生成と再採点 |
| 作品保存・履歴API | 完了 | SQLiteで作品・ページ・コマ・ジョブ・採点結果を保存 |
| 学習データ出力 | 完了 | 保存作品から`prompt,completion`形式のCSVを出力・ダウンロード |
| コマカード表示・シナリオ編集UI | 完了 | 場面・人物・動作・表情・カメラ構図・演出・セリフ・吹き出しをカード編集して保存 |
| 履歴一覧画面 | 完了 | タイトル・あらすじ・ジャンル検索、作品再表示・再編集・削除 |
| コマ単位再生成UI | 完了 | 各コマのサムネイルと再生成ボタン、生成画像・ページへの反映 |
| YOLOv8アニメ顔検出・ブリード合成 | 完了 | `yolov8x6_animeface.pt`で顔位置を検出し吹き出し配置、rembgで前景切り抜き・コマはみ出し |
| 設定画面 | 完了 | モデル名、接続先、しきい値、再試行回数を画面から保存・反映 |
| PNG書き出し | 完了 | 完成ページをブラウザーからPNGでダウンロード |
| 一括バックアップ | 完了 | ヘッダーの「バックアップ」ボタンで作品DBと生成画像をzip化してダウンロード。zip内は相対パスのみで、設定（モデルパス）は含まない。復元手順はzip内のREADME-backup.txt |
| 品質チェック・演出警告 | 完了 | 構図の単調さ、寄り連続、見せ場不足、間不足、ぶち抜き多用、場面転換（transition）の明示漏れを警告 |
| Adaption / LoRA学習 | 未実行 | 学習用データは出力済み。重み学習は未実行 |

次の実装優先順位は、[plan.md](plan.md)の「次の優先実装」と [requirements.md](requirements.md)の画面要件を基準に進めます。設定画面と一括バックアップは実装済みです。

## 文書案内

| 文書 | 内容 |
|---|---|
| [BEGINNER_GUIDE.md](BEGINNER_GUIDE.md) | 初心者向けの起動・操作・トラブルシューティング |
| [tech-stack.md](tech-stack.md) | 技術スタックと選定理由、システム構成、メモリ配分 |
| [requirements.md](requirements.md) | 要件定義（機能・非機能・画面・データモデル） |
| [plan.md](plan.md) | 開発計画（フェーズ分け、完了条件、リスク） |

## アプリの起動

詳細は [BEGINNER_GUIDE.md](BEGINNER_GUIDE.md) を参照してください。

初回のみ、プロジェクトフォルダーへ移動して依存関係とモデルを準備します。

```bash
cd "/Users/an/Downloads/漫画メーカー/mannga-"
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
ollama pull qwen3:14b
ollama pull qwen2.5vl:7b
```

初回セットアップ後は、プロジェクトフォルダーで起動スクリプトを実行します。Ollamaが停止中なら起動を試し、バックエンドの準備完了後にブラウザで画面を開きます。

```bash
cd "/Users/an/Downloads/漫画メーカー/mannga-"
./start.sh
```

起動中のターミナルは開いたままにします。停止するときは `Control+C` を押してください。画面は `http://127.0.0.1:8000/app/`、ヘルス確認は次のURLです。

```text
http://127.0.0.1:8000/api/health
```

設定画面の「AI連携診断」または次のAPIで、Ollamaの稼働・設定済みモデルの存在、画像モデルとLoRAのパス、`torch` / `diffusers` の有無を確認できます。診断ではモデルの重みを読み込まず、推論も実行しません。

```text
GET http://127.0.0.1:8000/api/integrations/status
```

## Phase 1 バックエンドの起動

```bash
./start.sh
```

ヘルス確認:

```bash
curl http://127.0.0.1:8000/api/health
```

APIの詳細は [backend/README.md](backend/README.md) を参照。

## Phase 2 プレビュー画面

バックエンド起動後、ブラウザで `http://127.0.0.1:8000/app/` を開きます。
シチュエーションを選び、テンプレートか自作の場面フローを設定してから、あらすじを入力します。「キャラクター案を作る」を押すと主人公と相手役が表示されます。成人年齢やボーイッシュなどの属性を編集して承認すると、物語の骨組みを含めてシナリオを生成します。確定したキャラクター設定は全ページの画像生成で再利用します。生成後は絵コンテ工程で、コマごとの場面・芝居・表情・カメラ・仮セリフを編集し、ネームを保存します。
その後「ページを合成」を押すとプレースホルダー漫画ページをPNGで生成します。
完成ページを表示した状態で「完成ページをPNGでダウンロード」を押すと、PNG画像を保存できます。

## Phase 3 コマ画像生成

作業順は脚本 → ネーム → ラフ → 清書です。ネームを保存してから「ラフ画像を作る」を選ぶと、各コマを8ステップの鉛筆ラフとして別ファイルに生成します。読み順・ポーズ・画面の抜けを確認し、修正した場合はネームを保存してラフを更新します。「ラフを採用して清書へ」で承認すると、Illustrious XLの35ステップ生成に進みます。生成前にローカルOllamaでコマ描写を英訳し、未設定のキャラクター外見は作品JSONに固定保存して全コマで再利用します。吹き出し用の余白と文字・吹き出し禁止の指示もプロンプトに適用します。清書後、Qwen2.5-VLが画像・YOLOv8アニメ顔座標・仮セリフから確定セリフを清書し、既存ページを再合成します。モデルは `MANGA_IMAGE_MODEL`、顔検出は `MANGA_FACE_MODEL`、LoRAは `MANGA_LORA_PATH` と `MANGA_LORA_WEIGHT`で指定します。

```text
POST /api/works/{work_id}/images/generate?seed=2026
GET  /api/works/{work_id}/panels/{panel_no}/image
POST /api/works/{work_id}/dialogue/rewrite
POST /api/works/{work_id}/layout
```

## Phase 4 再構成ループ

完成ページを制作シナリオと照合してQwen2.5-VLで採点します。複数コマ化や絵への文字混入を不合格にし、問題が特定できた場合は該当コマだけ再生成します。問題箇所を特定できない場合は全コマを対象にし、最大3回の試行後は最も点数の高い版へ戻します。

5〜7コマの `dynamic-5` / `dynamic-6` / `dynamic-7` は座標を [layout_templates.json](backend/app/layout_templates.json) で定義し、右上から左下へ読む配置にします。`large` / `breakout` は前景を切り抜いて隣のコマへ重ね、`bleed` は用紙端まで画像を伸ばします。演出タグのない既存作品の4コマ以下も旧テンプレートで開けます。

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
| 上位・編集・シナリオAI | Qwen3.6 27B方針（2026-12-25決定、Q4約17GB）。既定値は動作確認済みの `qwen3:14b`、`OLLAMA_MODEL` で変更可 | プロンプトで役割を分ける |
| 画像生成AI | Illustrious XL | 任意のLoRA・inpainting版は環境変数で指定 |
| 顔検出 | YOLOv8 AnimeFace（`yolov8x6_animeface.pt`） | Fuyucchi/yolov8_animeface |
| コマ割り | ルールベース（テンプレート10〜20種） | なし |
| 吹き出し・オノマトペ後載せ | Pillow描画＋YOLOv8アニメ顔検出＋辞書 | なし |
| セリフ清書・再構成AI | Qwen2.5-VL（画像を見て清書・採点） | まずプロンプト |

## データ形式（つなぎ目）

- prompt：ジャンル・雰囲気・形式・結末のタグ＋キャラ属性＋あらすじ
- completion：JSON（title、pages[].panels[] に size / scene / characters / action / expression / composition / draft_dialogue / dialogue / dialogue_manual / sfx）
- `draft_dialogue` はシナリオ生成時の意図・要旨、`dialogue` は画像生成後に確定したセリフ
- dialogue は speaker / text / bubble（normal / shout / thought / whisper / monologue）
- 手動編集したコマは `dialogue_manual=true` として自動清書から保護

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

## AI実機検証（2026-12-25）

| 項目 | 結果 |
|---|---|
| バックエンドテスト | 成功（48件） |
| Ollama接続 | 成功 |
| Qwen3 14B | ダウンロード・シナリオ生成成功 |
| キャラクター案生成・承認 | Qwen3で2人分の案を生成。ブラウザで編集・承認後、プロフィールがシナリオ生成APIへ渡ることを確認 |
| シナリオ構造 | 1ページ・7コマのJSON生成、タイトル・物語文・コマ情報を確認 |
| 複数ページ | Qwen3で2ページ・各7コマの生成成功、2ページ目のレイアウト生成成功 |
| コマ割り・合成 | 成功（dynamic-7のプレースホルダーページを生成） |
| Qwen2.5-VL 7B採点 | 画像付き採点リクエスト成功、採点JSON取得成功 |
| Qwen2.5-VL採点精度 | 未確定（プレースホルダー画像では文字混入として全コマ不合格） |
| Illustrious XL生成 | 未検証（Diffusers/MPS実行環境は確認済み。safetensors未配置） |
| YOLOv8 AnimeFace検出 | 実モデルで検出成功（オリジナルの合成アニメ顔を検出、座標を正規化）。重みは`/Users/an/workspace/models/yolov8x6_animeface.pt`に配置 |
| 24ページ一括制作 | 対応実装済み（2ページ実生成・ページ別処理を確認、実モデル24ページ生成は未検証） |

顔検出モデルの配布元は[Fuyucch1/yolov8_animeface](https://github.com/Fuyucch1/yolov8_animeface)で、同リポジトリのライセンス表記はAGPL-3.0です。
