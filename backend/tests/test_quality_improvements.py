"""1ページ完成度を上げるための品質改善（第2回）のテスト。"""
from backend.app import layout
from backend.app.director import plan_pages
from backend.app.evaluate import repair_actions
from backend.app.image_generate import (
    build_panel_prompt,
    frame_aspects_for_pages,
    panel_image_size,
)
from backend.app.lettering import choose_dialogue_position, sfx_font_size
from backend.app.quality import check_scenario_quality


def test_dynamic_templates_stagger_dividers():
    for count in (5, 6, 7):
        frames = layout.TEMPLATES["dynamic-{}".format(count)]
        dividers = []
        for index in range(0, count - 1, 2):
            right, left = frames[index], frames[index + 1]
            if right.y != left.y:
                continue
            dividers.append(left.x + left.width)
        assert len(set(dividers)) == len(dividers), "段ごとの区切り位置がずれている"


def test_panel_image_size_matches_frame_aspect():
    assert panel_image_size(1160, 752)[0] > panel_image_size(1160, 752)[1]
    assert panel_image_size(340, 630)[1] > panel_image_size(340, 630)[0]
    assert panel_image_size(0, 0) == (832, 832)
    for width, height in (panel_image_size(640, 320), panel_image_size(500, 800)):
        assert width % 64 == 0 and height % 64 == 0


def test_frame_aspects_cover_all_panels():
    pages = [{"panels": [{}] * 5}, {"panels": [{}] * 6}]
    aspects = frame_aspects_for_pages(pages)
    assert sorted(aspects) == list(range(1, 12))


def test_build_panel_prompt_count_and_anatomy():
    panel = {
        "image_description_en": "two adults talking at a cafe",
        "characters": ["主人公", "相手役"],
        "composition": "medium_shot",
    }
    prompt = build_panel_prompt(panel)
    assert "two people only" in prompt
    assert "five natural fingers" in prompt
    solo = build_panel_prompt({**panel, "characters": ["主人公"]})
    assert "solo" in solo


def test_build_panel_prompt_injects_fixed_character_block():
    bible = {
        "characters": [{
            "name": "主人公", "name_en": "protagonist",
            "prompt_block": "protagonist, long black hair, red eyes",
            "negative_block": "", "reference_image": "", "lora": "",
            "lora_weight": None, "ip_adapter_weight": None,
        }],
        "style_profile": "clean ink lines",
        "locations": [],
    }
    panel = {
        "image_description_en": "standing by a window",
        "characters": ["主人公"],
        "composition": "medium_shot",
    }
    prompt = build_panel_prompt(panel, bible=bible)
    assert "long black hair" in prompt  # モノクロ明度変換＋強い語置換
    assert "clean ink lines" in prompt


def test_dialogue_position_avoids_tail_crossing_other_face():
    frame = (0, 0, 800, 600)
    speaker_face = (80, 380, 220, 520)      # 左下の話者
    other_face = (580, 380, 720, 520)       # 右下の相手
    x, y = choose_dialogue_position(
        frame, 180, 220, [speaker_face, other_face], [],
        reading_index=0, reading_count=1, speaker_face=speaker_face,
    )
    # 話者と同じ左側に置かれる（しっぽが相手の顔を横切らない）
    assert x + 90 < 400


def test_sfx_font_size_scales_with_intensity():
    quiet = sfx_font_size("さら", 600, 400)
    loud = sfx_font_size("ドン！", 600, 400)
    assert loud > quiet
    long_word = sfx_font_size("ドドドドドドドド", 400, 400)
    assert long_word <= 84


def _scenario(panels):
    return {"title": "テスト", "pages": [{"panels": panels}]}


def _panel(**overrides):
    panel = {
        "size": "normal", "effect": "none", "composition": "medium_shot",
        "scene": "部屋", "characters": ["主人公"], "action": "話す",
        "expression": "笑顔",
        "draft_dialogue": [{"speaker": "主人公", "text": "やあ", "bubble": "normal"}],
        "dialogue": [], "sfx": "", "transition": "none",
    }
    panel.update(overrides)
    return panel


def test_quality_warns_showcase_overuse():
    panels = [
        _panel(composition="wide_shot", effect="breakout", size="large"),
        _panel(composition="medium_shot", effect="bleed"),
        _panel(composition="close_up_eyes"),
        _panel(composition="over_shoulder"),
        _panel(composition="low_angle"),
    ]
    codes = [w["code"] for w in check_scenario_quality(_scenario(panels))]
    assert "showcase_overuse" in codes


def test_quality_warns_transition_close_up():
    panels = [
        _panel(composition="wide_shot"),
        _panel(composition="medium_shot"),
        _panel(composition="close_up_eyes", transition="scene_change",
               scene="駅前"),
        _panel(composition="over_shoulder", scene="駅前"),
        _panel(composition="low_angle", scene="駅前", size="large"),
    ]
    codes = [w["code"] for w in check_scenario_quality(_scenario(panels))]
    assert "transition_close_up" in codes


