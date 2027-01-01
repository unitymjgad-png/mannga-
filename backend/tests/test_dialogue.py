import json
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
import pytest

from backend.app import dialogue
from backend.app.dialogue import DialogueRewriteError, rewrite_dialogue


def _scenario(manual=False):
    return {
        "title": "忘れ物",
        "pages": [{
            "panels": [{
                "scene": "駅前",
                "characters": ["主人公"],
                "action": "手紙を拾う",
                "expression": "驚く",
                "draft_dialogue": [{
                    "speaker": "主人公",
                    "text": "手紙を拾ったことに驚く",
                    "bubble": "normal",
                }],
                "dialogue": [],
                "dialogue_manual": manual,
            }],
        }],
    }


def test_rewrite_uses_panel_image_face_regions_and_unloads_model(monkeypatch):
    requests = []

    class Response:
        def __init__(self, content=""):
            self.content = content

        def raise_for_status(self):
            pass

        def json(self):
            return {"response": self.content}

    def fake_post(url, json, timeout):
        requests.append(json)
        if json["prompt"]:
            return Response(
                json_module.dumps({
                    "dialogue": [{
                        "speaker": "主人公",
                        "text": "あった！",
                        "bubble": "normal",
                    }],
                }, ensure_ascii=False)
            )
        return Response()

    json_module = json
    monkeypatch.setattr(dialogue.requests, "post", fake_post)
    monkeypatch.setattr(
        dialogue,
        "detect_face_boxes",
        lambda image: [(0.62, 0.1, 0.92, 0.45)],
    )

    with TemporaryDirectory() as directory:
        image_path = Path(directory) / "panel.png"
        Image.new("RGB", (128, 128), "white").save(image_path)
        scenario, rewritten, skipped = rewrite_dialogue(
            _scenario(),
            [{"panel_no": 1, "image_path": str(image_path)}],
            "http://localhost:11434",
            "qwen2.5vl:7b",
        )

    assert rewritten == [1]
    assert skipped == []
    assert scenario["pages"][0]["panels"][0]["dialogue"][0]["text"] == "あった！"
    assert requests[0]["images"]
    assert "face_boxes_normalized" in requests[0]["prompt"]
    assert "candidate_bubble_regions" in requests[0]["prompt"]
    assert requests[-1]["keep_alive"] == 0


