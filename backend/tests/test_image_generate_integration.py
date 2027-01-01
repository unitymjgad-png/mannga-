from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from backend.app import image_generate


class FakeGenerator:
    def __init__(self, device):
        self.device = device
        self.seed = None

    def manual_seed(self, seed):
        self.seed = seed
        return self


class FakeTorch:
    float16 = "float16"
    bfloat16 = "bfloat16"
    float32 = "float32"

    class cuda:
        @staticmethod
        def is_available():
            return False

    class backends:
        class mps:
            @staticmethod
            def is_available():
                return False

    Generator = FakeGenerator


class FakePipeline:
    def __init__(self):
        self.calls = []
        self.adapters = []
        self.to_device = None
        self.attention_slicing = False

    @classmethod
    def from_single_file(cls, path, **kwargs):
        instance = cls()
        instance.loaded = ("single_file", path, kwargs)
        return instance

    @classmethod
    def from_pretrained(cls, path, **kwargs):
        instance = cls()
        instance.loaded = ("repo", path, kwargs)
        return instance

    def to(self, device):
        self.to_device = device
        return self

    def enable_attention_slicing(self):
        self.attention_slicing = True

    def load_lora_weights(self, path, adapter_name, **kwargs):
        self.adapters.append((path, adapter_name, kwargs))

    def set_adapters(self, names, adapter_weights):
        self.adapters.append((names, adapter_weights))

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(images=[Image.new("RGB", (16, 16), "white")])


def test_load_pipeline_uses_single_file_and_applies_lora(tmp_path):
    checkpoint = tmp_path / "checkpoint.safetensors"
    checkpoint.touch()
    lora = tmp_path / "style.safetensors"
    lora.touch()

    pipeline = image_generate.load_image_pipeline(
        str(checkpoint), "float32", FakePipeline, str(lora), 0.6
    )

    assert pipeline.loaded[0] == "single_file"
    assert pipeline.adapters == [(str(lora), "yumi", {}), (["yumi"], [0.6])]


def test_lora_directory_passes_weight_name_for_offline(tmp_path):
    # 自前学習LoRAはディレクトリ出力。オフラインではweight_name必須
    checkpoint = tmp_path / "checkpoint.safetensors"
    checkpoint.touch()
    lora_dir = tmp_path / "lora-reunion"
    lora_dir.mkdir()
    (lora_dir / "pytorch_lora_weights.safetensors").touch()

    pipeline = image_generate.load_image_pipeline(
        str(checkpoint), "float32", FakePipeline, str(lora_dir), 0.8
    )

    assert pipeline.adapters[0] == (
        str(lora_dir), "yumi",
        {"weight_name": "pytorch_lora_weights.safetensors"},
    )


def test_load_pipeline_uses_diffusers_repository_id():
    pipeline = image_generate.load_image_pipeline(
        "stabilityai/stable-diffusion-xl-base-1.0", "float32", FakePipeline
    )

    assert pipeline.loaded[0] == "repo"
    assert pipeline.loaded[1] == "stabilityai/stable-diffusion-xl-base-1.0"


def test_load_pipeline_rejects_bad_lora_weight_before_model_loading():
    class MustNotLoad:
        @classmethod
        def from_pretrained(cls, *args, **kwargs):
            raise AssertionError("pipeline should not be loaded")

    with pytest.raises(ValueError, match="0から1"):
        image_generate.load_image_pipeline("repo/model", "float32", MustNotLoad, lora_weight=1.1)


def test_load_pipeline_rejects_enabled_lora_without_path_before_model_loading():
    class MustNotLoad:
        @classmethod
        def from_pretrained(cls, *args, **kwargs):
            raise AssertionError("pipeline should not be loaded")

    with pytest.raises(ValueError, match="MANGA_LORA_PATH"):
        image_generate.load_image_pipeline("repo/model", "float32", MustNotLoad, lora_weight=0.5)


