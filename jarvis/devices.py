"""List the microphones and speakers that JARVIS can use."""

from __future__ import annotations

import pyaudio


def _readable(name: str) -> str:
    """Undo PortAudio's UTF-8 names being decoded as Windows-1252 ("PÃ©riphÃ©rique")."""
    try:
        name = name.encode("cp1252").decode("utf-8")
    except UnicodeError:
        pass
    return " ".join(name.split())


def list_devices() -> str:
    audio = pyaudio.PyAudio()
    try:
        # The other Windows audio systems repeat the same devices, and some of
        # them refuse the sample rates used here.
        api = audio.get_default_host_api_info()
        lines = []
        for title, channels, default in (
            ("Microphones (JARVIS_INPUT_DEVICE)", "maxInputChannels", "defaultInputDevice"),
            ("Speakers (JARVIS_OUTPUT_DEVICE)", "maxOutputChannels", "defaultOutputDevice"),
        ):
            lines.append(title)
            for i in range(api["deviceCount"]):
                device = audio.get_device_info_by_host_api_device_index(api["index"], i)
                if device[channels]:
                    mark = "  <- default" if device["index"] == api[default] else ""
                    lines.append(f"  {device['index']:>2}  {_readable(device['name'])}{mark}")
        return "\n".join(lines)
    finally:
        audio.terminate()