def test_rewrite_preserves_manually_locked_dialogue_without_loading_model(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("locked dialogue must not call Ollama")

    monkeypatch.setattr(dialogue.requests, "post", fail_if_called)
    scenario = _scenario(manual=True)

    updated, rewritten, skipped = rewrite_dialogue(
        scenario,
        [],
        "http://localhost:11434",
        "qwen2.5vl:7b",
    )

    assert rewritten == []
    assert skipped == [1]
    assert updated["pages"][0]["panels"][0]["dialogue_manual"] is True


def test_rewrite_targets_global_panel_number_on_second_page(monkeypatch):
    class Response:
        def __init__(self, content=""):
            self.content = content

        def raise_for_status(self):
            pass

        def json(self):
            return {"response": self.content}

    requests = []

    def fake_post(url, json, timeout):
        requests.append(json)
        if json["prompt"]:
            return Response(
                '{"dialogue":[{"speaker":"主人公","text":"二ページ目","bubble":"normal"}]}'
            )
        return Response()

    monkeypatch.setattr(dialogue.requests, "post", fake_post)
    monkeypatch.setattr(dialogue, "detect_face_boxes", lambda image: [])
    scenario = {
        "title": "複数ページ",
        "pages": [
            _scenario()["pages"][0],
            _scenario()["pages"][0],
        ],
    }

    with TemporaryDirectory() as directory:
        image_paths = []
        for panel_no in (1, 2):
            image_path = Path(directory) / "panel-{}.png".format(panel_no)
            Image.new("RGB", (128, 128), "white").save(image_path)
            image_paths.append({"panel_no": panel_no, "image_path": str(image_path)})
        updated, rewritten, skipped = rewrite_dialogue(
            scenario,
            image_paths,
            "http://localhost:11434",
            "qwen2.5vl:7b",
            [2],
        )

    assert rewritten == [2]
    assert skipped == []
    assert updated["pages"][0]["panels"][0]["dialogue"] == []
    assert updated["pages"][1]["panels"][0]["dialogue"][0]["text"] == "二ページ目"


def test_rewrite_splits_long_dialogue_and_still_unloads_model(monkeypatch):
    requests = []

    class Response:
        def __init__(self, content=""):
            self.content = content

        def raise_for_status(self):
            pass

        def json(self):
            return {"response": self.content}

    def fake_post(url, json, timeout):
        requests.append(json)
        if json["prompt"]:
            return Response(
                '{"dialogue":[{"speaker":"主人公","text":"これは長すぎるセリフのための検証文字列です","bubble":"normal"}]}'
            )
        return Response()

    monkeypatch.setattr(dialogue.requests, "post", fake_post)
    monkeypatch.setattr(dialogue, "detect_face_boxes", lambda image: [])

    with TemporaryDirectory() as directory:
        image_path = Path(directory) / "panel.png"
        Image.new("RGB", (128, 128), "white").save(image_path)
        updated, rewritten, _ = rewrite_dialogue(
            _scenario(),
            [{"panel_no": 1, "image_path": str(image_path)}],
            "http://localhost:11434",
            "qwen2.5vl:7b",
        )

    # 長いセリフは失敗させず2吹き出しに割る
    texts = [d["text"] for d in updated["pages"][0]["panels"][0]["dialogue"]]
    assert len(texts) == 2
    assert "".join(texts) == "これは長すぎるセリフのための検証文字列です"
    assert requests[-1]["keep_alive"] == 0


def _run_rewrite(monkeypatch, content, scenario=None):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"response": content}

    def fake_post(url, json, timeout):
        return Response()

    monkeypatch.setattr(dialogue.requests, "post", fake_post)
    monkeypatch.setattr(dialogue, "detect_face_boxes", lambda image: [])
    with TemporaryDirectory() as directory:
        image_path = Path(directory) / "panel.png"
        Image.new("RGB", (128, 128), "white").save(image_path)
        return rewrite_dialogue(
            scenario or _scenario(),
            [{"panel_no": 1, "image_path": str(image_path)}],
            "http://localhost:11434",
            "qwen2.5vl:7b",
        )


def test_rewrite_salvages_unknown_bubble_and_empty_items(monkeypatch):
    # 実機の失敗型: 未知のbubble値や空textが混ざっても全体を落とさない
    content = (
        '{"dialogue":[{"speaker":"主人公","text":"あった！","bubble":"speech"},'
        '{"speaker":"主人公","text":"","bubble":"normal"},'
        '{"text":"見つけた","bubble":"thought"}]}'
    )
    scenario, rewritten, skipped = _run_rewrite(monkeypatch, content)
    assert rewritten == [1]
    assert skipped == []
    dialogue_items = scenario["pages"][0]["panels"][0]["dialogue"]
    assert [d["text"] for d in dialogue_items] == ["あった！", "見つけた"]
    assert dialogue_items[0]["bubble"] == "normal"


def test_rewrite_salvages_bare_list_response(monkeypatch):
    content = '[{"speaker":"主人公","text":"あった！","bubble":"normal"}]'
    scenario, rewritten, _ = _run_rewrite(monkeypatch, content)
    assert rewritten == [1]
    assert scenario["pages"][0]["panels"][0]["dialogue"][0]["text"] == "あった！"


def test_rewrite_broken_json_keeps_draft_and_skips(monkeypatch):
    # JSON自体が壊れていても例外にせず仮セリフを残してskippedに記録する
    scenario, rewritten, skipped = _run_rewrite(monkeypatch, "これはJSONではない")
    assert rewritten == []
    assert skipped == [1]
    dialogue_items = scenario["pages"][0]["panels"][0]["dialogue"]
    assert dialogue_items
    assert "手紙" in dialogue_items[0]["text"]


def test_rewrite_missing_image_keeps_draft_and_skips(monkeypatch):
    monkeypatch.setattr(
        dialogue.requests, "post",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not call")),
    )
    scenario, rewritten, skipped = rewrite_dialogue(
        _scenario(), [], "http://localhost:11434", "qwen2.5vl:7b",
    )
    assert rewritten == []
    assert skipped == [1]
    assert scenario["pages"][0]["panels"][0]["dialogue"]