def test_generate_selected_panel_uses_seed_prompt_and_writes_png(tmp_path):
    work = {
        "scenario_json": {"pages": [{"panels": [
            {"image_description_en": "unused panel"},
            {"image_description_en": "rainy street, dramatic lighting"},
        ]}]}
    }
    pipeline_instances = []

    class RecordingPipeline(FakePipeline):
        @classmethod
        def from_pretrained(cls, path, **kwargs):
            instance = cls()
            instance.loaded = ("repo", path, kwargs)
            pipeline_instances.append(instance)
            return instance

    output = image_generate.generate_panel_images(
        work,
        output_dir=tmp_path,
        seed=123,
        panel_no=2,
        torch_module=FakeTorch,
        pipeline_class=RecordingPipeline,
        translator=lambda value: value,
        environ={"MANGA_IMAGE_MODEL": "repo/model"},
    )

    assert len(output["panels"]) == 1
    assert output["panels"][0]["panel_no"] == 2
    assert output["panels"][0]["seed"] == 124
    image_path = Path(output["panels"][0]["image_path"])
    assert image_path.name == "panel-2.png"
    with Image.open(image_path) as image:
        assert image.format == "PNG"
    pipeline = pipeline_instances[0]
    assert "rainy street, dramatic lighting" in pipeline.calls[0]["prompt"]
    assert pipeline.calls[0]["generator"].seed == 124
    # コマ枠の縦横比に合わせた解像度バケットで生成する（正方形固定ではない）
    # 候補生成は等倍（SDXLネイティブ）。拡大は採用候補へのhiresで行う。
    assert pipeline.calls[0]["width"] % 8 == 0
    assert pipeline.calls[0]["width"] <= 1024
    assert pipeline.calls[0]["height"] % 8 == 0
    assert pipeline.calls[0]["height"] > pipeline.calls[0]["width"]
    assert output["panels"][0]["base_width"] == pipeline.calls[0]["width"]
    assert pipeline.to_device == "cpu"
    assert pipeline.attention_slicing is True


def test_generate_rough_panel_uses_fast_sketch_prompt_and_separate_file(tmp_path):
    work = {
        "scenario_json": {"pages": [{"panels": [
            {"image_description_en": "adult friends meet at a station"},
        ]}]}
    }
    pipeline_instances = []

    class RecordingPipeline(FakePipeline):
        @classmethod
        def from_pretrained(cls, path, **kwargs):
            instance = cls()
            pipeline_instances.append(instance)
            return instance

    result = image_generate.generate_panel_images(
        work,
        output_dir=tmp_path,
        torch_module=FakeTorch,
        pipeline_class=RecordingPipeline,
        translator=lambda value: value,
        environ={"MANGA_IMAGE_MODEL": "repo/model"},
        stage="rough",
    )

    assert result["stage"] == "rough"
    image_path = Path(result["panels"][0]["image_path"])
    assert image_path.name == "panel-1-rough.png"
    with Image.open(image_path) as image:
        assert image.format == "PNG"
    call = pipeline_instances[0].calls[0]
    assert "loose monochrome manga pencil rough" in call["prompt"]
    assert call["num_inference_steps"] == 14
    assert call["negative_prompt"].startswith(image_generate.ROUGH_NEGATIVE_PROMPT)
    assert "full color" in call["negative_prompt"]


def test_generate_panel_rejects_unknown_stage():
    with pytest.raises(ValueError, match="rough/draft/line/final"):
        image_generate.generate_panel_images(
            {"scenario_json": {"pages": [{"panels": []}]}},
            output_dir="unused",
            torch_module=FakeTorch,
            pipeline_class=FakePipeline,
            translator=lambda value: value,
            environ={"MANGA_IMAGE_MODEL": "repo/model"},
            stage="preview",
        )


def test_generate_panel_rejects_missing_absolute_model_path(tmp_path):
    work = {"scenario_json": {"pages": [{"panels": [{"image_description_en": "test"}]}]}}

    with pytest.raises(FileNotFoundError, match="画像モデルが見つかりません"):
        image_generate.generate_panel_images(
            work,
            output_dir=tmp_path / "out",
            torch_module=FakeTorch,
            pipeline_class=FakePipeline,
            translator=lambda value: value,
            environ={"MANGA_IMAGE_MODEL": str(tmp_path / "not-found.safetensors")},
        )


def test_ip_adapter_config_requires_both_paths(tmp_path):
    assert image_generate.ip_adapter_config({}) is None
    assert image_generate.ip_adapter_config(
        {"MANGA_IP_ADAPTER_PATH": "/x.safetensors"}) is None
    adapter = tmp_path / "ip.safetensors"; adapter.touch()
    encoder = tmp_path / "encoder"; encoder.mkdir()
    config = image_generate.ip_adapter_config({
        "MANGA_IP_ADAPTER_PATH": str(adapter),
        "MANGA_IP_ADAPTER_ENCODER": str(encoder),
    })
    assert config["scale"] == 0.75
    with pytest.raises(ValueError, match="0から1"):
        image_generate.ip_adapter_config({
            "MANGA_IP_ADAPTER_PATH": str(adapter),
            "MANGA_IP_ADAPTER_ENCODER": str(encoder),
            "MANGA_IP_ADAPTER_SCALE": "2",
        })


def test_reference_image_prefers_design_then_output_dir(tmp_path):
    design_ref = tmp_path / "design.png"; design_ref.touch()
    scenario = {"character_designs": [
        {"name": "美咲", "reference_image": str(design_ref)}]}
    panel = {"characters": ["美咲", "健太"]}
    assert image_generate.reference_image_for_panel(
        panel, scenario, tmp_path, {}) == str(design_ref)
    (tmp_path / "reference-健太.png").touch()
    assert image_generate.reference_image_for_panel(
        {"characters": ["健太"]}, {}, tmp_path, {}) == str(
            tmp_path / "reference-健太.png")
    assert image_generate.reference_image_for_panel(
        {"characters": ["不明"]}, {}, tmp_path, {}) is None