def test_director_spread_and_panel_counts():
    pages = plan_pages(8)
    assert all(5 <= page["panel_count"] <= 7 for page in pages)
    assert pages[0]["spread_side"] == "left"
    assert pages[1]["spread_side"] == "right"
    assert pages[2]["after_page_turn"] is True


def test_repair_actions_hands_route_to_inpaint():
    scores = {"顔の一貫性": 90, "手・体の崩れ": 40, "吹き出しの被り": 90,
              "読み順": 95, "話のつながり": 90}
    actions = repair_actions(scores)
    assert actions[0]["action"] == "inpaint_hands"


def test_generation_prompt_includes_director_plan_for_multi_page():
    from backend.app.scenario import build_generation_prompt
    prompt = build_generation_prompt("入力", page_count=4)
    assert "全体構成（上位計画）" in prompt
    assert "クライマックス" in prompt
    single = build_generation_prompt("入力", page_count=1)
    assert "全体構成（上位計画）" not in single


def test_strip_design_parentheticals_removes_legacy_design_injection():
    from backend.app.image_generate import strip_design_parentheticals

    description = (
        "Kenta (a tall man with short messy black hair, dark eyes, "
        "navy jacket and white shirt) meets Misaki (long straight black "
        "hair, brown eyes, beige knit sweater) at the station."
    )
    stripped = strip_design_parentheticals(description)
    assert stripped == "Kenta meets Misaki at the station."
    # 短い括弧は残す
    assert strip_design_parentheticals("She smiles (softly).") == "She smiles (softly)."


def test_extreme_compositions_are_softened_to_character_shots():
    from backend.app.image_generate import CAMERA_COMPOSITIONS, build_panel_prompt

    assert "both eyes visible" in CAMERA_COMPOSITIONS["close_up_eyes"]
    assert "characters clearly visible" in CAMERA_COMPOSITIONS["wide_shot"]
    panel = {
        "characters": ["春樹"],
        "composition": "close_up_eyes",
        "image_description_en": "Haruki looks up at the cafe entrance.",
    }
    prompt = build_panel_prompt(panel)
    assert "head and shoulders" in prompt


def test_audit_no_face_flags_faceless_character_panel():
    from backend.app.lettering import audit_no_face

    assert audit_no_face([], 1, "medium_shot")[0]["code"] == "no_face"
    assert audit_no_face([(0, 0, 10, 10)], 1, "medium_shot") == []
    assert audit_no_face([], 0, "medium_shot") == []
    assert audit_no_face([], 1, "scenery") == []


def test_no_face_audit_caps_face_score_and_regenerates():
    from backend.app.evaluate import merge_geometry_audits

    result = {
        "scores": {"顔の一貫性": 90, "手・体の崩れ": 90,
                   "吹き出しの被り": 90, "読み順": 95, "話のつながり": 80},
        "failed_panels": [], "detail": "",
    }
    merged = merge_geometry_audits(result, [
        {"panel_no": 2, "code": "no_face", "message": "顔なし"},
    ])
    assert merged["scores"]["顔の一貫性"] == 59
    assert merged["failed_panels"] == [2]
    assert any(a["action"] == "regenerate_panels"
               for a in merged["repair_actions"])


def test_dedupe_dialogues_removes_repeats_across_panels():
    from backend.app.lettering import dedupe_dialogues

    seen = set()
    first = dedupe_dialogues(
        [{"speaker": "A", "text": "久しぶり"}, {"speaker": "B", "text": "うん"}],
        seen,
    )
    second = dedupe_dialogues(
        [{"speaker": "A", "text": "久しぶり"}, {"speaker": "A", "text": "元気？"}],
        seen,
    )
    assert len(first) == 2
    assert [item["text"] for item in second] == ["元気？"]
    # 手動配置は意図的な繰り返しとして残す
    manual = dedupe_dialogues(
        [{"speaker": "A", "text": "久しぶり", "x": 0.5, "y": 0.5}], seen)
    assert len(manual) == 1


def test_tail_length_limit_pulls_bubble_toward_speaker():
    frame = (0, 0, 1000, 600)
    face = (850, 450, 950, 550)
    pos = choose_dialogue_position(
        frame, 120, 200, [face], (), False,
        reading_index=0, reading_count=1, speaker_face=face,
    )
    center = (pos[0] + 60, pos[1] + 100)
    distance = ((center[0] - 900) ** 2 + (center[1] - 500) ** 2) ** 0.5
    assert distance <= 0.4 * (1000 ** 2 + 600 ** 2) ** 0.5


