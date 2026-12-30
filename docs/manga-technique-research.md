# 漫画技法の調査と組み込みメモ

2026-12-31 調査。既存作品の本文・セリフ・構図は使わず、技法の一般論だけを
オリジナル実装に反映する。成人向け漫画についても、場面転換・緩急・山場配置
といった構成・演出の一般論の範囲で扱い、未成年を対象にした内容は扱わない。

## 調べた技法と、現行コードとの対応

| 技法 | 一般論 | 現行の状態 | 今回の組み込み |
|---|---|---|---|
| 読み順 | 右綴じ漫画は右上から左下へ、段ごとに右から左へ読む。段の間白はコマの間白より広くすると段がまとまって見える | テンプレートは右→左順、段の間白30〜45px・コマ間13pxで既に満たす | 変更なし |
| 吹き出しの視線誘導 | 読者は絵より先に吹き出しを追う。最初のセリフは右上、次は少し左・下、最後は左下に置くと順番が配置で伝わる。同じ高さに並べると順番が迷う | 候補は四隅のみで、顔と既存吹き出しの回避だけで選んでいた。読み順は未考慮 | `lettering.choose_dialogue_position` に読み順の理想位置（右上→左下の対角）をスコアとして追加。候補も3x3に拡張。顔回避が優先される重み付け |
| 状況提示（エスタブリッシング） | 冒頭は引きで場所と状況を見せてから寄る。いきなり寄りだと場所が伝わらない | 生成プロンプトに「1〜2コマ目は状況提示」はあるが、構図指定と品質チェックはなし | プロンプトに1コマ目wide_shotを明記。品質チェックに `weak_establishing` 警告を追加 |
| 寄りと引きの緩急 | アップとロングを交互に置くと呼吸が生まれる。同じ構図・同じ大きさが続くと単調になる | プロンプトで隣接同一構図を禁止しているが、検証はなし | 品質チェックに `same_composition_adjacent` と `close_up_streak`（寄り3連続）警告を追加。プロンプトにも明記 |
| 大ゴマ（見せ場） | 1ページに1つ主役のコマを大きくすると山場が伝わる。全部同じ大きさだと単調 | プロンプトで山場largeを指示。検証はなし | 品質チェックに `no_showcase_panel` 警告を追加（5コマ以上のページ） |
| 間（無言のコマ） | 台詞のないコマを挟むと時間と沈黙が生まれ、感情の重みや余韻が伝わる。セリフを詰めすぎると読み疲れる | セリフなしページは警告するが、詰めすぎ側のチェックはなし | 品質チェックに `no_silent_beat` 警告を追加（全コマにセリフ2つ以上）。プロンプトで間を1つまで許可 |
| めくりと引き | 左ページ最後のコマに引きを置き、めくった先の右ページ冒頭で見せ場を出すと驚きが効く | director.py に page_turn_hook があるが、シナリオ生成プロンプトには未反映 | プロンプトに「最終ページ以外の最後のコマは引き、見せ場はめくった先の冒頭」を追加 |
| 吹き出しの数 | 1コマの吹き出しは2つまでが目安。3つ以上ならコマを分けるかセリフを削る | 品質チェックは3つ超で警告（既存） | プロンプトに原則2つまでと読む順を明記 |

## 今回実装した変更

1. `backend/app/lettering.py`: 吹き出し配置に読み順スコアを追加（候補3x3化）。
2. `backend/app/quality.py`: 演出警告5種を追加
   （same_composition_adjacent / close_up_streak / weak_establishing /
   no_showcase_panel / no_silent_beat）。いずれも警告のみで生成は止めない。
3. `backend/app/scenario.py`: 生成プロンプトに演出原則4行を追加。
4. `backend/tests/test_technique.py`: 上記のテスト8件。

## 次の候補（未実装）

- 段ごとに縦の区切り位置をずらすテンプレート（現行dynamic系は全段同じ位置で、
  読み順は合っているが単調）。テンプレート変更は既存作品の再レンダリングに
  影響するため、実機確認後に判断する。
- しっぽの交差回避: 話者の顔位置と吹き出しの左右が逆だとしっぽが交差する。
  現在は顔回避のみで、話者側への寄せは未実装。
- 見開き単位の構成: director.py はページ単位。24ページ化の際に見開き
  （右ページ・左ページの組）で山場位置を決める層が要る。
- 場面転換の型: 場所が変わるコマでは引きで入り直す、回想は枠なし等。
  シナリオJSONに場面転換フラグを持たせる設計変更が前提。

## 追記調査（2026-12-31・第2回）

