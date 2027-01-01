import json
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
import pytest

from backend.app import layout
from backend.app.layout import (
    choose_template,
    render_generated_page,
    render_placeholder_page,
)
from backend.app.image_generate import (
    build_panel_prompt,
    select_panels,
    translate_work_for_images,
)
from backend.app import evaluate
from backend.app.evaluate import clean_json, panels_to_regenerate
from backend.app.lettering import choose_dialogue_position


def test_choose_template():
    assert choose_template(4, "") == "4-grid"
    assert choose_template(6, "story-vertical") == "dynamic-6"
    assert choose_template(5, "dynamic-7") == "dynamic-5"
    assert choose_template(2, "story-vertical") == "story-vertical"


def test_reference_pattern_templates_are_selectable():
    # 参考PDFから抽出した型（全幅3段・下段大コマ）が選べる
    assert choose_template(3, "3-row-large") == "3-row-large"
    assert choose_template(4, "climax-bottom") == "climax-bottom"
    rows = layout.TEMPLATES["3-row-large"]
    assert len(rows) == 3
    assert all(frame.width == 1120 for frame in rows)
    assert rows[1].height > rows[0].height  # 中段がやや大きい
    climax = layout.TEMPLATES["climax-bottom"]
    assert climax[-1].height > climax[0].height * 1.5  # 下段が山場の大コマ
    for frames in (rows, climax):
        for frame in frames:
            assert frame.x + frame.width <= 1200
            assert frame.y + frame.height <= 1600


def test_choose_template_rejects_more_than_seven_panels():
    with pytest.raises(ValueError, match="7コマまで"):
        choose_template(8, "")


def test_comic_templates_follow_right_to_left_reading_order():
    assert [
        (frame.x, frame.y) for frame in layout.TEMPLATES["4-grid"]
    ] == [(620, 40), (40, 40), (620, 830), (40, 830)]
    assert [
        (frame.x, frame.y) for frame in layout.TEMPLATES["featured"]
    ] == [(40, 40), (820, 930), (430, 930), (40, 930)]


def test_dynamic_templates_have_five_to_seven_panels_and_compact_gutters():
    for panel_count in range(5, 8):
        frames = layout.TEMPLATES["dynamic-{}".format(panel_count)]
        assert len(frames) == panel_count
        assert frames[0].x > frames[1].x
        assert frames[0].x - (frames[1].x + frames[1].width) == 13
        for row_start in range(0, panel_count - 2, 2):
            previous_row = frames[row_start]
            next_row = frames[row_start + 2]
            row_gutter = next_row.y - (previous_row.y + previous_row.height)
            assert 30 <= row_gutter <= 45


def test_render_placeholder_page():
    scenario = {
        "title": "テスト",
        "pages": [{
            "panels": [
                {
                    "scene": "玄関",
                    "action": "猫を発見",
                    "expression": "驚き",
                    "dialogue": [{"speaker": "主人公", "text": "これは！", "bubble": "shout"}],
                    "sfx": "ドン",
                },
                {"scene": "室内", "dialogue": [], "sfx": ""},
                {"scene": "窓辺", "dialogue": [], "sfx": ""},
                {"scene": "玄関", "dialogue": [], "sfx": ""},
            ],
        }],
    }
    with TemporaryDirectory() as directory:
        output = Path(directory) / "page.png"
        render_placeholder_page(scenario, "", output)
        assert output.exists()
        with Image.open(output) as image:
            assert image.size == (1200, 1600)


def test_render_placeholder_page_draws_vertical_dialogue_variants():
    bubbles = ["normal", "shout", "thought", "whisper", "monologue"]
    scenario = {
        "title": "縦書き",
        "pages": [{
            "panels": [
                {
                    "scene": "公園",
                    "action": "手紙をつかむ",
                    "dialogue": [{
                        "speaker": "主人公",
                        "text": "「いくぞー！」",
                        "bubble": bubble,
                    }],
                }
                for bubble in bubbles
            ],
        }],
    }
    with TemporaryDirectory() as directory:
        output = Path(directory) / "page.png"
        render_placeholder_page(scenario, "", output)
        with Image.open(output) as image:
            assert image.size == (1200, 1600)


