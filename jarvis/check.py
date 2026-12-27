"""Test the API keys, models, voice and audio devices before a conversation."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable

import httpx
import pyaudio
import websockets

from jarvis.config import Config

TIMEOUT = 20


class CheckFailed(Exception):
    pass


def _explain(status: int, body: str) -> str:
    """The provider's own message, which never contains more than a masked key."""
    try:
        data = json.loads(body)
        detail = data.get("error") or data.get("detail") or data
        message = detail.get("message", detail) if isinstance(detail, dict) else detail
    except (ValueError, AttributeError):
        message = body
    return f"HTTP {status}: {str(message)[:300]}"


async def check_openai(config: Config, client: httpx.AsyncClient) -> str:
    response = await client.post(
        "https://api.openai.com/v1/responses",
        headers={"Authorization": f"Bearer {config.openai_api_key}"},
        json={
            "model": config.openai_model,
            "input": "Reply with the word ready.",
            "reasoning": {"effort": "none"},
            "max_output_tokens": 16,
            "store": False,
        },
    )
    if response.status_code != 200:
        raise CheckFailed(_explain(response.status_code, response.text))
    return config.openai_model


async def check_openrouter(config: Config, client: httpx.AsyncClient) -> str:
    headers = {"Authorization": f"Bearer {config.openai_api_key}"}
    response = await client.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers=headers,
        json={
            "model": config.openai_model,
            "messages": [{"role": "user", "content": "Reply with the word ready."}],
            "reasoning": {"enabled": False},
            "max_tokens": 16,
        },
    )
    # OpenRouter can report a provider's failure in a successful response.
    if response.status_code != 200 or "error" in response.json():
        raise CheckFailed(_explain(response.status_code, response.text))
    result = f"{config.openai_model}, answered by {response.json().get('model')}"

    key = await client.get("https://openrouter.ai/api/v1/key", headers=headers)
    daily = key.json().get("data", {}).get("free_model_daily_requests") if key.is_success else None
    if daily:
        result += f" ({daily['remaining']} of {daily['limit']} free requests left today)"
    return result


async def check_voice(config: Config, client: httpx.AsyncClient) -> str:
    response = await client.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{config.voice_id}",
        headers={"xi-api-key": config.elevenlabs_api_key},
        params={"output_format": "pcm_24000"},
        json={"text": "Ready.", "model_id": config.tts_model},
    )
    if response.status_code != 200:
        raise CheckFailed(_explain(response.status_code, response.text))
    return f"{config.tts_model}, voice {config.voice_id}"


async def check_transcription(config: Config) -> str:
    url = (
        "wss://api.elevenlabs.io/v1/speech-to-text/realtime"
        f"?model_id={config.stt_model}&audio_format=pcm_16000&commit_strategy=manual"
    )
    headers = {"xi-api-key": config.elevenlabs_api_key}
    try:
        async with websockets.connect(url, additional_headers=headers) as socket:
            message = json.loads(await socket.recv())
    except websockets.InvalidStatus as e:
        body = (e.response.body or b"").decode(errors="replace")
        raise CheckFailed(_explain(e.response.status_code, body)) from None
    if message.get("message_type") != "session_started":
        raise CheckFailed(str(message.get("error") or message)[:300])
    return config.stt_model


async def check_audio(config: Config) -> str:
    """Confirm that both devices accept the formats used, without recording."""
    audio = pyaudio.PyAudio()
    try:
        for kind, device, rate in (
            ("input", config.input_device, 16000),
            ("output", config.output_device, 24000),
        ):
            try:
                if device is None:
                    device = getattr(audio, f"get_default_{kind}_device_info")()["index"]
                audio.is_format_supported(
                    rate,
                    **{
                        f"{kind}_device": device,
                        f"{kind}_channels": 1,
                        f"{kind}_format": pyaudio.paInt16,
                    },
                )
            except (OSError, ValueError) as e:
                raise CheckFailed(f"{kind} device: {e}") from None
        return "microphone and speakers"
    finally:
        audio.terminate()


async def run_checks(config: Config) -> bool:
    async def run(name: str, check: Awaitable[str]) -> bool:
        try:
            print(f"  OK    {name}: {await asyncio.wait_for(check, TIMEOUT)}")
            return True
        except Exception as e:
            print(f"  FAIL  {name}: {str(e) or type(e).__name__}")
            return False

    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        results = await asyncio.gather(
            run("OpenRouter", check_openrouter(config, client))
            if config.uses_openrouter
            else run("OpenAI", check_openai(config, client)),
            run("ElevenLabs voice", check_voice(config, client)),
            run("ElevenLabs transcription", check_transcription(config)),
            run("Audio", check_audio(config)),
        )
    return all(results)