一般技法のみを扱い、既存作品の構図・セリフは使わない。各技法に現行コードへの
組み込み案と優先度を付ける。関数名は追記時点で実在を確認したもの。

### 1. 段ごとの区切り位置ずらし（優先度: 高）

- 一般論: 3〜4段組みでは段ごとに縦の区切り位置をずらすと、読み順が明確になり
  単調さも減る。区切り線をそろえないこと自体が「次に読むコマ」の合図になる。
  現行 `layout_templates.json` の dynamic-5/6/7 は全段ほぼ同じ x=608 で
  区切られており、前回の「次の候補」どおり単調さが残る。
- 組み込み案: `layout_templates.json` に段ごとに区切りを 55:45 / 45:55 程度
  ずらした dynamic 系バリアントを追加し、`layout.py` の
  `_read_dynamic_templates` で読み込み、`choose_template` で山場コマの
  位置（右寄り/左寄り）に合わせて選ぶ。既存作品の再レンダリングに影響する
  ため、テンプレートIDを増やす形にして既定は変えない。
- 出典: https://fantasist.org/manga-techniques/ （B-01 基本の段組み、
  C-04 区切り線のずらし）

### 2. 斜めコマ・ぶち抜きは「1ページ1回まで」の限定演出（優先度: 低）

- 一般論: 斜め・台形の変形コマは動き・スピード・不安を表すが、多用すると
  読みにくい。人物や物の一部を枠外へはみ出させるぶち抜きは立体感と勢いを
  出し視線を集める。いずれも通常の矩形コマとの対比で効くため、回数を
  絞るほど効果が残る。
- 組み込み案: 現行は `layout.py` の `_is_breakout`（effect=breakout または
  size=large）と `_bleed_box`（断ち切り）で拡大表示まではあるが、斜め枠は
  `PanelFrame` が矩形前提のため未対応。まずは `quality.py` の
  `check_scenario_quality` に「breakout/bleed が1ページ2つ以上で警告」を
  追加して限定演出化し、斜め枠は PanelFrame の多角形化が必要なため後回し。
- 出典: https://fantasist.org/manga-techniques/ （B-05 変形ゴマ、B-07 ぶち抜き）、
  https://mangadojo.net/?p=2188

### 3. 視線誘導はN型を基本に、顔の向きで次のコマへ送る（優先度: 高）

- 一般論: 右開き漫画の視線は右上→左下で、段ごとに右から左へ進む流れは
  デザイン用語のN型（右上→右下→左上→左下）に近く、段内の横移動を
  強調するとZ型的な往復になる。吹き出しの中心を結んだ線が最も強い誘導
  ラインで、次に強いのが人物の顔・目線の向き。読者は他者の視線の先を
  追うため、次コマに重要な情報がある場合は前コマの人物をそちらへ向ける。
  逆に誘導ラインから外れた位置の顔は「時間が止まる」演出になる。
- 組み込み案: `scenario.py` の `build_generation_prompt` に「人物の顔・
  目線は基本的に読み進む方向（左下側）へ向け、振り返り等で逆向きにする
  のは意図があるときだけ」を追加。`image_generate.py` の
  `build_panel_prompt` でも composition に応じて facing 指示を補う。
  検証は `evaluate.py` の `evaluate_page` 採点項目「読み順」のルーブリック
  （`SCORE_RUBRIC`）に顔の向きの観点を1行足す。
- 出典: https://manga.jpn.org/shisenyuudoudezwariwokanzenkouryaku.html 、
  https://www.tabstory.net/blog/manga-panel-guide 、
  https://mangadojo.net/?p=2188

### 4. しっぽ交差回避: 吹き出しは話者と同じ側に置く（優先度: 高）

- 一般論: 2人の会話で最も起きやすい失敗がしっぽの交差。右の人物の
  吹き出しを左に置くとしっぽが画面を横切り、誰のセリフか一瞬分からなく
  なる。直し方はセリフ順ではなく吹き出しの左右入れ替えで、避けられない
  場合は人物の立ち位置自体を入れ替える。しっぽの先は口元に突き刺さず
  頭・肩のあたりを向けば伝わる。
- 組み込み案: `lettering.py` の `choose_dialogue_position` は現在
  顔回避＋読み順スコアのみで話者位置を知らない。`draw_dialogue` が
  `_face_target` で話者の顔ボックスを引いているので、それを
  `choose_dialogue_position` に渡し、「吹き出し中心と話者顔の左右が
  逆なら減点、しっぽの長さに比例して減点」を `position_score` に追加。
  前回「次の候補」だった話者側への寄せの実装にあたる。
- 出典: https://blog.copainter.ai/manga-fukidashi-guide/ 、
  https://mangastudio.app/ja/blogs/manga-speech-bubbles-guide