def test_placeholder_uses_draft_dialogue_until_final_dialogue_exists(monkeypatch):
    observed = []
    monkeypatch.setattr(
        layout,
        "draw_dialogue",
        lambda draw, frame, dialogue, face_boxes, characters: observed.append(
            list(dialogue)
        ),
    )
    scenario = {
        "title": "仮セリフ",
        "pages": [{
            "panels": [{
                "draft_dialogue": [{"speaker": "主人公", "text": "行こう"}],
                "dialogue": [],
            }],
        }],
    }

    with TemporaryDirectory() as directory:
        render_placeholder_page(scenario, "", Path(directory) / "page.png")

    assert observed == [[{"speaker": "主人公", "text": "行こう"}]]


def test_render_generated_page_uses_face_detection(monkeypatch):
    detected_images = []
    monkeypatch.setattr(
        layout,
        "detect_face_boxes",
        lambda image: detected_images.append(image.size) or [(0.1, 0.1, 0.3, 0.3)],
    )
    scenario = {
        "title": "test",
        "pages": [{"panels": [{"dialogue": [], "sfx": ""}]}],
    }

    with TemporaryDirectory() as directory:
        panel_path = Path(directory) / "panel.png"
        output_path = Path(directory) / "page.png"
        Image.new("RGB", (128, 128), "white").save(panel_path)
        render_generated_page(
            scenario,
            "",
            [{"panel_no": 1, "image_path": str(panel_path)}],
            output_path,
        )

        assert detected_images == [(128, 128)]
        assert output_path.exists()


def test_breakout_layer_overflows_panel_without_frame(monkeypatch):
    monkeypatch.setattr(layout, "detect_face_boxes", lambda image: [])
    monkeypatch.setattr(
        layout,
        "_load_background_removal",
        lambda: (lambda image, session: image, object()),
    )
    scenario = {
        "title": "",
        "pages": [{
            "panels": [
                {
                    "size": "normal",
                    "effect": "breakout" if index == 0 else "none",
                    "dialogue": [],
                    "sfx": "",
                }
                for index in range(5)
            ],
        }],
    }
    with TemporaryDirectory() as directory:
        root = Path(directory)
        panel_path = root / "panel.png"
        output_path = root / "page.png"
        Image.new("RGB", (512, 512), "#ff0000").save(panel_path)
        render_generated_page(
            scenario,
            "",
            [{"panel_no": 1, "image_path": str(panel_path)}],
            output_path,
        )
        with Image.open(output_path) as image:
            # はみ出しは残るが上方向は上限48pxまで（上のコマを覆いすぎない）
            assert image.getpixel((700, 60)) == (255, 0, 0)
            assert image.getpixel((700, 30)) != (255, 0, 0)


def test_bleed_layer_reaches_page_edge(monkeypatch):
    monkeypatch.setattr(layout, "detect_face_boxes", lambda image: [])
    scenario = {
        "title": "",
        "pages": [{
            "panels": [
                {
                    "size": "large" if index == 0 else "normal",
                    "effect": "bleed" if index == 0 else "none",
                    "dialogue": [],
                    "sfx": "",
                }
                for index in range(5)
            ],
        }],
    }
    with TemporaryDirectory() as directory:
        root = Path(directory)
        panel_path = root / "panel.png"
        output_path = root / "page.png"
        Image.new("RGB", (512, 512), "#ff0000").save(panel_path)
        render_generated_page(
            scenario,
            "",
            [{"panel_no": 1, "image_path": str(panel_path)}],
            output_path,
        )
        with Image.open(output_path) as image:
            assert image.getpixel((1190, 100)) == (255, 0, 0)


