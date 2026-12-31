from backend.app import integrations, main
from fastapi.testclient import TestClient


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError("bad status")

    def json(self):
        return self.payload


def test_check_ollama_reports_installed_and_missing_models(monkeypatch):
    observed = {}

    def fake_get(url, timeout):
        observed.update(url=url, timeout=timeout)
        return FakeResponse({"models": [{"name": "qwen3:14b"}, {"model": "qwen2.5vl:7b"}]})

    monkeypatch.setattr(integrations.requests, "get", fake_get)
    result = integrations.check_ollama(
        "http://localhost:11434/", ["qwen3:14b", "qwen2.5vl:7b", "missing:latest"]
    )

    assert observed == {"url": "http://localhost:11434/api/tags", "timeout": 3.0}
    assert result["status"] == "missing_models"
    assert result["required_models"] == {
        "qwen3:14b": True,
        "qwen2.5vl:7b": True,
        "missing:latest": False,
    }
    assert result["missing_models"] == ["missing:latest"]


def test_check_ollama_reports_unreachable_and_uses_bounded_timeout(monkeypatch):
    import requests
    observed = {}

    def fake_get(url, timeout):
        observed["timeout"] = timeout
        raise requests.ConnectTimeout("timed out")

    monkeypatch.setattr(integrations.requests, "get", fake_get)
    result = integrations.check_ollama("http://ollama:11434", ["qwen3:14b"], timeout=1.25)

    assert observed["timeout"] == 1.25
    assert result["status"] == "unreachable"
    assert result["reachable"] is False
    assert result["required_models"]["qwen3:14b"] is False


def test_check_ollama_rejects_unexpected_tags_response(monkeypatch):
    monkeypatch.setattr(
        integrations.requests,
        "get",
        lambda *args, **kwargs: FakeResponse({"version": "0.6"}),
    )

    result = integrations.check_ollama("http://localhost:11434", ["qwen3:14b"])

    assert result["status"] == "invalid_response"
    assert result["reachable"] is True


def test_check_image_backend_distinguishes_missing_absolute_path(tmp_path, monkeypatch):
    monkeypatch.setattr(integrations.importlib.util, "find_spec", lambda name: object())

    result = integrations.check_image_backend(str(tmp_path / "missing.safetensors"))

    assert result["status"] == "not_ready"
    assert result["model_source"] == "missing"
    assert result["model_exists"] is False
    assert "Configured image model path does not exist" in result["errors"]


def test_check_image_backend_validates_checkpoint_lora_and_dependencies(tmp_path, monkeypatch):
    checkpoint = tmp_path / "base.safetensors"
    checkpoint.write_bytes(b"weights")
    lora = tmp_path / "style.safetensors"
    lora.write_bytes(b"weights")
    monkeypatch.setattr(integrations.importlib.util, "find_spec", lambda name: object())

    result = integrations.check_image_backend(str(checkpoint), str(lora), 0.65)

    assert result["ready"] is True
    assert result["model_source"] == "local_file"
    assert result["lora_status"] == "ready"
    assert result["dependencies"] == {"torch": True, "diffusers": True}


def test_check_image_backend_flags_enabled_lora_without_path(tmp_path, monkeypatch):
    checkpoint = tmp_path / "base.safetensors"
    checkpoint.write_bytes(b"weights")
    monkeypatch.setattr(integrations.importlib.util, "find_spec", lambda name: object())

    result = integrations.check_image_backend(str(checkpoint), "", 0.7)

    assert result["ready"] is False
    assert result["lora_status"] == "missing_path"


def test_integrations_endpoint_combines_local_model_diagnostics(monkeypatch):
    monkeypatch.setattr(main, "check_ollama", lambda url, models: {
        "status": "ready", "required_models": {model: True for model in models}
    })
    monkeypatch.setattr(main, "check_image_backend", lambda path, lora, weight, environ=None: {
        "status": "ready", "ready": True, "model_path": path, "lora_weight": float(weight)
    })

    response = TestClient(main.app).get("/api/integrations/status")

    assert response.status_code == 200
    result = response.json()
    assert result["ollama"]["status"] == "ready"
    assert result["configured_models"]["llm"] == main.RUNTIME_SETTINGS.llm_model
    assert result["image_generation"]["ready"] is True


def test_check_ip_adapter_status(tmp_path):
    adapter = tmp_path / "ip.safetensors"; adapter.write_bytes(b"x")
    encoder = tmp_path / "enc"; encoder.mkdir()
    ready = integrations.check_ip_adapter({
        "MANGA_IP_ADAPTER_PATH": str(adapter),
        "MANGA_IP_ADAPTER_ENCODER": str(encoder)})
    assert ready["status"] == "ready" and ready["scale"] == 0.75
    assert integrations.check_ip_adapter({})["status"] == "disabled"
    assert integrations.check_ip_adapter(
        {"MANGA_IP_ADAPTER_PATH": str(adapter)})["status"] == "not_ready"


def test_check_image_backend_character_loras(tmp_path, monkeypatch):
    checkpoint = tmp_path / "model.safetensors"; checkpoint.touch()
    haruki = tmp_path / "lora-haruki"; haruki.mkdir()
    aoi = tmp_path / "lora-aoi"; aoi.mkdir()
    result = integrations.check_image_backend(
        str(checkpoint), "", 0.6,
        environ={"MANGA_LORA_PATHS": "春樹:{},蒼音:{}".format(haruki, aoi)})
    assert result["lora_status"] == "ready"
    assert set(result["character_loras"]) == {"春樹", "蒼音"}
    missing = integrations.check_image_backend(
        str(checkpoint), "", 0.6,
        environ={"MANGA_LORA_PATHS": "春樹:/no/such/path"})
    assert missing["lora_status"] == "missing_file"
