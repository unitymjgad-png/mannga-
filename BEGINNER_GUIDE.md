# 初心者向けローカル漫画メーカー操作ガイド

この文書は、プログラミング初心者でも次の順番で漫画を作れるようにするための説明です。

## 1. このアプリでできること

現在は、次の流れを利用できます。

1. あらすじを入力する
2. Ollamaが主人公と相手役のキャラクター案を作る
3. キャラクター案を編集・承認するか、AI案をそのまま採用する
4. 確定キャラクターを使って物語文と5〜7コマのシナリオを作る
5. コマ割りテンプレートを選ぶ
6. Illustrious XLでコマの画像を作る（LoRAは任意）
7. 縦書きの吹き出しを合成し、完成ページをPNGで保存する
8. Qwen2.5-VLで完成ページを採点する
9. 作品をCSV形式の学習データとして出力する

必要な通信先はローカルマシン内です。ブラウザで開く画面だけで操作できます。

## 2. ターミナルとは

macOSの「ターミナル」は、文字でアプリを起動・停止するための画面です。

起動方法:

1. Spotlightを開く
2. `ターミナル` と入力する
3. Enterを押す

以降のコマンドは、ターミナルに1行ずつ貼り付けてEnterを押します。

## 3. 漫画メーカーを起動する

初回起動と毎回の起動を分けて行います。

### 初回起動のみ

ターミナルで次を実行します。

```bash
cd "/Users/an/Downloads/漫画メーカー/mannga-"
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
ollama pull qwen3:14b
ollama pull qwen2.5vl:7b
```

### 毎回の起動

プロジェクトフォルダーへ移動して、起動スクリプトを実行します。

```bash
cd "/Users/an/Downloads/漫画メーカー/mannga-"
./start.sh
```

スクリプトがOllamaの応答を確認し、必要ならOllamaアプリを起動してからバックエンドを立ち上げます。バックエンドの準備ができると、ブラウザーで画面を開きます。起動中はターミナルを閉じず、停止するときは `Control+C` を押してください。

モデルを初めて使う場合は、先に次を実行してダウンロードします。

```bash
ollama pull qwen3:14b
ollama pull qwen2.5vl:7b
```

ブラウザ画面:

```text
http://127.0.0.1:8000/app/
```

ヘルス確認:

```text
http://127.0.0.1:8000/api/health
```

はみ出し演出の背景切り抜きモデル（U2Net）は初回のページ合成時にCPUで読み込まれ、初回はダウンロードが発生する場合があります。

## 4. 画像生成をする準備

画像生成サーバーを別途起動する必要はありません。アプリがIllustrious XL用のDiffusersスクリプトを別プロセスで実行します。初回利用前に、バックエンドが使うPython環境とIllustrious XLモデルのパスが存在することを確認してください。

画像生成では次のモデルを利用しています。V1 LoRAは特定キャラクター「Yumi」用のため、既定では無効です。

- ベースモデル: `/Users/an/workspace/ComfyUI/models/checkpoints/illustriousXL_v01.safetensors`
- 任意LoRA: `/Users/an/workspace/ComfyUI/models/loras/V1.safetensors`（利用時は `MANGA_LORA_WEIGHT=0.8` を付けてバックエンドを起動）

顔検出モデルは初回に一度だけ次のコマンドで取得します。AGPL-3.0ライセンスのため、再配布や改変を行う場合は配布元の条件を確認してください。

```bash
mkdir -p /Users/an/workspace/models
curl -L --fail \
  https://github.com/Fuyucch1/yolov8_animeface/releases/download/v1/yolov8x6_animeface.pt \
  -o /Users/an/workspace/models/yolov8x6_animeface.pt
```

バックエンド依存関係をインストール済みなら、Ultralyticsも利用可能です。モデルパスを変更する場合は設定画面の「顔検出モデル」か `MANGA_FACE_MODEL` で指定してください。

## 5. ブラウザで漫画を作る

`http://127.0.0.1:8000/app/` を開きます。

