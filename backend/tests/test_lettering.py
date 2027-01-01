import sys
from types import SimpleNamespace

from PIL import Image

from backend.app import lettering


def test_anime_face_detector_normalizes_yolo_boxes(monkeypatch, tmp_path):
    model_path = tmp_path / "animeface.pt"
    model_path.touch()
    observed = {}

    class Boxes:
        class Coordinates:
            def cpu(self):
                return self

            def tolist(self):
                return [[20, 10, 180, 90]]

        xyxy = Coordinates()

    class FakeModel:
        def predict(self, source, conf, verbose):
            observed.update({"source": source, "conf": conf, "verbose": verbose})
            return [SimpleNamespace(boxes=Boxes())]

    monkeypatch.setitem(
        sys.modules,
        "ultralytics",
        SimpleNamespace(YOLO=lambda path: FakeModel()),
    )
    monkeypatch.setenv("MANGA_FACE_MODEL", str(model_path))
    monkeypatch.setenv("MANGA_FACE_CONFIDENCE", "0.65")
    monkeypatch.setattr(lettering, "_ANIMEFACE_MODEL", None)
    monkeypatch.setattr(lettering, "_ANIMEFACE_MODEL_PATH", "")
    image = Image.new("RGB", (200, 100))

    assert lettering.detect_face_boxes(image) == [(0.1, 0.1, 0.9, 0.9)]
    assert observed == {"source": image, "conf": 0.65, "verbose": False}


def test_anime_face_detector_missing_model_falls_back_to_no_faces(monkeypatch, tmp_path):
    missing_model = tmp_path / "missing.pt"
    monkeypatch.setitem(
        sys.modules,
        "ultralytics",
        SimpleNamespace(YOLO=lambda path: object()),
    )
    monkeypatch.setenv("MANGA_FACE_MODEL", str(missing_model))
    monkeypatch.setattr(lettering, "_ANIMEFACE_MODEL", None)
    monkeypatch.setattr(lettering, "_ANIMEFACE_MODEL_PATH", "")

    # 顔検出モデルがなくてもレンダリングを止めず、顔なし配置に落とす
    assert lettering.detect_face_boxes(Image.new("RGB", (10, 10))) == []



def test_face_overlap_never_chosen_when_free_candidate_exists():
    from backend.app.lettering import choose_dialogue_position
    face = (451, 390, 517, 454)
    pos = choose_dialogue_position(
        (0, 0, 540, 730), 161, 111, [face],
        reading_index=0, reading_count=3, speaker_face=face)
    overlap_x = max(0, min(pos[0] + 161, face[2]) - max(pos[0], face[0]))
    overlap_y = max(0, min(pos[1] + 111, face[3]) - max(pos[1], face[1]))
    assert overlap_x * overlap_y == 0


def test_split_face_pair_detected_and_two_people_not_flagged():
    from backend.app.lettering import audit_split_faces
    split = [(100, 100, 145, 220), (147, 102, 192, 222)]
    assert any(w["code"] == "split_face" for w in audit_split_faces(split, 1, 540))
    two_people = [(80, 100, 180, 240), (320, 100, 420, 240)]
    assert not any(w["code"] == "split_face"
                   for w in audit_split_faces(two_people, 2, 540))


def test_split_screen_divider_detected_and_normal_panel_not_flagged():
    from PIL import Image, ImageDraw
    from backend.app.lettering import audit_split_screen
    split = Image.new("RGB", (512, 512), "white")
    draw = ImageDraw.Draw(split)
    draw.rectangle([250, 0, 258, 512], fill="black")
    draw.ellipse([60, 120, 200, 300], outline="black", width=4)
    draw.ellipse([320, 120, 460, 300], outline="black", width=4)
    assert any(w["code"] == "split_screen" for w in audit_split_screen(split))
    normal = Image.new("RGB", (512, 512), "white")
    draw = ImageDraw.Draw(normal)
    draw.ellipse([150, 80, 360, 320], outline="black", width=4)
    draw.rectangle([0, 420, 512, 512], fill=(200, 200, 200))
    assert audit_split_screen(normal) == []


def test_bubble_font_floor_and_metrics():
    from backend.app.lettering import _bubble_box_size, bubble_metrics
    long_text = "あ" * 80
    _w, _h, font_size, _f, _t = _bubble_box_size(long_text, 400, 500, "normal")
    assert font_size >= 16
    metrics = bubble_metrics(
        [{"text": long_text, "bubble": "normal"}], 400, 500)
    assert metrics["min_font_size"] >= 16
    assert metrics["occupancy"] > 0
    short = bubble_metrics([{"text": "うん", "bubble": "normal"}], 540, 730)
    assert short["overcrowded"] is False
    assert short["min_font_size"] == 22


def test_audit_split_screen_ignores_stairs_background():
    from PIL import Image, ImageDraw
    from backend.app.lettering import audit_split_screen
    stairs = Image.new("RGB", (512, 512), (210, 210, 210))
    draw = ImageDraw.Draw(stairs)
    for y in range(60, 512, 64):
        draw.rectangle([0, y, 512, y + 6], fill="black")
    assert audit_split_screen(stairs) == []