def test_reshape_frames_gives_long_dialogue_full_width_row():
    frames = layout.TEMPLATES["dynamic-5"]
    panels = [{"dialogue": [{"text": "あ" * 70}]}] + [
        {"dialogue": [{"text": "うん"}]} for _ in range(4)
    ]
    reshaped = layout.reshape_frames(frames, panels)
    assert len(reshaped) == 5
    page_width = max(f.x + f.width for f in frames) - min(f.x for f in frames)
    assert reshaped[0].width >= page_width - 24
    # 読み順: yは単調非減少、総高さはページ内
    assert all(reshaped[i].y <= reshaped[i + 1].y for i in range(4))
    assert max(f.y + f.height for f in reshaped) <= max(
        f.y + f.height for f in frames) + 1


def test_reshape_frames_unchanged_without_long_dialogue():
    frames = layout.TEMPLATES["dynamic-5"]
    panels = [{"dialogue": [{"text": "うん"}]} for _ in range(5)]
    assert layout.reshape_frames(frames, panels) == list(frames)


def test_audit_extreme_closeup_detects_giant_face():
    from backend.app.lettering import audit_extreme_closeup
    # 枠1000x800で顔700x600 = 面積52% -> 巨大クローズアップ
    warnings = audit_extreme_closeup([(100, 50, 800, 650)], 1000, 800, "wide_shot")
    assert warnings and warnings[0]["code"] == "extreme_closeup"
    # 通常のバストアップ（顔300x350=13%）は警告なし
    assert audit_extreme_closeup([(300, 100, 600, 450)], 1000, 800, "close_up_eyes") == []
    # 小物寄りは対象外
    assert audit_extreme_closeup([(100, 50, 800, 650)], 1000, 800, "detail") == []


def test_audit_ghost_double_detects_shifted_duplicate():
    from backend.app.lettering import audit_ghost_double
    # 同じ大きさの顔がずれて重なる = 残像二重
    warnings = audit_ghost_double(
        [(200, 200, 500, 550), (300, 230, 600, 580)], 1, 1000)
    assert warnings and warnings[0]["code"] == "ghost_double"
    # 正常な2人（顔が離れている）は警告なし
    assert audit_ghost_double(
        [(100, 200, 350, 500), (600, 200, 850, 500)], 2, 1000) == []


def test_composition_negative_applies_to_wide_shot():
    from backend.app.image_generate import composition_negative
    negative = composition_negative({"composition": "wide_shot"})
    assert "giant eye" in negative
    assert "double exposure" in negative
    # 小物寄りでは全体ネガティブを入れない
    assert "giant eye" not in composition_negative({"composition": "object_closeup"})


def test_frame_aspects_use_reshaped_frames():
    panels = [{"dialogue": [{"text": "あ" * 70}]}] + [
        {"dialogue": [{"text": "うん"}]} for _ in range(4)
    ]
    aspects = frame_aspects_for_pages([{"panels": panels}])
    # 長文コマは全幅1段になるため、生成解像度も横長になる
    assert aspects[1][0] > aspects[1][1] * 1.5


def test_choose_dialogue_position_prefers_bright_area():
    from PIL import Image
    # 左半分が真っ黒、右半分が白いコマ画像
    background = Image.new("L", (1000, 600), 255)
    for px in range(500):
        for py in range(600):
            background.putpixel((px, py), 0)
    pos = choose_dialogue_position(
        (0, 0, 1000, 600), 120, 200, [], (), False,
        reading_index=1, reading_count=2,
        panel_background=background.convert("RGB"),
    )
    assert pos[0] + 60 >= 500


def test_choose_dialogue_position_avoids_backtrack():
    # 前の吹き出しが左下にある場合、右上へ戻る配置を避ける
    pos = choose_dialogue_position(
        (0, 0, 1000, 600), 120, 200, [], (), False,
        reading_index=0, reading_count=1,
        prev_bubble_center=(150, 500),
    )
    center_y = pos[1] + 100
    assert center_y >= 500 - 600 * 0.25


def test_composition_negative_blocks_empty_room_for_character_panels():
    from backend.app.image_generate import composition_negative
    with_char = composition_negative(
        {"composition": "wide_shot", "characters": ["春樹"]})
    assert "empty room" in with_char and "no people" in with_char
    scenery = composition_negative({"composition": "wide_shot", "characters": []})
    assert "empty room" not in scenery


def test_back_view_blocked_unless_explicitly_staged():
    from backend.app.image_generate import build_panel_prompt, composition_negative
    panel = {
        "composition": "wide_shot",
        "characters": ["春樹"],
        "action": "駅前で待つ",
        "image_description_en": "Haruki waits in front of the station.",
    }
    # 後ろ姿で顔が見えない崩れを生成側で止め、顔向きを明示する
    assert "back view" in composition_negative(panel)
    assert "faces visible" in build_panel_prompt(panel)
    # 後ろ姿が演出として明示されたコマは例外
    staged = {**panel, "action": "後ろ姿で駅を見つめる"}
    assert "back view" not in composition_negative(staged)
    assert "faces visible" not in build_panel_prompt(staged)
    scenery = {**panel, "characters": []}
    assert "back view" not in composition_negative(scenery)