### ① ジャンルとあらすじを入力

左側のフォームで、ジャンル・雰囲気・結末・あらすじを入力します。

### ② キャラクター案を作成・確認

「キャラクター案を作る」を押すと、主人公と相手役の名前・性格・外見が提案されます。各項目を編集し、「別の案を作る」で候補を作り直せます。

- 内容を調整したら「確認してシナリオ生成」
- 提案をそのまま使う場合は「AI案をそのまま採用」

確定した外見設定は作品に保存され、全ページ・全コマの画像生成に引き継がれます。相手役は作品に合わせてヒロインまたは相棒として提案され、恋愛関係を必須にしません。

### ③ シナリオを生成

キャラクター案を確定すると、シナリオ生成が始まります。

しばらくすると「生成したお話」に、まず読み物としての物語文、その下にコマごとの流れが表示されます。物語の筋を先に確認してから、下の編集カードで各コマを修正できます。「シナリオJSON」を開くと機械処理用のJSONも確認できます。

### ④ ページを合成

テンプレートを選び、「ページを合成」を押します。

選択できるテンプレート:

- 自動
- `4-grid`
- `story-vertical`
- `featured`
- `dynamic-5`
- `dynamic-6`
- `dynamic-7`

新規シナリオは「自動」で5〜7コマ用の動的テンプレートが選ばれます。旧作品では従来テンプレートも選べます。

### ④ コマ画像を生成

「コマ画像を生成」を押します。

コマ数は5〜7つです。生成後、Qwen2.5-VLが画像の表情・ポーズとYOLOv8アニメ顔検出の顔位置を見て仮セリフを清書し、ページを自動合成します。手動で書き換えたコマはAI清書から保護されます。画像を作り直した後にもう一度清書したい場合は「画像に合わせてセリフを再清書」を押してください。完成ページの下にある「完成ページをPNGでダウンロード」で保存できます。

注意: `M6 mini`でも、コマ画像生成は数分かかる場合があります。

### ⑤ 再構成を採点

「再構成を採点」を押します。

VLMが完成ページを採点し、基準未達なら最大3回まで再生成を試みます。

採点項目:

- 顔の一貫性
- 手・体の崩れ
- 吹き出しの被り
- 読み順
- 話のつながり

採点結果はSQLiteに保存されます。

### ⑥ 学習データを出力

「学習データを出力」を押すと、保存済み作品からCSVを作成します。

保存先:

```text
/Users/an/Downloads/漫画メーカー/mannga-/data/adaption-dataset.csv
```

CSVは次の2列です。

- `prompt`
- `completion`

## 6. 保存される場所

| 内容 | 場所 |
|---|---|
| 作品データ | `data/manga.db` |
| 学習データCSV | `data/adaption-dataset.csv` |
| 完成ページPNG | `output/` |
| コマ画像PNG | `output/works/作品ID/` |

## 7. よくあるエラー

### 画面が開けない

バックエンドを起動しているターミナルが終了していないか確認します。

再起動:

```bash
cd "/Users/an/Downloads/漫画メーカー/mannga-"
VLM_MODEL=qwen2.5vl:7b OLLAMA_MODEL=qwen3:14b .venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

### Ollamaに接続できない

確認:

```bash
curl http://127.0.0.1:11434/api/tags
```

JSONが返れば接続しています。返らない場合はOllamaアプリを起動します。

### モデルが見つからない

```bash
ollama list
ollama pull qwen3:14b
ollama pull qwen2.5vl:7b
```

### コマ画像が生成されない

次を確認します。

1. `/Users/an/workspace/ComfyUI/.venv/bin/python` が存在する（画像生成スクリプトの実行環境）
2. Illustrious XLと、使用する場合はLoRAのフォルダーが存在する
3. バックエンドが起動している

## 8. サーバーの停止方法

バックエンドまたはComfyUIを起動したターミナルで、キーボードの `Control + C` を押します。

Ollamaは通常アプリ終了で停止できます。
