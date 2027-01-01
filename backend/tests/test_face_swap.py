import base64
import io
import json

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend.app import face_swap, main


def synthetic_page():
    """茶髪・青目の顔2件＋白い吹き出しのある合成ページ。"""
    img = Image.new("RGB", (800, 600), (210, 210, 210))
    d = ImageDraw.Draw(img)
    d.rectangle([20, 20, 780, 580], outline=(0, 0, 0), width=4)
    faces = []
    for cx in (220, 560):
        # hair (brown, with dark shadow strands)
        d.rectangle([cx - 90, 90, cx + 90, 330], fill=(107, 70, 48))
        d.rectangle([cx - 90, 90, cx - 55, 330], fill=(52, 34, 22))
        # face skin
        d.ellipse([cx - 62, 150, cx + 62, 330], fill=(250, 220, 195))
        # blue eyes
        d.ellipse([cx - 42, 215, cx - 14, 243], fill=(46, 127, 216))
        d.ellipse([cx + 14, 215, cx + 42, 243], fill=(46, 127, 216))
        faces.append(face_swap.Rect(cx - 95, 85, cx + 95, 335))
    # speech balloon (pure white) overlapping the first head rect edge
    d.ellipse([300, 60, 470, 190], fill=(255, 255, 255),
              outline=(0, 0, 0), width=3)
    d.text((360, 115), "hello", fill=(0, 0, 0))
    return img, faces


def test_parse_color_and_presets():
    assert face_swap.parse_color("#e8c476") == (232, 196, 118)
    assert face_swap.parse_color("rgb(1, 2, 3)") == (1, 2, 3)
    assert "blonde_red" in face_swap.PRESETS


def test_apply_face_swap_unified_and_protected():
    img, faces = synthetic_page()
    result = face_swap.apply_face_swap(img, faces, "#e8c476", "#c81e2b")
    m = result.metrics
    assert m["faces"] == 2
    assert m["hair_px"] > 1000 and m["eye_px"] > 100
    assert m["outside_unchanged_ratio"] == 1.0
    assert m["protected_changed_px"] == 0
    # 統一性: 顔ごとの髪平均色の差が小さい
    assert m["hair_dispersion"]["max_pair_dist"] < 40
    # 髪は金髪寄り（赤が青より強い）、目は赤寄り
    hair_mean = m["hair_dispersion"]["means"][0]
    eye_mean = m["eye_dispersion"]["means"][0]
    assert hair_mean[0] > hair_mean[2] + 40
    assert eye_mean[0] > eye_mean[2] + 40


def test_apply_face_swap_requires_faces():
    img, _ = synthetic_page()
    try:
        face_swap.apply_face_swap(img, [], "#e8c476", "#c81e2b")
        raise AssertionError("should raise")
    except ValueError:
        pass


def test_extract_reference_attributes():
    img, _ = synthetic_page()
    attrs = face_swap.extract_reference_attributes(img)
    assert attrs["hair_color"] is not None
    assert attrs["hair_px"] > 0


def test_expand_face_to_head_includes_hair():
    rect = face_swap.expand_face_to_head((0.4, 0.3, 0.6, 0.55), (1000, 1000))
    assert rect.y0 < 300 and rect.y1 > 550
    assert rect.source == "yolo"


class FakeDatabase:
    def __init__(self, page_path):
        self.page_path = str(page_path)
        self.jobs = {}

    def get_work(self, work_id):
        return {"id": work_id, "scenario_json": {"pages": [{"panels": []}]}}

    def get_page(self, work_id, page_no):
        return {"page_no": page_no, "template_id": "dynamic-5",
                "image_path": self.page_path}

    def create_job(self, work_id, kind):
        job = {"id": "job-fs", "work_id": work_id, "kind": kind,
               "status": "queued"}
        self.jobs[job["id"]] = job
        return job

    def update_job(self, job_id, status, progress=0, error=None):
        self.jobs[job_id].update(status=status, progress=progress,
                                 error=error)

    def save_page(self, work_id, page_no, template_id, image_path):
        return {"page_no": page_no, "template_id": template_id,
                "image_path": image_path}


