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


def test_anime_face_detector_reports_missing_model(monkeypatch, tmp_path):
    missing_model = tmp_path / "missing.pt"
    monkeypatch.setitem(
        sys.modules,
        "ultralytics",
        SimpleNamespace(YOLO=lambda path: object()),
    )
    monkeypatch.setenv("MANGA_FACE_MODEL", str(missing_model))
    monkeypatch.setattr(lettering, "_ANIMEFACE_MODEL", None)
    monkeypatch.setattr(lettering, "_ANIMEFACE_MODEL_PATH", "")

    try:
        lettering.detect_face_boxes(Image.new("RGB", (10, 10)))
    except RuntimeError as error:
        assert str(missing_model) in str(error)
    else:
        raise AssertionError("Missing model file must fail explicitly")
