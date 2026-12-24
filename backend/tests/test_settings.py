import pytest
from pydantic import ValidationError

from backend.app.models import SettingsConfig


def test_settings_defaults_match_the_model_decisions():
    settings = SettingsConfig()
    assert settings.llm_model == "qwen3:14b"
    assert settings.vlm_model == "qwen2.5vl:7b"
    assert settings.max_attempts == 3
    assert settings.thresholds["読み順"] == 90


def test_settings_reject_invalid_confidence_and_attempts():
    with pytest.raises(ValidationError):
        SettingsConfig(face_confidence=1.2)
    with pytest.raises(ValidationError):
        SettingsConfig(max_attempts=11)