def test_build_panel_prompt():
    panel = {
        "composition": "wide_shot",
        "image_description_en": (
            "A white and gray tabby cat notices a wallet while its adult owner watches."
        ),
    }
    prompt = build_panel_prompt(panel)

    assert "monochrome" in prompt
    assert "Japanese manga ink style" in prompt
    assert "cat notices a wallet" in prompt
    assert "white and gray tabby cat" in prompt
    assert "one single scene" in prompt
    assert "negative space in the upper corner" in prompt
    assert "no text, no speech bubbles" in prompt
    assert "panel size" not in prompt


def test_translate_work_for_images_uses_validated_local_translation(monkeypatch):
    captured = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "response": (
                    '{"cast":[{"name":"owner","name_en":"owner",'
                    '"design":"an adult cat owner"},'
                    '{"name":"cat","name_en":"cat",'
                    '"design":"a short-haired house cat"}],"panels":[{'
                    '"description":"A short-haired house cat finds a wallet while its adult owner watches."}]}'
                )
            }

    def fake_post(url, json, timeout):
        captured.update(json)
        return Response()

    monkeypatch.setattr("backend.app.image_generate.requests.post", fake_post)
    work = {
        "characters_json": [],
        "scenario_json": {
            "pages": [{
                "panels": [{
                    "characters": ["飼い主", "猫"],
                    "scene": "リビング",
                    "action": "猫が財布を見つける",
                    "expression": "猫が驚く",
                    "composition": "wide_shot",
                }]
            }]
        },
    }

    translated = translate_work_for_images(work, "http://localhost:11434", "qwen")

    description = translated["scenario_json"]["pages"][0]["panels"][0][
        "image_description_en"
    ]
    # 設計文は描写に括弧注入しない（固定ブロックの短いタグ列で注入する）
    assert "(a short-haired house cat)" not in description
    assert "(an adult cat owner)" not in description
    assert "猫が財布を見つける" in captured["prompt"]
    assert "large in foreground" in captured["prompt"]
    assert captured["keep_alive"] == 0
    assert translated["scenario_json"]["character_designs"][0]["design"] == "an adult cat owner"
    assert work["scenario_json"]["pages"][0]["panels"][0].get(
        "image_description_en"
    ) is None


def test_translate_work_for_images_reuses_saved_character_designs(monkeypatch):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "response": (
                    '{"cast":[{"name":"猫","name_en":"cat",'
                    '"design":"a changed gray cat"}],"panels":[{'
                    '"description":"A cat sits by the window."}]}'
                )
            }

    monkeypatch.setattr(
        "backend.app.image_generate.requests.post",
        lambda *args, **kwargs: Response(),
    )
    work = {
        "characters_json": [],
        "scenario_json": {
            "character_designs": [{
                "name": "猫",
                "name_en": "cat",
                "design": "a white cat with blue eyes",
            }],
            "pages": [{
                "panels": [{
                    "characters": ["猫"],
                    "scene": "窓辺",
                    "action": "座る",
                    "expression": "穏やか",
                    "composition": "medium_shot",
                }],
            }],
        },
    }

    translated = translate_work_for_images(work, "http://localhost:11434", "qwen")

    assert translated["scenario_json"]["character_designs"][0]["design"] == (
        "a white cat with blue eyes"
    )
    # 保存済み設計は character_designs に保持され、描写には重複注入しない
    assert "a white cat with blue eyes" not in translated["scenario_json"]["pages"][0][
        "panels"
    ][0]["image_description_en"]