def test_build_reference_prompt_includes_fixed_design():
    prompt = image_generate.build_reference_prompt(
        {"design": "bob hair, beige knit", "must_keep": "bob hair"})
    assert "solo" in prompt
    assert "(bob hair:1.25)" in prompt and "beige knit" in prompt
    assert "plain white background" in prompt


def test_color_mode_defaults_to_monochrome():
    assert image_generate.color_mode({}) == "monochrome"
    assert image_generate.color_mode({"MANGA_COLOR_MODE": "color"}) == "color"
    with pytest.raises(ValueError, match="monochromeかcolor"):
        image_generate.color_mode({"MANGA_COLOR_MODE": "sepia"})


def test_monochrome_prompt_and_finish():
    panel = {"image_description_en": "adult woman at a cafe", "characters": ["美咲"]}
    prompt = image_generate.build_panel_prompt(panel)
    assert "monochrome, grayscale" in prompt
    assert "no color" in prompt
    color_prompt = image_generate.build_panel_prompt(panel, mode="color")
    assert "monochrome" not in color_prompt
    finished = image_generate.apply_monochrome_finish(
        Image.new("RGB", (8, 8), (200, 30, 30)))
    pixel = finished.getpixel((0, 0))
    assert pixel[0] == pixel[1] == pixel[2]


def test_generate_reference_images_saves_per_character(tmp_path, monkeypatch):
    from PIL import Image as PILImage
    from backend.app import image_generate

    class FakeGenerator:
        def __init__(self, device=None):
            pass

        def manual_seed(self, seed):
            return self

    class FakeTorch:
        Generator = FakeGenerator
        float32 = "float32"
        cuda = None
        backends = None

    class FakeResult:
        images = [PILImage.new("RGB", (64, 96), "white")]

    class FakePipeline:
        def to(self, device):
            return self

        def enable_attention_slicing(self):
            pass

        def __call__(self, **kwargs):
            assert "solo" in kwargs["prompt"]
            return FakeResult()

    monkeypatch.setattr(
        image_generate, "load_image_pipeline",
        lambda *args, **kwargs: FakePipeline())
    work = {"scenario_json": {"character_designs": [
        {"name": "美咲", "design": "long black hair", "must_keep": "long black hair"},
        {"name": "健太", "design": "short hair", "must_keep": "short hair"},
    ]}}
    result = image_generate.generate_reference_images(
        work, tmp_path, torch_module=FakeTorch, pipeline_class=object,
        environ={})
    names = [item["name"] for item in result["references"]]
    assert names == ["美咲", "健太"]
    assert (tmp_path / "reference-美咲.png").is_file()
    assert (tmp_path / "reference-健太.png").is_file()


def test_crop_reference_image_face_upper_body():
    from PIL import Image as PILImage
    from backend.app.image_generate import crop_reference_image
    cropped = crop_reference_image(PILImage.new("RGB", (832, 1216), "white"))
    assert cropped.size[0] == cropped.size[1]
    assert cropped.size[0] <= 832


def test_reference_prompt_finished_clothed():
    from backend.app.image_generate import REFERENCE_NEGATIVE, build_reference_prompt
    prompt = build_reference_prompt({"design": "long hair", "must_keep": "long hair"})
    assert "fully clothed" in prompt
    assert "clean finished line art" in prompt
    assert "sketch" in REFERENCE_NEGATIVE


def test_reference_images_for_panel_collects_all_characters(tmp_path):
    (tmp_path / "reference-美咲.png").touch()
    (tmp_path / "reference-健太.png").touch()
    panel = {"characters": ["美咲", "健太"]}
    paths = image_generate.reference_images_for_panel(panel, {}, tmp_path)
    assert paths == [str(tmp_path / "reference-美咲.png"),
                     str(tmp_path / "reference-健太.png")]
    assert image_generate.reference_images_for_panel(
        {"characters": ["美咲", "不明"]}, {}, tmp_path) == [
            str(tmp_path / "reference-美咲.png")]


def test_composite_reference_images_side_by_side():
    from PIL import Image
    red = Image.new("RGB", (832, 1216), "red")
    blue = Image.new("RGB", (832, 1216), "blue")
    composite = image_generate.composite_reference_images([red, blue])
    assert composite.size == (1024, 512)
    assert composite.getpixel((10, 10))[0] > 200
    assert composite.getpixel((1000, 10))[2] > 200
    single = image_generate.composite_reference_images([red])
    assert single.size[0] == single.size[1]