### 5. オノマトペは音量＝大きさ、音源の近く、顔と吹き出しを避ける（優先度: 中）

- 一般論: 描き文字の大きさは音量のつまみで、場面で一番大きな音を一番
  大きく描き、1話の中で基準をそろえる。全部大きいとどれも大きく聞こえ
  ない。形は音質に合わせ（衝突は太く重く、風は細く流れる等）、置き場所は
  音の出どころの近くで動きの向きに沿わせ、顔と吹き出しには重ねない。
  物理的な出来事は原因→衝撃→結果→反応に分け、衝撃のコマにだけ入れると
  音が際立つ。
- 組み込み案: 現行 `lettering.py` の `draw_sfx` はフォント46px固定・
  既定位置は右下固定。sfx に強弱（例: 文字数や `!` の有無、または
  シナリオ側の `sfx_level`）を持たせてサイズを段階化し、位置は
  `detect_face_boxes` の顔ボックスと吹き出し占有領域を避けて選ぶ。
  `quality.py` の `is_valid_sfx` / `check_scenario_quality` には
  「全コマにオノマトペがあるページは警告」を追加して入れすぎを抑える。
- 出典: https://frametoon.com/ja/blog/sound-effects-onomatopoeia

### 6. 山場はコマ数を減らして強くし、めくりの前後で置く（優先度: 高）

- 一般論: 感情の山場は情報を足すのではなく周りを削るほど強くなる。
  目安は見せ場ページ1〜3コマ（大ゴマ1つ＋反応）、通常ページ5〜7コマ。
  山場をページ中央に置くと先に目に入るため、直前ページ末で引きを作り、
  めくった先の冒頭で見せる。見開きを使う場合は右ページ（偶数）と
  左ページ（奇数）の組になるようページ番号を数え、綴じ側（ノド）に
  顔やセリフを置かない。1話に小さな山を1ページ1個置くと平坦なページが
  続かない。
- 組み込み案: `director.py` の `plan_pages` は既にクライマックス4コマ・
  `page_turn_hook` を持つ。ここに (a) 見開き単位の判定（偶数ページ開始か）、
  (b) 山場ページは3コマ以下まで減らす選択肢、(c) 各ページに小山
  （showcase）を最低1つ、を追加し、`build_director_prompt` の指示文に
  反映する。`scenario.py` の `build_generation_prompt` 側の「5〜7コマ」
  固定指示と矛盾しないよう、山場ページだけ例外を明記する。
- 出典: https://blog.copainter.ai/manga-koma-wari-guide/ 、
  https://meikyo.ikedahayato.com/articles/comic-017-name 、
  https://koma-atlas.waku2mountain.net/catalog

### 7. 場面転換の記号: 空・風景コマ、広い間白、枠なし（優先度: 中）

- 一般論: 場所や時間が変わることは、空や風景だけのコマ、通常より広い
  間白、情報のない空コマ、同じ構図の引きの反復などで伝わる。間白は
  広く取ると時間が飛び、狭いと動きが続いて見える。回想や心象は枠線を
  省く・枠の形を変えることで現在と区別する。場面の頭では引きで場所と
  時刻を見せ直すと読者が状況をつかみやすい。
- 組み込み案: シナリオJSONに `transition`（none / scene_change /
  time_skip / flashback）を追加する設計が前提。生成側は
  `scenario.py` の `build_generation_prompt` で「scene が変わるコマは
  wide_shot で入り直し、時間経過は空・風景の無言コマを1つ挟む」と指示し、
  `quality.py` の `check_scenario_quality` の既存 `scene_jumps` 警告を
  「転換記号なしの場面変更」警告に発展させる。描画側は `layout.py` の
  `render_generated_page` で flashback の枠線省略に対応する（後段）。
- 出典: https://koma-atlas.waku2mountain.net/catalog （空白のコマ、
  枠なしゴマ、間白の幅、場面転換と時間の跳躍）、
  https://fantasist.org/manga-techniques/ （E-06 時間経過の表現、
  B-06 枠線なしのコマ）

### 8. 緩急は「省略」と「小コマ連打／間」の落差で作る（優先度: 中）

- 一般論: テンポ感は速さそのものではなく、速い場面と遅い場面の落差。
  コマ数を増やすと読者の補完量が減ってゆっくりに、始まりと結果だけを
  描いて省略すると速く感じられる。アクションは小さいコマの連続、
  重要な会話・感情は大きめのコマ、沈黙は無言コマ1〜2つ、という配分が
  基本。同じ大きさ・同じ構図の連続は単調になる一方、等しいコマの連続を
  意図的に使うと一定の時間の刻みも表せる。