def test_face_swap_api_flow(tmp_path, monkeypatch):
    img, faces = synthetic_page()
    page_path = tmp_path / "page-1.png"
    img.save(page_path)
    database = FakeDatabase(page_path)
    monkeypatch.setattr(main, "database", database)
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    queued = []
    monkeypatch.setattr(main.job_queue, "submit", queued.append)
    client = TestClient(main.app)

    presets = client.get("/api/face-swap/presets")
    assert presets.status_code == 200
    assert "blonde_red" in presets.json()["presets"]

    saved = client.put("/api/works/w1/face-swap/faces", json={
        "page_no": 1, "faces": [f.to_dict() for f in faces]})
    assert saved.status_code == 200
    assert len(saved.json()["faces"]) == 2

    started = client.post("/api/works/w1/face-swap", json={
        "page_no": 1, "preset": "blonde_red"})
    assert started.status_code == 200
    assert len(queued) == 1
    queued[0]()  # ジョブを同期実行
    assert database.jobs["job-fs"]["status"] == "done"

    result = client.get("/api/works/w1/face-swap/result?page_no=1")
    assert result.status_code == 200
    metrics = result.json()["metrics"]
    assert metrics["protected_changed_px"] == 0
    assert metrics["outside_unchanged_ratio"] == 1.0

    image = client.get("/api/works/w1/face-swap/image?page_no=1")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"


def test_face_swap_reference_api(tmp_path, monkeypatch):
    img, _ = synthetic_page()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    monkeypatch.setattr(main, "database", FakeDatabase(tmp_path / "p.png"))
    response = TestClient(main.app).post(
        "/api/works/w1/face-swap/reference",
        json={"reference_image_base64": b64})
    assert response.status_code == 200
    assert response.json()["hair_color"] is not None


def test_apply_face_swap_on_monochrome_page():
    img = Image.new("RGB", (600, 500), (225, 225, 225))
    d = ImageDraw.Draw(img)
    d.rectangle([15, 15, 585, 485], outline=(0, 0, 0), width=4)
    d.rectangle([180, 70, 420, 320], fill=(35, 35, 35))  # black hair
    d.ellipse([215, 140, 385, 320], fill=(245, 245, 245))  # face
    d.ellipse([250, 205, 285, 240], fill=(20, 20, 20))  # dark eyes
    d.ellipse([320, 205, 355, 240], fill=(20, 20, 20))
    d.ellipse([430, 60, 560, 160], fill=(255, 255, 255),
              outline=(0, 0, 0), width=3)
    faces = [face_swap.Rect(175, 65, 425, 325)]
    result = face_swap.apply_face_swap(img, faces, "#f2a7c3", "#1e9e6a")
    assert result.metrics["hair_px"] > 1000
    assert result.metrics["eye_px"] > 100
    assert result.metrics["protected_changed_px"] == 0
    assert result.metrics["outside_unchanged_ratio"] == 1.0


def test_bright_hair_recolored_and_skin_kept():
    """白髪（明るい無彩色）も染まり、顔中央の肌は変わらない。"""
    img = Image.new("RGB", (600, 500), (235, 235, 235))
    d = ImageDraw.Draw(img)
    d.rectangle([20, 20, 580, 480], outline=(0, 0, 0), width=4)
    # bright (silver) hair with darker strands, enclosed by lineart
    d.rectangle([170, 80, 430, 380], fill=(205, 205, 210),
                outline=(30, 30, 30), width=3)
    for x in range(190, 430, 36):
        d.line([x, 85, x - 18, 375], fill=(120, 120, 128), width=5)
    # skin face in the centre
    d.ellipse([225, 170, 375, 380], fill=(250, 220, 195),
              outline=(30, 30, 30), width=2)
    d.ellipse([255, 245, 285, 272], fill=(40, 40, 46))
    d.ellipse([318, 245, 348, 272], fill=(40, 40, 46))
    faces = [face_swap.Rect(165, 75, 435, 385)]
    result = face_swap.apply_face_swap(img, faces, "#f2a7c3", "#1e9e6a")
    out = np.asarray(result.image).astype(int)
    # hair top became pinkish (red channel clearly above blue)
    hair_px = out[100, 300]
    assert hair_px[0] - hair_px[2] > 25, hair_px
    # cheek skin unchanged
    assert tuple(out[330, 300]) == (250, 220, 195)
    assert result.metrics["protected_changed_px"] == 0
    assert result.metrics["outside_unchanged_ratio"] == 1.0