def test_wavy_collapse_detected_and_normal_not_flagged():
    """左右対称の波状崩壊を検出し、通常コマは誤検出しない。"""
    import math
    from PIL import Image, ImageDraw
    from backend.app.lettering import audit_wavy_collapse
    # symmetric wavy bands (hair-mass collapse)
    img = Image.new("L", (512, 288), 240)
    px = img.load()
    for y in range(288):
        for x in range(512):
            v = 120 + 110 * math.sin(y / 2.0 + 2.5 * math.sin(abs(x - 256) / 60.0))
            px[x, y] = int(max(0, min(255, v)))
    assert audit_wavy_collapse(img.convert("RGB"))
    # normal asymmetric panel: one character left, background right
    img2 = Image.new("RGB", (512, 288), (230, 230, 230))
    d = ImageDraw.Draw(img2)
    d.ellipse([60, 40, 220, 240], fill=(40, 40, 40))
    d.ellipse([100, 100, 180, 210], fill=(245, 245, 245))
    d.rectangle([340, 60, 480, 260], fill=(180, 180, 180))
    assert audit_wavy_collapse(img2) == []


def test_stripe_collapse_detected_and_normal_not_flagged():
    """横縞崩壊を検出し、通常コマ・流れる髪は誤検出しない。"""
    from PIL import Image, ImageDraw
    from backend.app.lettering import audit_stripe_collapse
    # fine horizontal stripes over the whole panel
    img = Image.new("RGB", (512, 288), (240, 240, 240))
    d = ImageDraw.Draw(img)
    for y in range(0, 288, 6):
        d.rectangle([0, y, 512, y + 2], fill=(20, 20, 20))
    assert audit_stripe_collapse(img)
    # normal panel
    img2 = Image.new("RGB", (512, 288), (230, 230, 230))
    d2 = ImageDraw.Draw(img2)
    d2.ellipse([60, 40, 220, 240], fill=(40, 40, 40))
    d2.ellipse([100, 100, 180, 210], fill=(245, 245, 245))
    assert audit_stripe_collapse(img2) == []
    # flowing horizontal hair bands (wide panel) must not be flagged
    img3 = Image.new("RGB", (512, 288), (220, 220, 220))
    d3 = ImageDraw.Draw(img3)
    for y in range(30, 260, 26):
        d3.rectangle([40, y, 500, y + 14], fill=(30, 30, 30))
    d3.ellipse([180, 60, 320, 240], fill=(245, 245, 245))
    assert audit_stripe_collapse(img3) == []


def test_audit_oversized_face_solo_wide_shot():
    from backend.app.lettering import audit_oversized_face
    # 実機wide_shot単独の巨大髪寄り（顔 高さ65%・幅37%）を落とす
    giant = [(256, 110, 635, 484)]
    warnings = audit_oversized_face(giant, 1, 1024, 576, "wide_shot")
    assert [w["code"] for w in warnings] == ["oversized_face"]
    # 正常なバストアップ（高さ33%・幅27%）は通す
    normal = [(235, 213, 512, 403)]
    assert audit_oversized_face(normal, 1, 1024, 576, "wide_shot") == []
    # 2人コマの寄りは対象外
    assert audit_oversized_face(giant, 2, 1024, 576, "wide_shot") == []
    # close_up_eyesはバストアップまで許容し、目だけの巨大寄りを落とす
    bust = [(205, 155, 666, 564)]
    assert audit_oversized_face(bust, 1, 1024, 576, "close_up_eyes") == []
    eye_only = [(100, 20, 900, 560)]
    warnings = audit_oversized_face(eye_only, 1, 1024, 576, "close_up_eyes")
    assert [w["code"] for w in warnings] == ["oversized_face"]


def test_audit_hair_mass_dark_dominant_small_face():
    from PIL import Image, ImageDraw
    from backend.app.lettering import audit_hair_mass
    # 暗部64%・顔面積7%の髪塊コマ（実機校正値）
    image = Image.new("RGB", (1024, 576), (30, 30, 30))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 400, 1024, 576], fill=(220, 220, 220))
    small_face = [(41, 23, 266, 202)]
    warnings = audit_hair_mass(image, small_face, 1024, 576, "over_shoulder")
    assert [w["code"] for w in warnings] == ["hair_mass"]
    # 暗部が多くても顔が大きければ巨大寄り監査側の担当で、ここでは通す
    big_face = [(100, 50, 700, 500)]
    assert audit_hair_mass(image, big_face, 1024, 576, "over_shoulder") == []
    # 明るい通常コマは通す
    bright = Image.new("RGB", (1024, 576), (210, 210, 210))
    assert audit_hair_mass(bright, small_face, 1024, 576, "over_shoulder") == []


def test_sanitize_text_removes_tofu_characters():
    from backend.app.lettering import sanitize_text
    # 半角カナは全角化、絵文字・記号は豆腐回避のため置換/除去
    assert sanitize_text("ﾀｯ") == "タッ"
    assert "♡" not in sanitize_text("好き♡")
    assert sanitize_text("待って…") == "待って…"
    assert sanitize_text("蒼音？") == "蒼音？"
    assert "\U0001f600" not in sanitize_text("\U0001f600")