- 組み込み案: `director.py` の `plan_pages` のコマ数配分（導入5・展開6・
  山場4）を役割ごとの緩急として明示し、展開ページ内でも小コマ連打区間と
  間コマの位置を指定できるよう `build_director_prompt` を拡張。
  `quality.py` の `check_scenario_quality` には既存の
  `same_composition_adjacent` / `no_silent_beat` に加え、ページ内の
  コマ面積の分散が小さい（全部同じ大きさ）場合の警告を追加する。
- 出典: https://manga.jpn.org/tenpokantohamanokushanotaikansokudo.html 、
  https://fantasist.org/manga-techniques/ （等しいコマの連続、
  同じ構図の反復）

### 9. 顔の一貫性: テキスト固定＋参照画像＋LoRAの階層で守る（優先度: 高）

- 一般論: 生成AIは毎回サンプリングし直すため、テキストプロンプトだけでは
  顔は固定できない。固定seedも「同じノイズ」であって同じ人物ではなく、
  ポーズが変われば別人になる。実践の階層は、(1) 特徴を固定文言で毎回
  入れるテキストアンカー、(2) 正面の顔・上半身を切り抜いた参照画像を
  毎回渡す（全身の三面図をそのまま渡すと角度が混ざる）、(3) IP-Adapter
  等で顔を条件付けしポーズは別に制御する、(4) 15〜40枚程度でキャラ
  LoRAを学習する、の順に強くなる。「誰であるか」と「何をしているか」は
  別々に固定するのが要点。
- 組み込み案: 現行は `consistency.py` の `build_character_block` /
  `panel_prompt_blocks`（テキスト固定、reference_image・lora・
  ip_adapter_weight の保持）と `deterministic_seed` / `variant_plan`
  （候補生成）まである。次は `image_generate.py` の
  `generate_panel_images` で reference_image を実際に条件付けに使う経路と、
  `load_image_pipeline` の LoRA 読み込みをキャラ単位で切り替える経路を
  つなぐこと。あわせて `evaluate.py` の「顔の一貫性」が低いコマは
  候補（variant）から選び直す運用を `repair_actions` に明記する。
- 出典: https://litmemo.com/en/blog/manga-ai-character-consistency 、
  https://sameralqaisi.me/image-generation/techniques/consistent-characters-across-images/

### 10. 手・指の崩れ: 描かせ方で減らし、残りは部分再描画で直す（優先度: 高）

- 一般論: 手は画面内で占める画素が少なく指の隙間が潰れるため崩れやすい。
  ネガティブプロンプト（bad hands, extra fingers 等）は確率を下げる補助で、
  指の構造そのものは直せない。予防は、単純で読みやすい手のポーズにする、
  手に十分な画素を与える（寄りのコマにする・解像度を上げる）、候補を
  複数生成して選ぶこと。修正は全体再生成ではなく、手の領域だけを
  マスクして手専用プロンプトで inpainting するのが定石で、ポーズ条件
  （OpenPose の手キーポイント等）を併用すると成功率が上がる。
- 組み込み案: `image_generate.py` の `build_panel_prompt` に手が主役で
  ないコマでは単純な手の指示（開いた手・物を握り込まない等）と
  ネガティブ側の手崩れ語を追加。`evaluate.py` の `repair_actions` は
  現在「手・体の崩れ」→ `regenerate_panels`（全体再生成）だが、
  手領域だけの部分再描画アクション（例: `inpaint_hands`）を新設し、
  `lettering.py` の `detect_face_boxes` と同様の検出でマスクを作る
  経路を将来つなぐ。まずは候補選択（`consistency.py` の `variant_plan`）
  で崩れの少ない候補を選ぶ運用を優先する。
- 出典: https://artificialguy.com/blog/fixing-hands-ai-images/ 、
  https://phonediffusion.com/guides/posts/how-to-fix-bad-hands-and-extra-fingers-in-stable-diffusion 、
  https://lateast.com/post-details/why-ai-image-generator-six-fingered-hands

### 優先度のまとめ（第2回）

- 高: 区切り位置ずらし（1）、顔の向きによる視線誘導（3）、しっぽ交差回避（4）、
  山場のコマ数削減とめくり配置（6）、顔一貫性の参照画像接続（9）、
  手・指の予防と部分再描画（10）
- 中: オノマトペの大きさ・配置（5）、場面転換の記号（7）、緩急の落差設計（8）
- 低: 斜めコマ・ぶち抜きの限定演出化（2。警告追加だけなら中）

## 出典