def test_translate_work_for_images_retries_missing_cast_design(monkeypatch):
    responses = [
        {
            "cast": [],
            "panels": [{"description": "A cat sits by the window."}],
        },
        {
            "cast": [{
                "name": "猫",
                "name_en": "cat",
                "design": "a white cat with blue eyes",
            }],
        },
    ]
    captured = []
    captured_timeouts = []

    class Response:
        def __init__(self, content):
            self.content = content

        def raise_for_status(self):
            pass

        def json(self):
            return {"response": json.dumps(self.content, ensure_ascii=False)}

    def fake_post(url, json, timeout):
        captured.append(json)
        captured_timeouts.append(timeout)
        return Response(responses.pop(0))

    monkeypatch.setattr("backend.app.image_generate.requests.post", fake_post)
    work = {
        "characters_json": [],
        "scenario_json": {
            "pages": [{
                "panels": [{
                    "characters": ["猫"],
                    "scene": "窓辺",
                    "action": "座る",
                    "expression": "穏やか",
                    "composition": "medium_shot",
                }],
            }],
        },
    }

    translated = translate_work_for_images(work, "http://localhost:11434", "qwen")

    assert len(captured) == 2
    assert captured_timeouts == [300, 300]
    assert captured[0]["keep_alive"] == captured[1]["keep_alive"] == 0
    assert "猫" in captured[1]["prompt"]
    assert translated["scenario_json"]["character_designs"][0]["design"] == (
        "a white cat with blue eyes"
    )


def test_select_panels_for_regeneration():
    panels = [{"scene": "one"}, {"scene": "two"}, {"scene": "three"}]

    assert select_panels(panels, 2) == [(2, panels[1])]
    assert select_panels(panels, [3, 1, 3]) == [
        (3, panels[2]),
        (1, panels[0]),
    ]
    assert select_panels(panels) == list(enumerate(panels, start=1))


def test_select_panels_rejects_invalid_panel_number():
    import pytest

    with pytest.raises(ValueError, match="outside the scenario"):
        select_panels([{"scene": "one"}], 2)


def test_dialogue_position_avoids_detected_face():
    frame = (0, 0, 400, 400)
    position = choose_dialogue_position(
        frame,
        180,
        100,
        [(200, 20, 380, 150)],
    )

    # 顔（膨張込み）に重ならない位置が選ばれる
    assert not (position[0] < 380 and position[0] + 180 > 200
                and position[1] < 150 and position[1] + 100 > 20)


def test_clean_evaluation_json():
    result = clean_json(
        '```json\n{"顔の一貫性":70,"手・体の崩れ":80,'
        '"吹き出しの被り":90,"読み順":95,"話のつながり":60,'
        '"detail":"問題なし","failed_panels":[3]}\n```'
    )
    assert result["顔の一貫性"] == 70
    assert result["failed_panels"] == [3]


def test_evaluation_flags_panel_artifacts_and_uses_scenario_context(
    monkeypatch,
):
    captured = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "response": (
                    '{"顔の一貫性":75,"手・体の崩れ":80,"吹き出しの被り":90,'
                    '"読み順":95,"話のつながり":70,"detail":"分割画面",'
                    '"failed_panels":[2]}'
                )
            }

    def fake_post(url, json, timeout):
        captured.update(json)
        return Response()

    monkeypatch.setattr(evaluate.requests, "post", fake_post)
    with TemporaryDirectory() as directory:
        image_path = Path(directory) / "page.png"
        image_path.write_bytes(b"test")
        result, error = evaluate.evaluate_page(
            image_path,
            "http://localhost:11434",
            "vision-model",
            {"pages": [{"panels": [{"scene": "玄関"}]}]},
            "4-grid",
        )

    assert error is None
    assert result["failed_panels"] == [2]
    assert "分割画面" in captured["prompt"]
    assert "制作シナリオ" in captured["prompt"]
    assert "右上、左上、右下、左下" in captured["prompt"]
    assert captured["keep_alive"] == 0


def test_panels_to_regenerate_prefers_failures_and_falls_back_to_all():
    assert panels_to_regenerate([3, 1, 3, 8], 4) == [1, 3]
    assert panels_to_regenerate([], 3) == [1, 2, 3]