def test_dark_background_not_recolored_but_hair_is():
    """暗い背景帯は髪色に誤変換せず、囲まれた黒髪は染まる。"""
    img = Image.new("RGB", (600, 500), (40, 40, 44))  # dark background
    d = ImageDraw.Draw(img)
    d.rectangle([15, 15, 585, 485], outline=(0, 0, 0), width=4)
    # black hair mass enclosed by lineart, rounded top (corners are bg)
    d.ellipse([190, 80, 410, 360], fill=(25, 25, 25),
              outline=(0, 0, 0), width=3)
    d.ellipse([230, 170, 370, 340], fill=(245, 245, 245))
    d.ellipse([258, 230, 288, 262], fill=(20, 20, 20))
    d.ellipse([315, 230, 345, 262], fill=(20, 20, 20))
    faces = [face_swap.Rect(180, 70, 420, 370)]
    result = face_swap.apply_face_swap(img, faces, "#f2a7c3", "#1e9e6a")
    out = np.asarray(result.image).astype(int)
    # hair top became pinkish
    assert out[105, 300][0] - out[105, 300][2] > 20, out[105, 300]
    # background corners inside the head rect stayed dark neutral
    for y, x in ((80, 190), (80, 410), (95, 200)):
        px = out[y, x]
        assert abs(int(px[0]) - int(px[2])) <= 8, (y, x, px)
    assert result.metrics["outside_unchanged_ratio"] == 1.0


def test_bottom_clothing_not_recolored_but_hair_is():
    """頭矩形下部の暗い服・背景は誤変換せず、黒髪は染まる。"""
    img = Image.new("RGB", (600, 500), (225, 225, 225))
    d = ImageDraw.Draw(img)
    d.rectangle([15, 15, 585, 485], outline=(0, 0, 0), width=4)
    d.ellipse([190, 60, 410, 330], fill=(25, 25, 25),
              outline=(0, 0, 0), width=3)  # black hair
    d.ellipse([230, 150, 370, 320], fill=(245, 245, 245))  # face
    d.ellipse([258, 210, 288, 242], fill=(20, 20, 20))
    d.ellipse([315, 210, 345, 242], fill=(20, 20, 20))
    # dark clothing block in the lower side strip of the head rect
    d.rectangle([180, 330, 420, 470], fill=(45, 45, 48))
    faces = [face_swap.Rect(180, 55, 420, 475)]
    result = face_swap.apply_face_swap(img, faces, "#f2a7c3", "#1e9e6a")
    out = np.asarray(result.image).astype(int)
    assert out[85, 300][0] - out[85, 300][2] > 20, out[85, 300]
    for y, x in ((400, 200), (400, 400), (450, 300)):
        px = out[y, x]
        assert abs(int(px[0]) - int(px[2])) <= 8, (y, x, px)
    assert result.metrics["outside_unchanged_ratio"] == 1.0


def test_overlapping_giant_rect_no_double_conversion():
    """巨大顔と通常顔の矩形が重なっても二重変換の矩形境目が出ない。"""
    mask = np.zeros((400, 600), bool)
    mask[50:350, 50:550] = True
    giant = face_swap.Rect(50, 50, 550, 350)
    normal = face_swap.Rect(350, 100, 550, 300)
    groups = face_swap._face_masks(mask, [giant, normal])
    # 全ピクセルがちょうど1つの顔に割り当てられる（重複・欠落なし）
    total = sum(int(g.sum()) for g in groups)
    assert total == int(mask.sum())
    overlap = int((groups[0] & groups[1]).sum())
    assert overlap == 0
    # 通常顔の中心付近は通常顔側、巨大顔の中心付近は巨大顔側
    assert groups[1][200, 450]
    assert groups[0][200, 300]


