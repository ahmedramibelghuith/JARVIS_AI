"""Settings, read from the .env file in the project folder."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

DEFAULT_OPENAI_MODEL = "gpt-6-luna"
DEFAULT_OPENROUTER_MODEL = "openrouter/free"
# "Daniel", a built-in British voice. Free ElevenLabs plans can't use library voices.
DEFAULT_VOICE_ID = "onwK4e9ZLuTAKqWW03F9"
DEFAULT_TTS_MODEL = "eleven_flash_v2_5"
DEFAULT_STT_MODEL = "scribe_v3_live"
DEFAULT_IDLE_MINUTES = 5.0


class ConfigError(Exception):
    """A setting is missing or invalid. The message is meant for the user."""


@dataclass(frozen=True)
class Config:
    # repr=False keeps the keys out of logs and tracebacks.
    openai_api_key: str = field(repr=False)
    elevenlabs_api_key: str = field(repr=False)
    openai_model: str = DEFAULT_OPENAI_MODEL
    voice_id: str = DEFAULT_VOICE_ID
    tts_model: str = DEFAULT_TTS_MODEL
    stt_model: str = DEFAULT_STT_MODEL
    input_device: int | None = None
    output_device: int | None = None
    idle_minutes: float = DEFAULT_IDLE_MINUTES
    computer_control: bool = True

    @property
    def uses_openrouter(self) -> bool:
        return _is_openrouter_key(self.openai_api_key)


def _is_openrouter_key(key: str) -> bool:
    return key.startswith("sk-or-")


def _device(env: Mapping[str, str], name: str) -> int | None:
    value = env.get(name, "").strip()
    if not value:
        return None
    if not value.isdigit():
        raise ConfigError(
            f"{name} must be a device number. Run 'python -m jarvis --devices' to list them."
        )
    return int(value)


def load_config(env: Mapping[str, str] | None = None) -> Config:
    """Build the configuration from ``env``, or from .env and the environment."""
    if env is None:
        load_dotenv(ENV_FILE)
        env = os.environ

    def text(name: str, default: str = "") -> str:
        return env.get(name, "").strip() or default

    missing = [n for n in ("OPENAI_API_KEY", "ELEVENLABS_API_KEY") if not text(n)]
    if missing:
        raise ConfigError(f"Missing {' and '.join(missing)}. Add the value in {ENV_FILE}")

    try:
        idle_minutes = float(text("JARVIS_IDLE_MINUTES", str(DEFAULT_IDLE_MINUTES)))
    except ValueError:
        idle_minutes = 0.0
    if not 0 < idle_minutes < float("inf"):
        raise ConfigError("JARVIS_IDLE_MINUTES must be a number above 0.")

    control = text("JARVIS_COMPUTER_CONTROL", "on").lower()
    if control not in ("on", "off"):
        raise ConfigError("JARVIS_COMPUTER_CONTROL must be on or off.")

    openai_api_key = text("OPENAI_API_KEY")
    default_model = (
        DEFAULT_OPENROUTER_MODEL if _is_openrouter_key(openai_api_key) else DEFAULT_OPENAI_MODEL
    )

    return Config(
        openai_api_key=openai_api_key,
        elevenlabs_api_key=text("ELEVENLABS_API_KEY"),
        openai_model=text("OPENAI_MODEL", default_model),
        voice_id=text("ELEVENLABS_VOICE_ID", DEFAULT_VOICE_ID),
        tts_model=text("ELEVENLABS_TTS_MODEL", DEFAULT_TTS_MODEL),
        stt_model=text("ELEVENLABS_STT_MODEL", DEFAULT_STT_MODEL),
        input_device=_device(env, "JARVIS_INPUT_DEVICE"),
        output_device=_device(env, "JARVIS_OUTPUT_DEVICE"),
        idle_minutes=idle_minutes,
        computer_control=control == "on",
    )