def test_fit_image_fills_frame_without_letterbox():
    from backend.app.layout import _fit_image, _fit_transform

    # 縦長画像を横長コマへ: 枠いっぱいの大きさになる（白帯なし）
    source = Image.new("RGB", (512, 768), "gray")
    fitted = _fit_image(source, 630, 310)
    assert fitted.size == (630, 310)
    scale_x, offset_x, offset_y = _fit_transform(source, 630, 310)
    assert scale_x == 1.0
    assert offset_x == 0.0
    assert 0.0 < offset_y < 0.5

    # 横長画像を縦長コマへ: 左右が切り抜かれる
    wide = Image.new("RGB", (768, 512), "gray")
    fitted = _fit_image(wide, 300, 600)
    assert fitted.size == (300, 600)
    scale_x, offset_x, offset_y = _fit_transform(wide, 300, 600)
    assert scale_x > 1.0
    assert offset_x > 0.0
    assert offset_y == 0.0


def test_weighted_frames_large_panel_grows():
    from backend.app.layout import TEMPLATES, weighted_frames
    frames = TEMPLATES["dynamic-5"]
    panels = [{"size": "normal"}] * 4 + [{"size": "large", "effect": "bleed"}]
    weighted = weighted_frames(frames, panels)
    assert len(weighted) == 5
    # 最後の大コマ（単独段）は元の高さ以上になる
    assert weighted[-1].height >= frames[-1].height
    # ページ内に収まり、段同士が重ならない
    for frame in weighted:
        assert 0 <= frame.x and frame.x + frame.width <= 1200
        assert 0 <= frame.y and frame.y + frame.height <= 1600


def test_weighted_frames_same_row_widths():
    from backend.app.layout import TEMPLATES, weighted_frames
    frames = TEMPLATES["dynamic-6"]
    panels = [{"size": "large"}, {"size": "small"}] + [{"size": "normal"}] * 4
    weighted = weighted_frames(frames, panels)
    # 同じ段で large の方が small より広い
    assert weighted[0].width > weighted[1].width
    # 右から左の読み順を保つ（先のコマが右）
    assert weighted[0].x > weighted[1].x


def test_dialogue_weight_grows_with_text_length():
    from backend.app.layout import dialogue_weight
    short = {"dialogue": [{"speaker": "A", "text": "うん"}]}
    long_text = "あ" * 80
    long_panel = {"dialogue": [{"speaker": "A", "text": long_text}]}
    assert dialogue_weight(short) == 1.0
    assert dialogue_weight(long_panel) > 1.4
    assert dialogue_weight({"dialogue": [{"text": "あ" * 300}]}) == 1.6


def test_weighted_frames_long_dialogue_panel_grows():
    from backend.app.layout import TEMPLATES, weighted_frames
    frames = TEMPLATES["dynamic-6"]
    long_text = "これは長めの説明セリフです。" * 6
    panels = [
        {"size": "normal", "dialogue": [{"speaker": "A", "text": long_text}]},
        {"size": "normal", "dialogue": [{"speaker": "B", "text": "うん"}]},
    ] + [{"size": "normal"}] * 4
    weighted = weighted_frames(frames, panels)
    # 同じ段で長文コマの方が短文コマより広く、面積も大きい
    assert weighted[0].width > weighted[1].width
    assert weighted[0].width * weighted[0].height > \
        weighted[1].width * weighted[1].height
    for frame in weighted:
        assert 0 <= frame.x and frame.x + frame.width <= 1200
        assert 0 <= frame.y and frame.y + frame.height <= 1600


def test_bubble_autosizing_long_text_keeps_readable_font():
    from backend.app.lettering import _bubble_box_size
    short_w, short_h, short_font, _, _ = _bubble_box_size("うん", 540, 480, "normal")
    long_text = "あの日の約束を覚えている？あれから十年経ったけれど、私はずっと忘れていなかったんだ。"
    long_w, long_h, long_font, _, _ = _bubble_box_size(long_text, 540, 480, "normal")
    assert long_w * long_h > short_w * short_h
    assert long_font >= 16
    assert long_w <= int(540 * 0.78) + 1