def test_multi_reference_scale_is_weaker():
    assert image_generate.multi_reference_scale({}, 0.75) == 0.45
    assert image_generate.multi_reference_scale({}, 0.4) == 0.24
    assert image_generate.multi_reference_scale(
        {"MANGA_IP_ADAPTER_MULTI_SCALE": "0.5"}, 0.75) == 0.5
    assert image_generate.multi_reference_scale(
        {"MANGA_IP_ADAPTER_MULTI_SCALE": "bad"}, 0.75) == 0.45


def test_candidate_count_env():
    from backend.app.image_generate import candidate_count
    assert candidate_count({}) == 1
    assert candidate_count({"MANGA_CANDIDATES": "3"}) == 3
    assert candidate_count({"MANGA_CANDIDATES": "99"}) == 6
    assert candidate_count({"MANGA_CANDIDATES": "x"}) == 1
    assert candidate_count({"MANGA_CANDIDATES": "0"}) == 1


def test_score_candidate_flat_tone_penalized():
    from PIL import Image
    from backend.app.image_generate import score_candidate_image
    flat = Image.new("RGB", (256, 256), "white")
    result = score_candidate_image(flat, expected_count=0)
    assert result["score"] <= 80
    assert "flat_tone" in result["warnings"]


def test_score_candidate_contrast_image_not_flat():
    from PIL import Image, ImageDraw
    from backend.app.image_generate import score_candidate_image
    image = Image.new("RGB", (256, 256), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle([40, 40, 120, 200], fill="black")
    result = score_candidate_image(image, expected_count=0)
    assert "flat_tone" not in result["warnings"]


def test_hair_tone_penalty_light_vs_dark():
    from PIL import Image
    from backend.app.image_generate import hair_tone_penalty
    boxes = [(100, 100, 200, 220)]
    light = Image.new("RGB", (400, 400), (220, 220, 220))
    dark = Image.new("RGB", (400, 400), (30, 30, 30))
    prompt = "(light-toned long hair:1.25)"
    assert hair_tone_penalty(light, boxes, prompt)[0] < hair_tone_penalty(dark, boxes, prompt)[0]
    assert hair_tone_penalty(dark, boxes, "(dark-toned medium hair:1.25)")[0] < 20
    assert hair_tone_penalty(dark, boxes, "")[0] == 0
    # 明暗両キャラのコマで両者とも暗髪なら、最大40点級の減点になる。
    both_dark = hair_tone_penalty(
        dark, [(60, 100, 160, 220), (240, 100, 340, 220)],
        "(light-toned long hair:1.25), (dark-toned medium hair:1.25)")[0]
    assert both_dark > 25


def test_emphasize_reference_tone_gamma():
    from PIL import Image
    from backend.app.image_generate import emphasize_reference_tone
    img = Image.new("RGB", (8, 8), (100, 100, 100))
    assert emphasize_reference_tone(img, "light").getpixel((0, 0))[0] > 100
    assert emphasize_reference_tone(img, "dark").getpixel((0, 0))[0] < 100
    assert emphasize_reference_tone(img, "medium").getpixel((0, 0))[0] == 100
    assert emphasize_reference_tone(img, "").getpixel((0, 0))[0] == 100


def test_hair_tone_penalty_reads_strong_tags():
    from PIL import Image
    from backend.app.image_generate import hair_tone_penalty
    dark_img = Image.new("RGB", (200, 200), (40, 40, 40))
    penalty, _ = hair_tone_penalty(dark_img, [(60, 60, 140, 140)], "white long hair")
    assert penalty > 20
    penalty2, _ = hair_tone_penalty(dark_img, [(60, 60, 140, 140)], "black hair")
    assert penalty2 < penalty


def test_hair_tone_penalty_ignores_bright_background():
    from PIL import Image, ImageDraw
    from backend.app.image_generate import hair_tone_penalty
    img = Image.new("RGB", (200, 200), (230, 230, 230))
    draw = ImageDraw.Draw(img)
    draw.rectangle([70, 30, 130, 90], fill=(30, 30, 30))  # 暗髪の帯
    penalty, _ = hair_tone_penalty(img, [(60, 60, 140, 140)], "black hair")
    assert penalty < 20  # 背景汚染で上限40に張り付かない


def _two_face_image(light_long=True):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (400, 400), (200, 200, 200))
    draw = ImageDraw.Draw(img)
    boxes = [(60, 60, 140, 140), (260, 60, 340, 140)]
    # 左=明髪、右=暗髪（髪帯）
    draw.rectangle([48, 24, 152, 80], fill=(240, 240, 240))
    draw.rectangle([248, 24, 352, 80], fill=(20, 20, 20))
    # ロング側の顔脇に毛束の縦縞を描く
    long_box = boxes[0] if light_long else boxes[1]
    x0, _y0, x1, _y1 = long_box
    for side in (range(int(x0 - 36), int(x0 - 4), 4),
                 range(int(x1 + 4), int(x1 + 36), 4)):
        for x in side:
            draw.line([(x, 84), (x, 228)], fill=(0, 0, 0), width=2)
    return img, boxes