- 漫画技法（ファンタジスト）: https://fantasist.org/manga-techniques/
- コマ割りの基本とコツ（Manga Studio）: https://mangastudio.app/ja/blogs/manga-panel-layout
- 漫画のコマ割りのコツ（ShareWis Press）: https://press.share-wis.com/manga-panel-layout-tips/
- カタログ（KOMA ATLAS）: https://koma-atlas.waku2mountain.net/catalog
- 漫画の吹き出しの描き方（CoPainter）: https://blog.copainter.ai/manga-fukidashi-guide/
- 漫画の吹き出しの種類と意味、配置のコツ（Manga Studio）: https://mangastudio.app/ja/blogs/manga-speech-bubbles-guide
- 初めて漫画を書くなら（ナインピース）: https://9-piece.com/column/2026/07/01/20260701/
- 漫画のコマ割りで物語が変わる？（マンガ道場）: https://mangadojo.net/?p=2188
- 視線誘導デザインの例で漫画のコマ割りを完全攻略: https://manga.jpn.org/shisenyuudoudezwariwokanzenkouryaku.html
- Manga Panels 101（Tab Story）: https://www.tabstory.net/blog/manga-panel-guide
- 描き文字・オノマトペの入れ方（FrameToon）: https://frametoon.com/ja/blog/sound-effects-onomatopoeia
- 漫画のコマ割りの基本と型集（CoPainter）: https://blog.copainter.ai/manga-koma-wari-guide/
- 8ページの設計図（ネームという武器）: https://meikyo.ikedahayato.com/articles/comic-017-name
- テンポ感とは漫画のコマ割りと間で決まる読者の体感速度: https://manga.jpn.org/tenpokantohamanokushanotaikansokudo.html
- Consistent Character AI for Manga（LitMemo）: https://litmemo.com/en/blog/manga-ai-character-consistency
- Consistent Characters Across Images: https://sameralqaisi.me/image-generation/techniques/consistent-characters-across-images/
- Fix AI Hands（ArtificialGuy）: https://artificialguy.com/blog/fixing-hands-ai-images/
- How to Fix Bad Hands and Extra Fingers in Stable Diffusion: https://phonediffusion.com/guides/posts/how-to-fix-bad-hands-and-extra-fingers-in-stable-diffusion
- Why AI Image Generators Make Six-Fingered Hands（Lateast）: https://lateast.com/post-details/why-ai-image-generator-six-fingered-hands

## 参考リポジトリ調査（2026-12-31）

コードのコピーはせず、設計アイデアのみ参考にした。ライセンス確認済み。

| リポジトリ | ライセンス | 取り入れるアイデア |
|---|---|---|
| new-sankaku/manga-editor-desu | GPL-3.0 | タスク別バックエンド振り分け、プロンプトキュー、自動保存と復旧 |
| ketle-man/comfyui-comic-creator | MIT | 重要度加重の自動レイアウト、吹き出し自動サイジングと禁則、壊れたJSONの段階的復旧 |
| stockedge/manga-generator | MIT | 生成前audit（moment/before/after/手の保持物/小道具状態）、seal/reopen、顔の3特徴固定 |
| jbilcke-hf/ai-comic-factory | Apache-2.0（アーカイブ済み） | LLM/描画エンジンの分離と設定差し替え |
| potechitakusan/MangaAgentsStudio-A | MIT | レイアウト案3案+根拠提示、シーン監修観点リスト |
| FURUYAN1234/ai-voice-comic-maker | MIT | 文字の役割検証ゲート、失敗種別による再試行制御 |
| comic-git/comic_git | 確認できず（流用しない） | なし（公開前提のため） |
| sa-san10/nyamuru-manga-name-studio | MIT（作者記事で確認） | ネーム中間表現の三層分離、絶対座標指定、判断基準の明文化 |
| FURUYAN1234/story-maker | MIT | 多軸ランダム化+ロック、反復回避ネガティブ注入、改稿受け入れ条件の機械検査 |

組み込み優先順: 生成前audit、ネーム中間表現の三層化と絶対座標化、重要度加重レイアウトと吹き出し自動サイジング、レイアウト案3案提示、多軸ランダム化。

出典:
- https://github.com/new-sankaku/manga-editor-desu
- https://github.com/ketle-man/comfyui-comic-creator
- https://github.com/stockedge/manga-generator
- https://github.com/jbilcke-hf/ai-comic-factory
- https://github.com/potechitakusan/MangaAgentsStudio-A
- https://github.com/FURUYAN1234/ai-voice-comic-maker
- https://zenn.dev/sa_san10/articles/76cf585b6e0cfc
- https://github.com/FURUYAN1234/story-maker