def test_panel_prompt_stays_within_clip_token_budget():
    # 実機で85語=130トークンとなり場面描写が切れた。固定ブロック入りの
    # 典型コマでも62語前後に収め、描写と固定タグを切らさない。
    bible = {
        "characters": [
            {"name": "春樹", "name_en": "Haruki",
             "prompt_block": "1boy, Haruki, (black medium hair:1.25), "
                             "medium-toned knit sweater, khaki pants, dark-toned eyes",
             "negative_block": "", "reference_image": "", "lora": "",
             "lora_weight": None, "ip_adapter_weight": None},
            {"name": "蒼音", "name_en": "Aoi",
             "prompt_block": "1girl, Aoi, (white long hair:1.25), "
                             "light-toned sweater, pointed-toe pumps, warm amber eyes",
             "negative_block": "", "reference_image": "", "lora": "",
             "lora_weight": None, "ip_adapter_weight": None},
        ],
        "style_profile": "",
        "locations": [],
    }
    panel = {
        "composition": "over_shoulder",
        "characters": ["春樹", "蒼音"],
        "image_description_en": (
            "Medium shot of Haruki and Aoi at a cafe table, "
            "reaching toward each other with warm expressions."),
    }
    prompt = build_panel_prompt(panel, bible=bible)
    assert len(prompt.split()) <= 78
    assert "reaching toward each other" in prompt
    assert "white long hair" in prompt and "faces visible" in prompt


def test_two_person_prompt_fits_clip_budget_and_binds_gender():
    # 2人コマは71〜86語でCLIPの77トークンを超え、描写後半が切れていた。
    # 圧縮形で56語以内に収め、性別と髪の結び付きを残す。
    from backend.app.image_generate import PROMPT_WORD_BUDGET, build_panel_prompt
    bible = {
        "characters": [
            {"name": "春樹", "name_en": "Haruki",
             "prompt_block": "1boy, Haruki, (black medium hair:1.25), "
                             "medium-toned knit sweater, khaki pants, dark-toned eyes",
             "negative_block": "", "reference_image": "", "lora": "",
             "lora_weight": None, "ip_adapter_weight": None},
            {"name": "蒼音", "name_en": "Aoi",
             "prompt_block": "1girl, Aoi, (white long hair:1.25), "
                             "light-toned sweater, pointed-toe pumps, warm amber eyes",
             "negative_block": "", "reference_image": "", "lora": "",
             "lora_weight": None, "ip_adapter_weight": None},
        ],
        "style_profile": "",
        "locations": [],
    }
    panel = {
        "composition": "wide_shot",
        "characters": ["春樹", "蒼音"],
        "scene_tag": "接近",
        "image_description_en": (
            "Haruki with white hair and Aoi with black long hair stand "
            "together at the station entrance in the evening light, "
            "looking at each other and smiling warmly while holding "
            "their bags. A train passes behind them."),
    }
    prompt = build_panel_prompt(panel, bible=bible)
    assert len(prompt.split()) <= PROMPT_WORD_BUDGET
    # 描写側の逆の髪指定は落とし、固定ブロックの髪だけが残る
    assert prompt.count("white hair") == 0
    assert "white long hair" in prompt and "black medium hair" in prompt
    # 名前は性別名詞へ寄せて動作と結び付ける
    assert "Haruki" not in prompt and "Aoi" not in prompt
    assert "the boy" in prompt and "the girl" in prompt


def test_count_phrase_gender_found_after_lora_trigger(monkeypatch):
    """LoRAトリガーが固定ブロック先頭にあると人数句へ性別が出なかった。

    実プロンプトが「solo, 構図句, ..., 1boy」となり性別が後方へ
    埋もれていた。人数句（先頭）に性別タグが出ることを固定する。
    """
    from backend.app.image_generate import _character_count_phrase
    solo = {"characters": ["春樹"]}
    blocks = ["chrharuki6ca3ca, 1boy, Haruki, black medium hair, sweater"]
    assert _character_count_phrase(solo, blocks) == "solo, 1boy"
    pair = {"characters": ["春樹", "蒼音"]}
    blocks2 = blocks + ["chraoi72deeb, 1girl, Aoi, white long hair, sweater"]
    assert _character_count_phrase(pair, blocks2).startswith("1boy and 1girl")
    # トリガーなし（性別が先頭）の従来形も壊れない
    assert _character_count_phrase(
        solo, ["1girl, Aoi, white long hair"]) == "solo, 1girl"
