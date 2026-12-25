# 同種AI漫画作成アプリ調査

調査日: 2026-12-26。目的は漫画クオリティ向上。コードや素材はコピーせず、
アイデアと設計だけを参考にする。前提は完全ローカル（M6 mini 32GB）、
商用化・配布・公開なし。

## 調べたアプリ

### TT_AutoManga（OSS）
- 出典: https://github.com/TTDiang2/TT_AutoManga
- アイデア→絵コンテ→画像生成→ページ組版→レタリング→PDF/ZIP の一気通貫。
- 工夫: キャラごとの固定プロンプトブロック、場所ブロック、ストーリーバイブルを
  全生成に注入して章をまたぐ一貫性を保つ。コマごとのショット種別
  （wide/medium/close-up/ECU/splash）。候補1〜4枚から選ぶ variants、
  固定seed、img2img連結とマスクinpaintingで部分修正。
- レタリング: 話者検出付き吹き出し、2人コマでは尻尾を反対向きに、
  クローズアップでは細い吹き出し。縦書きは1列5文字以上を強制。
  吹き出し種別に「スタイルバジェット」を課し、通常吹き出しを基本に
  叫び・小声・ナレーションは意図的なアクセントに限定。
- コマ割りテンプレート36種（漫画/グリッド/大ゴマ/ウェブトゥーン/動的）。

### Panelsmith（OSS、Apache-2.0）
- 出典: https://github.com/RamyAkin/panelsmith
- 1〜30ページ、1ページ4〜6コマ。長編はアウトライン（題名・配役・ページごとの
  ビート）を先に作り、各ページはアウトラインと前ページを見ながら書く。
- 一貫性: キャラクターシートを先に描き、コマ生成に参照画像として渡す。
  シートと矛盾する文章説明は両方描かれるため、見た目はシートだけに任せる。
  cast に無くても名前が言及されたキャラにはシートを渡す（別人を発明させない）。
- 生成後チェック: 名前付きキャラの出現回数を数え、同一人物が2回出たら
  最大2回まで描き直して重複最少の候補を採用。頭・手・持ち物の
  バウンディングボックスを避けて吹き出しを置く。
- 文字は画像モデルに描かせずベクターで後載せ（本アプリと同方針）。

### Kumanga / Manga-Creator（OSS、MIT）
- 出典: https://@github.com/QuangTQV/Manga-Creator
- 「AIは再利用可能な素材（キャラ・ポーズ・表情・背景）を作り、作者が組む」
  という分離設計。キャラはポーズ×表情の構造化コレクション。
  参照画像から新しいポーズ・表情を生成し、構図変更は生成なしの
  クロップで済ませる。吹き出しは入力に合わせて自動リサイズ。
- ローカル自己ホストAI（ComfyUI、LoRA/ControlNet/IPAdapter、inpainting）対応。

### ComfyUI-Manga-Autopilot（一貫性ドキュメント）
- 出典: https://github.com/kataage/comfyui-manga-autopilot/blob/HEAD/docs/character_consistency.md
- キャラを構造化モデルで記録: 髪色・目の色・衣装の must-keep / must-avoid、
  任意LoRA、任意IP-Adapter参照、パレット。mustKeep トークンをプロンプト先頭に
  ロックし、mustAvoid はネガティブへ。
- 一貫性の段階: 1 プロンプト固定、2 キャラクターシート、3 参照画像、
  4 IP-Adapter、5 キャラ別LoRA強度、6 顔ディテーラー後処理、
  7 顔埋め込み類似度（将来）。

### Comic Studio AI / GenMangaAI（OSS）
- 出典: https://github.com/robinamirbahar/comic-studio-ai/blob/HEAD/README.md
- 出典: https://github.com/pulkit-sharma-25303/genmangaai/blob/HEAD/README.md
- 再利用可能なキャラプロフィールを全コマプロンプトに注入する方式。
  吹き出し種別の描き分け。クラウドモデル前提のため本アプリには
  プロフィール注入の考え方だけが参考になる。

### 商用サービス（参考）
- Imgstyler: https://imgstyler.com/ja/ai-comic-generator
  画風6種×コマ割り7種、参考画像1枚で全コマ統一、セリフは括弧で正確指定、
  吹き出しオフで後入れ可能。
- Yume Comic: https://yumecomic.com/ja/tsuru/ai%E6%BC%AB%E7%94%BB%E3%83%9A%E3%83%BC%E3%82%B8%E7%94%9F%E6%88%90%E3%83%84%E3%83%BC%E3%83%AB
  最大4キャラの一貫性、コマ割り・トーン・吹き出し配置の自動化。

### IP-Adapter 系の知見
- 出典: https://zimage.run/blog/ei-016-ip-adapter-style-transfer-en-20260503
- 出典: https://dev.to/rashid_inmarketing_19a21d/maintaining-character-consistency-in-comfyui-lora-controlnet-ipadapter-5883
- 参照画像1枚で学習なしにキャラ・画風を寄せられる。重みは用途で調整
  （一貫性重視 0.7〜0.9、場面の光を残すなら 0.5〜0.6）。
  LoRA＋ControlNet＋IPAdapter の三点併用でも手・表情で10〜15%は
  描き直しが残る、という現実的な見積もり。

## 本アプリとの差分

既にあるもの: シナリオ→コマ画像→後載せ→採点・修正ループ、品質チェック、
上位構成計画（director.py）、顔検出による吹き出し回避、LoRA環境変数。

不足しているもの:
1. キャラ固定ブロック（must_keep/must_avoid）の構造化と全コマ注入
2. cast 外で言及されたキャラの参照漏れ防止
3. 同一キャラ重複出現の検出と描き直し判定
4. 候補生成（variants）と seed 再現性、比較選択
5. 吹き出し種別のスタイルバジェット、ショット多様性チェック
6. キャラクターシート／参照画像／IP-Adapter の接続口
7. 長編のアウトライン先行（ページごとのビート＋前ページ参照）

## 取り入れる改善（優先順位）

### 今回実装（backend/app/consistency.py）
1. ストーリーバイブル生成: キャラ固定ブロック（must_keep先頭、
   must_avoidはネガティブ分離）、画風プロファイル、場所リスト。
2. コマの cast 決定: 言及されたキャラを自動で含める。
3. 決定的 seed と候補1〜4枚の生成計画。
4. 重複出現の再生成判定（最大2回、以降は最良候補採用）。
5. 吹き出しスタイルバジェット警告、ショット連続警告。
6. 参照画像・LoRA・IP-Adapter重みの保持口（実接続は実機側）。

### 次にやる（実機・接続作業）
1. image_generate.py へ固定ブロックと参照画像を実際に注入する。
2. キャラクターシート生成ステップ（正面・横・表情）を生成フローに追加。
3. VLM採点に「キャラ出現回数」を追加し duplicate_verdict と接続。
4. 候補比較UI（variants を並べて選ぶ）。
5. 長編アウトライン先行を scenario.py / director.py と接続。
6. IP-Adapter（Illustrious XL系）導入可否を実機で検証。重み初期値0.7。

## 注意
- 各アプリのコード・素材・プロンプト文面はコピーしていない。
- ライセンスは調査時点の表示（Panelsmith Apache-2.0、Kumanga MIT、
  GenMangaAI MIT）。商用サービスは仕様参考のみ。
