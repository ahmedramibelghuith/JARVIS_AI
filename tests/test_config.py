import pytest

from jarvis.config import DEFAULT_OPENAI_MODEL, DEFAULT_VOICE_ID, ConfigError, load_config

KEYS = {"OPENAI_API_KEY": "openai-secret", "ELEVENLABS_API_KEY": "eleven-secret"}


def test_blank_settings_use_defaults():
    config = load_config({**KEYS, "OPENAI_MODEL": "", "JARVIS_INPUT_DEVICE": " "})
    assert config.openai_model == DEFAULT_OPENAI_MODEL
    assert config.voice_id == DEFAULT_VOICE_ID
    assert config.input_device is None


def test_openrouter_key_selects_openrouter():
    config = load_config({**KEYS, "OPENAI_API_KEY": "sk-or-v1-x"})
    assert config.uses_openrouter
    assert config.openai_model == "openrouter/free"
    assert not load_config(KEYS).uses_openrouter


def test_missing_keys_are_named():
    with pytest.raises(ConfigError, match="ELEVENLABS_API_KEY"):
        load_config({"OPENAI_API_KEY": "x", "ELEVENLABS_API_KEY": "  "})


def test_keys_stay_out_of_repr():
    assert "secret" not in repr(load_config(KEYS))


@pytest.mark.parametrize(
    "bad",
    [
        {"JARVIS_INPUT_DEVICE": "headset"},
        {"JARVIS_IDLE_MINUTES": "0"},
        {"JARVIS_IDLE_MINUTES": "nan"},
        {"JARVIS_IDLE_MINUTES": "soon"},
    ],
)
def test_invalid_values_are_rejected(bad):
    with pytest.raises(ConfigError):
        load_config({**KEYS, **bad})