def test_fit_centering_keeps_face_and_hair():
    from backend.app.layout import _fit_centering, _fit_transform
    source = Image.new("RGB", (832, 832), "gray")
    # 顔が上寄り（top=0.05）。横長枠でも髪余白込みで窓に入る。
    faces = [(0.4, 0.05, 0.6, 0.25)]
    _cx, cy = _fit_centering(source, 630, 310, faces)
    _sx, _ox, offset_y = _fit_transform(source, 630, 310, faces)
    visible = 310 / 630
    assert offset_y <= 0.05  # 顔の上端より窓が上から始まる
    assert offset_y + visible >= 0.25
    # 顔なしは従来の既定中心
    assert _fit_centering(source, 630, 310, []) == (0.5, 0.35)


def test_breakout_without_rembg_degrades_to_normal_panel(monkeypatch):
    """rembgが無い環境でもページ合成が失敗せず通常コマで描く。

    実機で生成28分の後にレイアウトがrembg不足で失敗し、
    ジョブ全体が failed になった。
    """
    monkeypatch.setattr(layout, "detect_face_boxes", lambda image: [])
    monkeypatch.setattr(layout, "_load_background_removal",
                        lambda: (None, None))
    scenario = {
        "title": "",
        "pages": [{
            "panels": [
                {"size": "normal",
                 "effect": "breakout" if index == 0 else "none",
                 "dialogue": [], "sfx": ""}
                for index in range(5)
            ],
        }],
    }
    with TemporaryDirectory() as directory:
        root = Path(directory)
        panel_path = root / "panel.png"
        output_path = root / "page.png"
        Image.new("RGB", (512, 512), "#ff0000").save(panel_path)
        render_generated_page(
            scenario, "",
            [{"panel_no": 1, "image_path": str(panel_path)}],
            output_path,
        )
        assert output_path.exists()


def _long_dialogue_panels():
    return [
        {"dialogue": [{"text": "あ" * 70, "speaker": "春樹"}]},
        {"dialogue": [{"text": "うん", "speaker": "蒼音"}]},
        {"dialogue": [{"text": "そうだね", "speaker": "春樹"}]},
        {"dialogue": []},
        {"dialogue": [{"text": "ありがとう", "speaker": "蒼音"}]},
    ]


def test_layout_proposals_returns_three_with_metrics():
    from backend.app.layout import layout_proposals
    proposals = layout_proposals(_long_dialogue_panels())
    assert [p["id"] for p in proposals] == ["A", "B", "C"]
    for proposal in proposals:
        assert len(proposal["frames"]) == 5
        metrics = proposal["metrics"]
        assert 0 <= metrics["max_occupancy"] <= 1
        assert metrics["reading_order_score"] == 100.0
        assert metrics["face_cover"] == "unknown"


def test_layout_proposal_b_gives_long_dialogue_full_width():
    from backend.app.layout import frames_for_proposal, layout_proposals
    panels = _long_dialogue_panels()
    frames_b = frames_for_proposal(panels, "", "B")
    frames_a = frames_for_proposal(panels, "", "A")
    assert frames_b[0].width > frames_a[0].width
    assert frames_b[0].width >= 1100  # 全幅1段
    proposals = {p["id"]: p for p in layout_proposals(panels)}
    assert proposals["B"]["recommended"] is True
    assert (proposals["B"]["metrics"]["max_occupancy"]
            < proposals["A"]["metrics"]["max_occupancy"])


def test_layout_proposal_recommended_a_without_long_dialogue():
    from backend.app.layout import recommended_proposal
    panels = [{"dialogue": [{"text": "やあ"}]} for _ in range(5)]
    assert recommended_proposal(panels) == "A"


def test_layout_proposal_c_maximizes_featured_panel():
    from backend.app.layout import frames_for_proposal
    panels = _long_dialogue_panels()
    panels[4]["size"] = "large"
    frames_c = frames_for_proposal(panels, "", "C")
    frames_a = frames_for_proposal(panels, "", "A")
    area_c = frames_c[4].width * frames_c[4].height
    area_a = frames_a[4].width * frames_a[4].height
    assert area_c >= area_a