def test_giant_dark_hair_filling_corners_still_recolored():
    """巨大寄りの暗髪が頭矩形の上両角を埋めても背景と誤判定しない。"""
    img = Image.new("RGB", (600, 500), (225, 225, 225))
    d = ImageDraw.Draw(img)
    d.rectangle([15, 15, 585, 485], outline=(0, 0, 0), width=4)
    # giant dark hair mass: fills top corners ~60%, face cut out below
    d.rectangle([185, 60, 415, 330], fill=(25, 25, 25))
    d.ellipse([230, 170, 370, 340], fill=(245, 245, 245))
    d.ellipse([258, 230, 288, 262], fill=(20, 20, 20))
    d.ellipse([315, 230, 345, 262], fill=(20, 20, 20))
    faces = [face_swap.Rect(180, 55, 420, 475)]
    result = face_swap.apply_face_swap(img, faces, "#f2a7c3", "#1e9e6a")
    out = np.asarray(result.image).astype(int)
    # hair top and corner area became pinkish
    for y, x in ((85, 300), (95, 235), (95, 365)):
        assert out[y, x][0] - out[y, x][2] > 20, (y, x, out[y, x])
    assert result.metrics["outside_unchanged_ratio"] == 1.0
    assert result.metrics["protected_changed_px"] == 0


def test_hair_zone_is_elliptical_not_rectangular():
    face = face_swap.Rect(100, 100, 300, 400)
    zone = face_swap._hair_zone((500, 400), [face])
    # 頭頂中央は入る、上両角は入らない（矩形ゾーンでは入っていた）
    assert zone[130, 200]
    assert not zone[105, 105] and not zone[105, 295]
    # 下部の中央（顔・服）は入らず、側帯の髪は入る
    assert not zone[370, 200]
    assert zone[370, 108] and zone[370, 292]
    # 水平な直線切りにならない: 中央と端でゾーン下端の高さが違う
    col_center = np.nonzero(zone[:, 200])[0].max()
    col_edge = np.nonzero(zone[:, 130])[0].max()
    assert col_center != col_edge


def test_feather_alpha_softens_mask_edge():
    mask = np.zeros((200, 200), bool)
    mask[50:150, 50:150] = True
    face = face_swap.Rect(40, 40, 160, 160)
    alpha = face_swap._feather_alpha(mask, [face])
    assert alpha[100, 100] == 1.0          # 内側は全面変換
    assert 0 < alpha[100, 149] < 1.0       # 縁は中間
    assert alpha[100, 170] == 0            # 遠くは無変換


def test_smooth_bright_background_halo_not_recolored():
    """線画の少ない大きな灰色背景（ハロー）は明るい髪にしない。"""
    img = Image.new("RGB", (600, 500), (190, 190, 190))
    d = ImageDraw.Draw(img)
    d.rectangle([15, 15, 585, 485], outline=(0, 0, 0), width=4)
    # bright hair with dark strands, enclosed by lineart
    d.ellipse([210, 90, 390, 330], fill=(235, 235, 235),
              outline=(0, 0, 0), width=3)
    for x in range(225, 385, 12):
        d.line([x, 100, x - 8, 300], fill=(30, 30, 30), width=3)
    d.ellipse([245, 170, 355, 320], fill=(245, 245, 245))
    faces = [face_swap.Rect(120, 30, 480, 430)]
    result = face_swap.apply_face_swap(img, faces, "#f2a7c3", "#1e9e6a")
    out = np.asarray(result.image).astype(int)
    # background above the head stays neutral gray (no pink halo)
    px = out[60, 300]
    assert abs(int(px[0]) - int(px[2])) <= 10, px
    assert result.metrics["outside_unchanged_ratio"] == 1.0
    assert result.metrics["protected_changed_px"] == 0