def test_hair_swap_penalty_detects_swapped_tones():
    from backend.app.image_generate import hair_swap_penalty
    prompt = "(white long hair:1.25), (black medium hair:1.25)"
    ok_img, boxes = _two_face_image(light_long=True)
    assert hair_swap_penalty(ok_img, boxes, prompt) == 0
    swapped_img, boxes = _two_face_image(light_long=False)
    assert hair_swap_penalty(swapped_img, boxes, prompt) == 45.0
    # 長さ指定が同じなら同定できないので減点しない
    assert hair_swap_penalty(swapped_img, boxes,
                              "white hair, black hair") == 0


def test_audit_face_cropped_edges():
    from backend.app.lettering import audit_face_cropped
    assert audit_face_cropped([(60, 0, 140, 80)], 400, 400, "wide_shot")[0]["code"] == "face_cropped"
    assert audit_face_cropped([(0, 60, 80, 140)], 400, 400, "wide_shot")
    assert audit_face_cropped([(60, 60, 140, 140)], 400, 400, "wide_shot") == []
    # 端から数%以内は髪・額の見切れ疑い（実機コマ3・4）
    assert audit_face_cropped([(60, 8, 140, 88)], 400, 400, "medium_shot")
    assert audit_face_cropped([(392, 60, 400, 140)], 400, 400, "medium_shot")
    assert audit_face_cropped([(60, 320, 140, 400)], 400, 400, "medium_shot")
    assert audit_face_cropped([(60, 0, 140, 80)], 400, 400, "detail") == []


def test_head_crop_negative_only_for_people_panels():
    from backend.app.image_generate import composition_negative
    people = composition_negative({"composition": "wide_shot", "characters": ["a"]})
    assert "headless torso" in people
    scenery = composition_negative({"composition": "wide_shot", "characters": []})
    assert "headless torso" not in scenery


def test_repair_timeout_scales_with_panels():
    from backend.app.main import repair_timeout_seconds
    assert repair_timeout_seconds(1) == 1200
    assert repair_timeout_seconds(5) == 6000
    assert repair_timeout_seconds(100) == 21600


def test_hair_specs_merges_same_tone():
    from backend.app.image_generate import hair_specs
    prompt = "(black medium hair:1.25), (white long hair:1.25), (white hair:1.25)"
    assert sorted(hair_specs(prompt)) == [("dark", 2), ("light", 3)]


def test_hair_extent_face_at_edge_does_not_crash():
    from PIL import Image
    from backend.app.image_generate import _hair_extent
    gray = Image.new("L", (200, 200), 128)
    assert _hair_extent(gray, (170, 20, 200, 80)) >= 0
    assert _hair_extent(gray, (0, 170, 40, 200)) >= 0


