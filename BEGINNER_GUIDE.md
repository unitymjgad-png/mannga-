# 初心者向けローカル漫画メーカー操作ガイド

この文書は、プログラミング初心者でも次の順番で漫画を作れるようにするための説明です。

## 1. このアプリでできること

現在は、次の流れを利用できます。

1. あらすじを入力する
2. Ollamaが5〜7コマのシナリオを作る
3. コマ割りテンプレートを選ぶ
4. Animaでコマの画像を作る（LoRAは任意）
5. 縦書きの吹き出しを合成し、完成ページをPNGで保存する
6. Qwen2.5-VLで完成ページを採点する
7. 作品をCSV形式の学習データとして出力する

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
ollama pull qwen2.5:7b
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
ollama pull qwen2.5:7b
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

ComfyUIは別のターミナルで起動します。

```bash
cd "/Users/an/workspace/ComfyUI"
.venv/bin/python main.py --listen 127.0.0.1 --port 8188 --cpu
```

このコマンドはComfyUIの画面ではなく、画像生成の内部サーバーを起動します。

確認先:

```text
http://127.0.0.1:8188
```

画像生成では次のモデルを利用しています。V1 LoRAは特定キャラクター「Yumi」用のため、既定では無効です。

- ベースモデル: `/Users/an/workspace/Anima-Base-v1.0-Diffusers`
- 任意LoRA: `/Users/an/workspace/ComfyUI/models/loras/V1.safetensors`（利用時は `MANGA_LORA_WEIGHT=0.8` を付けてバックエンドを起動）

## 5. ブラウザで漫画を作る

`http://127.0.0.1:8000/app/` を開きます。

### ① ジャンルとあらすじを入力

左側のフォームで、ジャンル・雰囲気・結末・あらすじを入力します。

### ② シナリオを生成

「シナリオを生成」を押します。

しばらくすると右側にJSON形式のシナリオが表示されます。

### ③ ページを合成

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

コマ数は5〜7つです。完了後、再度「ページを合成」を押すと生成画像付きのページになります。完成ページの下にある「完成ページをPNGでダウンロード」で保存できます。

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
VLM_MODEL=qwen2.5vl:7b OLLAMA_MODEL=qwen2.5:7b .venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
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
ollama pull qwen2.5:7b
ollama pull qwen2.5vl:7b
```

### コマ画像が生成されない

次を確認します。

1. ComfyUIではなく、Anima用環境が起動している
2. ベースモデルとLoRAのフォルダーが存在する
3. バックエンドと画像生成サーバーが同時に起動している

## 8. サーバーの停止方法

バックエンドまたはComfyUIを起動したターミナルで、キーボードの `Control + C` を押します。

Ollamaは通常アプリ終了で停止できます。
