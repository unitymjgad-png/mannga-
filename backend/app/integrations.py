"""Runtime diagnostics for local Ollama and Diffusers image generation."""

import importlib.util
import os
from pathlib import Path
from typing import Iterable

import requests


def check_ollama(
    base_url: str,
    required_models: Iterable[str],
    timeout: float = 3.0,
) -> dict:
    """Check Ollama's tags endpoint and whether configured models are installed."""
    endpoint = base_url.rstrip("/") + "/api/tags"
    requested = list(dict.fromkeys(model for model in required_models if model))
    try:
        response = requests.get(endpoint, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
            return {
                "status": "invalid_response",
                "reachable": True,
                "base_url": base_url,
                "models": [],
                "required_models": {model: False for model in requested},
                "error": "Ollama /api/tags response must contain a models array",
            }
        installed = []
        for model in payload["models"]:
            if isinstance(model, dict):
                name = model.get("name") or model.get("model")
                if isinstance(name, str) and name:
                    installed.append(name)
        checks = {model: model in installed for model in requested}
        missing = [model for model, exists in checks.items() if not exists]
        return {
            "status": "missing_models" if missing else "ready",
            "reachable": True,
            "base_url": base_url,
            "models": installed,
            "required_models": checks,
            "missing_models": missing,
            "error": None,
        }
    except requests.RequestException as error:
        return {
            "status": "unreachable",
            "reachable": False,
            "base_url": base_url,
            "models": [],
            "required_models": {model: False for model in requested},
            "missing_models": requested,
            "error": str(error),
        }
    except (TypeError, ValueError) as error:
        return {
            "status": "invalid_response",
            "reachable": True,
            "base_url": base_url,
            "models": [],
            "required_models": {model: False for model in requested},
            "missing_models": requested,
            "error": str(error),
        }


def check_ip_adapter(environ=None) -> dict:
    """IP-Adapter併用状態（設定画面/診断で確認できるようにする）。

    MANGA_IP_ADAPTER_PATH / ENCODER が両方あり実在すればready、
    どちらもなければdisabled、片方だけ・実在しない場合はnot_ready。
    scale既定0.75（実機検証済み値）。
    """
    environ = os.environ if environ is None else environ
    adapter = str(environ.get("MANGA_IP_ADAPTER_PATH", "") or "").strip()
    encoder = str(environ.get("MANGA_IP_ADAPTER_ENCODER", "") or "").strip()
    try:
        scale = float(environ.get("MANGA_IP_ADAPTER_SCALE", "0.75"))
    except (TypeError, ValueError):
        scale = 0.75
    if not adapter and not encoder:
        status = "disabled"
    elif adapter and encoder and Path(adapter).expanduser().is_file() \
            and Path(encoder).expanduser().exists():
        status = "ready"
    else:
        status = "not_ready"
    return {
        "status": status,
        "adapter_path": adapter,
        "encoder_path": encoder,
        "adapter_exists": bool(adapter) and Path(adapter).expanduser().is_file(),
        "encoder_exists": bool(encoder) and Path(encoder).expanduser().exists(),
        "scale": scale,
    }


def check_image_backend(
    model_path: str,
    lora_path: str = "",
    lora_weight: float = 0.0,
    environ=None,
) -> dict:
    """Validate model paths, LoRA settings, and importable inference libraries."""
    model = str(model_path or "").strip()
    candidate = Path(model).expanduser() if model else None
    if candidate and candidate.is_file():
        model_source = "local_file"
        model_exists = candidate.suffix.lower() in {".safetensors", ".ckpt"}
        model_error = None if model_exists else "Checkpoint must end in .safetensors or .ckpt"
    elif candidate and candidate.is_dir():
        model_source = "local_directory"
        model_exists = True
        model_error = None
    elif (
        model
        and "/" in model
        and not model.startswith(("/", "http://", "https://"))
        and not Path(model).suffix
    ):
        # Hugging Face repository IDs use the same slash notation as a relative path.
        model_source = "repository_id"
        model_exists = True
        model_error = None
    else:
        model_source = "missing"
        model_exists = False
        model_error = "Configured image model path does not exist"

    try:
        weight = float(lora_weight)
    except (TypeError, ValueError):
        weight = float("nan")
    lora = str(lora_path or "").strip()
    # キャラ別LoRA（MANGA_LORA_PATHS=名前:path,名前:path）も有効な設定。
    environ = environ if environ is not None else {}
    character_loras = {}
    for part in str(environ.get("MANGA_LORA_PATHS", "") or "").split(","):
        part = part.strip()
        if part and ":" in part:
            name, path = part.split(":", 1)
            if name.strip() and path.strip():
                character_loras[name.strip()] = path.strip()
    if not 0.0 <= weight <= 1.0:
        lora_status = "invalid_weight"
        lora_error = "MANGA_LORA_WEIGHT must be between 0 and 1"
    elif weight == 0 and not character_loras:
        lora_status = "disabled"
        lora_error = None
    elif character_loras:
        missing = [name for name, path in character_loras.items()
                   if not Path(path).expanduser().exists()]
        if missing:
            lora_status = "missing_file"
            lora_error = "Character LoRA path does not exist: " + ",".join(missing)
        else:
            lora_status = "ready"
            lora_error = None
    elif not lora:
        lora_status = "missing_path"
        lora_error = "Set MANGA_LORA_PATH when LoRA weight is greater than zero"
    elif not Path(lora).expanduser().exists():
        lora_status = "missing_file"
        lora_error = "Configured LoRA path does not exist"
    else:
        lora_status = "ready"
        lora_error = None

    dependencies = {
        name: importlib.util.find_spec(name) is not None
        for name in ("torch", "diffusers")
    }
    missing_dependencies = [name for name, available in dependencies.items() if not available]
    errors = [error for error in (model_error, lora_error) if error]
    if missing_dependencies:
        errors.append("Missing Python packages: " + ", ".join(missing_dependencies))
    ready = model_exists and lora_status in {"disabled", "ready"} and not missing_dependencies
    return {
        "status": "ready" if ready else "not_ready",
        "ready": ready,
        "model_source": model_source,
        "model_path": model,
        "model_exists": model_exists,
        "lora_status": lora_status,
        "lora_weight": weight,
        "character_loras": character_loras,
        "dependencies": dependencies,
        "ip_adapter": check_ip_adapter(environ),
        "errors": errors,
    }