def test_cli_direct_load_resolves_frame_aspects():
    # image_generate.py はCLIサブプロセスとして直接実行される。
    # layout の相対importが失敗すると枠比が空になり全コマ正方形生成
    # →配置切り抜きで人物が切れる（実機コマ1）。直接読み込みで検証する。
    import subprocess
    import sys
    code = (
        "import importlib.util;"
        "spec=importlib.util.spec_from_file_location("
        "'image_generate','backend/app/image_generate.py');"
        "m=importlib.util.module_from_spec(spec);"
        "spec.loader.exec_module(m);"
        "a=m.frame_aspects_for_pages([{'panels':[{}]*5}]);"
        "assert len(a)==5, a;"
        "sizes={m.panel_image_size(*v) for v in a.values()};"
        "assert sizes != {(832,832)}, sizes;"
        "print('ok')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_audit_tiny_face_detects_miniature_person():
    from backend.app.lettering import audit_tiny_face
    # 実機コマ1: 832px枠で顔高さ約50px（6%）の極小人物
    assert audit_tiny_face([(390, 260, 440, 310)], 1, 832, 832,
                           "wide_shot")[0]["code"] == "tiny_face"
    # 通常の中景（顔高さ20%）は通す
    assert audit_tiny_face([(300, 100, 500, 266)], 1, 832, 832,
                           "wide_shot") == []
    # 風景・人物なしコマは対象外
    assert audit_tiny_face([(390, 260, 440, 310)], 1, 832, 832,
                           "establishing") == []
    assert audit_tiny_face([(390, 260, 440, 310)], 0, 832, 832,
                           "wide_shot") == []


def test_reference_prompt_gender_and_strong_hair_first():
    # 実機で設定画が男女逆転した対策: 性別タグと強い髪タグを先頭側に置く
    prompt = image_generate.build_reference_prompt({
        "name": "蒼音", "name_en": "Aone",
        "design": "bright pink long hair, light sweater, pointed-toe pumps, "
                  "gentle smile, slim build, long eyelashes, soft voice",
        "must_keep": "bright pink long hair, light sweater"})
    assert "1girl" in prompt
    assert "(white long hair:1.25)" in prompt
    assert len(prompt.split()) <= 52
    male = image_generate.build_reference_prompt({
        "name": "春樹", "name_en": "Haruki",
        "design": "dark brown medium hair, knit sweater, pants",
        "must_keep": "dark brown medium hair, knit sweater"})
    assert "1boy" in male
    assert "black" in male and "hair" in male


def test_reference_negative_opposite_hair_and_gender():
    female = image_generate.reference_negative({
        "design": "bright pink long hair, skirt", "must_keep": "bright pink long hair"})
    assert "black hair" in female
    assert "1boy" in female
    male = image_generate.reference_negative({
        "design": "black medium hair, pants", "must_keep": "black medium hair"})
    assert "white hair" in male
    assert "1girl" in male


def test_reference_candidate_count_bounds():
    assert image_generate.reference_candidate_count({}) == 3
    assert image_generate.reference_candidate_count(
        {"MANGA_REFERENCE_CANDIDATES": "1"}) == 1
    assert image_generate.reference_candidate_count(
        {"MANGA_REFERENCE_CANDIDATES": "99"}) == 6
    assert image_generate.reference_candidate_count(
        {"MANGA_REFERENCE_CANDIDATES": "x"}) == 3


def test_sanitize_strips_shot_phrase():
    panel = {"image_description_en": "Medium wide shot of the boy in a cafe, reading",
             "characters": ["春樹"], "composition": "wide_shot"}
    prompt = image_generate.build_panel_prompt(panel)
    assert "wide shot" not in prompt.lower()
    assert "large in foreground" in prompt


def test_monochrome_finish_tightens_black_and_white():
    from PIL import Image as PILImage
    img = PILImage.new("RGB", (64, 64), (128, 128, 128))
    for x in range(16):
        for y in range(64):
            img.putpixel((x, y), (40, 40, 40))
            img.putpixel((48 + x, y), (220, 220, 220))
    finished = image_generate.apply_monochrome_finish(img)
    assert finished.getpixel((4, 32))[0] < 20   # 黒が締まる
    assert finished.getpixel((60, 32))[0] > 245  # 白が飛ぶ
    # posterize廃止: 中間階調が64段階に潰れない
    gradient = PILImage.new("L", (256, 8))
    for x in range(256):
        for y in range(8):
            gradient.putpixel((x, y), x)
    levels = len(set(image_generate.apply_monochrome_finish(
        gradient.convert("RGB")).convert("L").getdata()))
    assert levels > 100


def test_grid_artifact_penalty_detects_checkerboard():
    from PIL import Image as PILImage
    clean = PILImage.new("RGB", (256, 256), (240, 240, 240))
    grid = PILImage.new("RGB", (256, 256), (240, 240, 240))
    for x in range(256):
        for y in range(256):
            if (x // 8) % 2 or (y // 8) % 2:
                grid.putpixel((x, y), (60, 60, 60))
    assert image_generate.grid_artifact_penalty(clean) == 0
    assert image_generate.grid_artifact_penalty(grid) > 10


def test_no_screentone_positive_and_grid_negative():
    panel = {"image_description_en": "adult woman at a cafe", "characters": ["美咲"]}
    prompt = image_generate.build_panel_prompt(panel)
    assert "screentone" not in prompt
    assert "smooth gray" in prompt
    assert "moire" in image_generate.NEGATIVE_PROMPT
    assert "grid pattern" in image_generate.NEGATIVE_PROMPT


def test_guidance_scale_bounds():
    assert image_generate.guidance_scale({}) == 6.0
    assert image_generate.guidance_scale({"MANGA_GUIDANCE_SCALE": "7.5"}) == 7.5
    assert image_generate.guidance_scale({"MANGA_GUIDANCE_SCALE": "99"}) == 12.0
    assert image_generate.guidance_scale({"MANGA_GUIDANCE_SCALE": "x"}) == 6.0


def test_face_detail_plan_and_paste():
    from PIL import Image as PILImage
    plan = image_generate.face_detail_plan(
        [(400, 200, 520, 360), (10, 10, 30, 40), (0, 0, 900, 900)], 1024, 640)
    assert len(plan) == 1
    crop = plan[0]["crop"]
    assert crop[2] - crop[0] == crop[3] - crop[1]
    assert plan[0]["upscale"] > 1
    base = PILImage.new("RGB", (1024, 640), (255, 255, 255))
    detail = PILImage.new("RGB", (768, 768), (0, 0, 0))
    pasted = image_generate.paste_face_detail(base, detail, crop)
    cx, cy = (crop[0] + crop[2]) // 2, (crop[1] + crop[3]) // 2
    assert pasted.getpixel((cx, cy))[0] < 30
    assert pasted.getpixel((5, 5))[0] > 240


def test_enable_vae_tiling_calls_methods():
    calls = []
    class FakePipeline:
        def enable_vae_tiling(self): calls.append("tiling")
        def enable_vae_slicing(self): calls.append("slicing")
    image_generate.enable_vae_tiling(FakePipeline())
    assert calls == ["tiling", "slicing"]
    image_generate.enable_vae_tiling(object())  # 無くても落ちない


def test_hires_config_defaults_and_bounds():
    config = image_generate.hires_config({})
    assert config["enabled"] is True
    assert config["scale"] == 1.5
    assert config["denoise"] == 0.35
    assert image_generate.hires_config({"MANGA_HIRES": "0"})["enabled"] is False
    assert image_generate.hires_config(
        {"MANGA_IMAGE_SIZE_SCALE": "1.25"})["scale"] == 1.25
    assert image_generate.hires_config(
        {"MANGA_HIRES_SCALE": "3"})["scale"] == 1.5
    assert image_generate.hires_config(
        {"MANGA_HIRES_DENOISE": "0.01"})["denoise"] == 0.1
    assert image_generate.hires_target_size(1024, 576, 1.5) == (1536, 864)


def test_face_detail_config_and_refined_acceptance():
    config = image_generate.face_detail_config({})
    assert config["enabled"] is True
    assert config["denoise"] == 0.35
    assert config["size"] == 768
    assert image_generate.face_detail_config(
        {"MANGA_FACE_DETAIL": "off"})["enabled"] is False
    assert image_generate.should_accept_refined(90, 86) is True
    assert image_generate.should_accept_refined(90, 80) is False
    assert image_generate.should_accept_refined(None, 10) is True


def test_hires_and_face_detail_connect_to_generation(tmp_path):
    work = {"scenario_json": {"pages": [{"panels": [
        {"image_description_en": "adult woman at a cafe",
         "characters": ["美咲"], "composition": "medium_shot"},
    ]}]}}
    img2img_calls = []

    class RecordingPipeline(FakePipeline):
        components = {"fake": True}

        @classmethod
        def from_pretrained(cls, path, **kwargs):
            return cls()

        def __call__(self, **kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(images=[Image.new(
                "RGB", (kwargs["width"], kwargs["height"]), (200, 200, 200))])

    class FakeImg2Img:
        def __init__(self, **components):
            assert components == {"fake": True}

        def __call__(self, **kwargs):
            img2img_calls.append(kwargs)
            return SimpleNamespace(images=[kwargs["image"]])

    result = image_generate.generate_panel_images(
        work,
        output_dir=tmp_path,
        seed=42,
        torch_module=FakeTorch,
        pipeline_class=RecordingPipeline,
        img2img_class=FakeImg2Img,
        translator=lambda value: value,
        environ={"MANGA_IMAGE_MODEL": "repo/model"},
    )
    panel = result["panels"][0]
    # 等倍生成→hires img2imgで1.5倍。顔検出が無い環境では顔描き直し0件。
    assert panel["hires"] is True
    assert panel["width"] == image_generate.hires_target_size(
        panel["base_width"], panel["base_height"], 1.5)[0]
    assert img2img_calls[0]["strength"] == 0.35
    assert img2img_calls[0]["image"].width == panel["width"]


def test_single_panel_positive_and_multipanel_negatives():
    prompt = image_generate.build_panel_prompt(
        {"composition": "medium_shot", "characters": ["主人公"],
         "image_description_en": "an adult standing at a station"}, "final")
    assert "single panel" in prompt
    for word in ("multiple panels", "4koma", "comic strip", "speech bubble",
                 "split screen", "frame border"):
        assert word in image_generate.NEGATIVE_PROMPT


def test_final_stage_does_not_chain_stale_line_by_default(tmp_path):
    (tmp_path / "panel-1-line.png").write_bytes(b"x")
    (tmp_path / "panel-1-rough.png").write_bytes(b"x")
    # 既定finalは古いlineを下敷きにしない（二重写し防止）
    assert image_generate.previous_stage_image(tmp_path, 1, "final", {}) is None
    assert image_generate.previous_stage_image(
        tmp_path, 1, "final", {"MANGA_STAGE_CHAIN": "1"}) is not None
    # draftは多段階の明示指定なので連鎖する
    assert image_generate.previous_stage_image(tmp_path, 1, "draft", {}) is not None
    # 連鎖時strengthは0.75〜0.85
    for stage in ("draft", "line", "final"):
        assert 0.75 <= image_generate.STAGE_CONFIG[stage]["strength"] <= 0.85


def test_pixel_face_boxes_converts_normalized():
    boxes = image_generate.pixel_face_boxes(
        [(0.4, 0.1, 0.6, 0.4)], 1000, 800)
    assert boxes == [(400.0, 80.0, 600.0, 320.0)]
    plan = image_generate.face_detail_plan(boxes, 1000, 800)
    assert len(plan) == 1
    # ピクセル座標はそのまま
    assert image_generate.pixel_face_boxes(
        [(400, 80, 600, 320)], 1000, 800) == [(400.0, 80.0, 600.0, 320.0)]


def test_lora_triggers_injected_into_panel_prompt(monkeypatch):
    from backend.app.consistency import build_story_bible
    scenario = {"character_designs": [
        {"name": "春樹", "name_en": "Haruki",
         "design": "adult man, dark brown medium hair, grey knit sweater",
         "must_keep": "dark brown medium hair, grey knit sweater, khaki pants"},
        {"name": "蒼音", "name_en": "Aoi",
         "design": "adult woman, bright pink long hair, light blue sweater",
         "must_keep": "bright pink long hair, light blue sweater, pointed-toe pumps"},
    ], "pages": [{"panels": []}]}
    bible = build_story_bible(scenario)
    panel = {"composition": "medium_shot", "characters": ["春樹", "蒼音"],
             "image_description_en": "the boy and the girl talking at a cafe"}
    monkeypatch.setenv(
        "MANGA_LORA_TRIGGERS", "春樹:chrharuki123,蒼音:chraoi456")
    prompt = image_generate.build_panel_prompt(panel, "final", bible)
    assert "chrharuki123" in prompt
    assert "chraoi456" in prompt
    # 人数句の性別タグがプロンプト先頭に出る（トリガー先頭でも拾う）
    assert prompt.startswith("1boy and 1girl")
    # トリガーは各キャラの固定ブロック内の性別・髪タグの直前に置く
    assert "chrharuki123, 1boy" in prompt
    assert "chraoi456, 1girl" in prompt
    monkeypatch.delenv("MANGA_LORA_TRIGGERS")
    plain = image_generate.build_panel_prompt(panel, "final", bible)
    assert "chrharuki123" not in plain


def test_parse_lora_paths_and_panel_weights():
    paths = image_generate.parse_lora_paths({
        "MANGA_LORA_PATHS": "春樹:/tmp/haruki, 蒼音:/tmp/aoi",
        "MANGA_LORA_PATH": "/tmp/single",
    })
    assert paths == {"春樹": "/tmp/haruki", "蒼音": "/tmp/aoi"}
    assert image_generate.parse_lora_paths(
        {"MANGA_LORA_PATH": "/tmp/single"}) == {"": "/tmp/single"}
    adapters = {"春樹": "lora_0", "蒼音": "lora_1"}
    solo = image_generate.panel_adapter_weights(
        {"characters": ["蒼音"]}, adapters, 0.6)
    assert solo == {"lora_0": 0.0, "lora_1": 0.6}
    duo = image_generate.panel_adapter_weights(
        {"characters": ["春樹", "蒼音"]}, adapters, 0.6)
    assert duo == {"lora_0": 0.42, "lora_1": 0.42}
    scenery = image_generate.panel_adapter_weights(
        {"characters": []}, adapters, 0.6)
    assert scenery == {"lora_0": 0.0, "lora_1": 0.0}


def test_hair_swap_penalty_both_dark():
    from PIL import Image
    from backend.app.image_generate import hair_swap_penalty
    dark = Image.new("RGB", (400, 300), (30, 30, 30))
    boxes = [(40, 80, 140, 180), (240, 80, 340, 180)]
    prompt = "white long hair, black medium hair"
    assert hair_swap_penalty(dark, boxes, prompt) >= 35
    light = Image.new("RGB", (400, 300), (240, 240, 240))
    assert hair_swap_penalty(light, boxes, prompt) >= 35


def test_hair_tone_penalty_punishes_gray_pair():
    from PIL import Image
    from backend.app.image_generate import hair_tone_penalty
    boxes = [(60, 60, 140, 140), (260, 60, 340, 140)]
    prompt = "white long hair, black hair"
    gray = Image.new("RGB", (400, 200), (128, 128, 128))
    contrast = Image.new("RGB", (400, 200), (230, 230, 230))
    from PIL import ImageDraw
    ImageDraw.Draw(contrast).rectangle([200, 0, 400, 200], fill=(20, 20, 20))
    assert hair_tone_penalty(gray, boxes, prompt)[0] > \
        hair_tone_penalty(contrast, boxes, prompt)[0] + 10
