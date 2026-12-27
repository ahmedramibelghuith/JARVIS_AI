"""Run the real conversation on recorded speech, with stand-ins for the cloud and the devices.

Speech detection, turn-taking and interruption are the real thing: only the
microphone, the speakers and the three paid services are replaced.
"""

import asyncio
import signal
import time
import wave
from pathlib import Path

import pytest
from pipecat.frames.frames import (
    FunctionCallFromLLM,
    InputAudioRawFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    OutputAudioRawFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.services.llm_service import LLMService
from pipecat.services.settings import LLMSettings, TTSSettings
from pipecat.services.tts_service import TTSService
from pipecat.transports.base_input import BaseInputTransport
from pipecat.transports.base_output import BaseOutputTransport
from pipecat.transports.base_transport import TransportParams
from pipecat.workers.runner import WorkerRunner

from jarvis.__main__ import main
from jarvis.config import load_config
from jarvis.control import ComputerControl
from jarvis.conversation import create_conversation, create_services
from jarvis.memory import Memory
from test_control import FakeDesktop

FIXTURES = Path(__file__).parent / "fixtures"
CHUNK = 640  # 20 ms at 16 kHz, 16-bit
LLM_SETTINGS = (
    "model", "system_instruction", "temperature", "max_tokens", "top_p", "top_k",
    "frequency_penalty", "presence_penalty", "seed", "filter_incomplete_user_turns",
    "user_turn_completion_config",
)  # fmt: skip
LONG_ANSWER = [f"This is sentence number {i} of a long answer. " for i in range(1, 11)]


def speech(name: str) -> bytes:
    with wave.open(str(FIXTURES / name)) as f:
        assert (f.getframerate(), f.getnchannels(), f.getsampwidth()) == (16000, 1, 2)
        return f.readframes(f.getnframes())


class FakeMicrophone(BaseInputTransport):
    """Sends silence in real time, or whatever was last given to ``say``."""

    def __init__(self, params):
        super().__init__(params)
        self._pending = b""
        self._feeder = None

    def say(self, audio: bytes):
        self._pending = audio

    async def start(self, frame):
        await super().start(frame)
        await self.set_transport_ready(frame)
        self._feeder = asyncio.create_task(self._feed())

    async def cleanup(self):
        if self._feeder:
            self._feeder.cancel()
        await super().cleanup()

    async def _feed(self):
        due = time.monotonic()
        while True:
            chunk, self._pending = self._pending[:CHUNK], self._pending[CHUNK:]
            await self.push_audio_frame(
                InputAudioRawFrame(chunk.ljust(CHUNK, b"\0"), sample_rate=16000, num_channels=1)
            )
            due += 0.02
            await asyncio.sleep(max(0, due - time.monotonic()))


class FakeSpeakers(BaseOutputTransport):
    """Takes as long as real speakers would, and notes when sound was last played."""

    def __init__(self, params):
        super().__init__(params)
        self.last_sound = 0.0

    async def start(self, frame):
        await super().start(frame)
        await self.set_transport_ready(frame)

    async def write_frame(self, frame):
        if not isinstance(frame, OutputAudioRawFrame):
            return False
        await asyncio.sleep(len(frame.audio) / 2 / frame.sample_rate)
        if any(frame.audio):
            self.last_sound = time.monotonic()
        return True


class FakeTransport:
    def __init__(self):
        params = TransportParams(audio_in_enabled=True, audio_out_enabled=True)
        self.mic, self.speakers = FakeMicrophone(params), FakeSpeakers(params)

    def input(self):
        return self.mic

    def output(self):
        return self.speakers


class FakeTranscriber(FrameProcessor):
    """Returns the next scripted line each time speech detection hears a pause."""

    def __init__(self, lines):
        super().__init__()
        self._lines = list(lines)

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        if isinstance(frame, VADUserStoppedSpeakingFrame) and self._lines:
            await self.push_frame(
                TranscriptionFrame(self._lines.pop(0), "", "now", finalized=True)
            )


class FakeModel(FrameProcessor):
    """Gives one scripted answer per request, and records what it was sent."""

    def __init__(self, answers):
        super().__init__()
        self._answers = list(answers)
        self.requests = []

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if not isinstance(frame, LLMContextFrame):
            await self.push_frame(frame, direction)
            return
        self.requests.append([dict(m) for m in frame.context.get_messages()])
        await self.push_frame(LLMFullResponseStartFrame())
        for sentence in self._answers.pop(0):
            await self.push_frame(LLMTextFrame(sentence))
        await self.push_frame(LLMFullResponseEndFrame())


class FakeVoice(TTSService):
    """Speaks each sentence as one second of noise."""

    def __init__(self):
        super().__init__(
            push_start_frame=True,
            push_stop_frames=True,
            sample_rate=24000,
            settings=TTSSettings(model=None, voice=None, language=None),
        )

    async def run_tts(self, text, context_id):
        yield TTSAudioRawFrame(b"\x10\x10" * 24000, 24000, 1, context_id=context_id)


async def until(condition, timeout, what):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        await asyncio.sleep(0.02)


async def test_talking_over_jarvis_stops_it_and_gets_an_answer():
    transport = FakeTransport()
    model = FakeModel([["Hello. "], LONG_ANSWER, ["I cannot tell the time. "]])
    lines, saved = [], []
    worker = create_conversation(
        transport,
        FakeTranscriber(["Tell me about the solar system.", "What time is it?"]),
        model,
        FakeVoice(),
        idle_minutes=1,
        show=lines.append,
        save=lambda speaker, text: saved.append((speaker, text)),
    )
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    running = asyncio.create_task(runner.run())
    try:
        await until(lambda: any("JARVIS: Hello." in x for x in lines), 15, "the greeting")

        transport.mic.say(speech("question.wav"))
        await until(lambda: len(model.requests) == 2, 15, "the first question")
        asked = time.monotonic()
        await until(lambda: transport.speakers.last_sound > asked + 1, 10, "the long answer")

        transport.mic.say(speech("interrupt.wav"))
        interrupted = time.monotonic()
        await until(lambda: any("[interrupted]" in x for x in lines), 5, "the interruption")
        noticed = time.monotonic()
        assert noticed - interrupted < 1.5
        await asyncio.sleep(0.4)
        # The 40 ms chunk already on its way to the speakers is allowed to finish.
        assert transport.speakers.last_sound - noticed < 0.1, "kept talking when interrupted"

        await until(lambda: len(model.requests) == 3, 15, "the second question")
        await until(lambda: any("cannot tell the time" in x for x in lines), 10, "the last answer")
    finally:
        await runner.cancel()
        await asyncio.wait_for(running, 10)

    assert [speaker for speaker, _ in saved] == ["JARVIS", "User", "JARVIS", "User", "JARVIS"]
    assert saved[1] == ("User", "Tell me about the solar system.")
    assert "number 10" not in saved[2][1]

    # The model must remember only the part of the long answer that was heard.
    history = " ".join(str(m["content"]) for m in model.requests[2])
    assert "What time is it?" in history
    assert "number 10" not in history


async def test_ctrl_c_stops_cleanly():
    lines = []
    worker = create_conversation(
        FakeTransport(),
        FakeTranscriber([]),
        FakeModel([["Hello. "]]),
        FakeVoice(),
        idle_minutes=1,
        show=lines.append,
    )
    runner = WorkerRunner()
    await runner.add_workers(worker)
    previous = signal.getsignal(signal.SIGINT)
    try:
        running = asyncio.create_task(runner.run())
        await until(lambda: any("Hello" in x for x in lines), 15, "the greeting")
        signal.raise_signal(signal.SIGINT)
        await asyncio.wait_for(running, 10)
    finally:
        signal.signal(signal.SIGINT, previous)


@pytest.mark.parametrize("control", ["on", "off"])
def test_quitting_the_app_saves_what_was_learned(monkeypatch, tmp_path, capsys, control):
    """Run the actual command, press Ctrl+C after the greeting, and look at the memory."""

    class QuittingMemory(Memory):
        def add_line(self, speaker, text):
            super().add_line(speaker, text)
            asyncio.get_running_loop().call_later(0.1, signal.raise_signal, signal.SIGINT)

    async def fake_ask(_config, _client, prompt):
        assert "User: I like tea." in prompt and "JARVIS: Hello." in prompt
        return '{"summary": "Tea.", "new_facts": ["The user likes tea."], "forget": ["F1"]}'

    async def audio_ok(_config):
        return ""

    path = tmp_path / "memory.db"
    earlier = Memory(path)
    earlier.learn(0, "2026-01-01 10:00", "Coffee.", ["The user likes coffee."])
    earlier.add_line("User", "I like tea.")
    earlier.close()

    config = load_config(
        {"OPENAI_API_KEY": "x", "ELEVENLABS_API_KEY": "y", "JARVIS_COMPUTER_CONTROL": control}
    )
    monkeypatch.setattr("sys.argv", ["jarvis"])
    monkeypatch.setattr("jarvis.__main__.load_config", lambda: config)
    monkeypatch.setattr("jarvis.__main__.Memory", lambda: QuittingMemory(path))
    monkeypatch.setattr("jarvis.check.check_audio", audio_ok)
    monkeypatch.setattr("jarvis.memory._ask", fake_ask)
    monkeypatch.setattr("jarvis.conversation.create_transport", lambda _config: FakeTransport())
    monkeypatch.setattr(
        "jarvis.conversation.create_services",
        lambda _config, _prompt: (FakeTranscriber([]), FakeModel([["Hello. "]]), FakeVoice()),
    )
    previous = signal.getsignal(signal.SIGINT)
    try:
        assert main() == 0
        assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
    finally:
        signal.signal(signal.SIGINT, previous)

    output = capsys.readouterr().out
    assert "Remembered: The user likes tea." in output
    assert "Forgot: F1: The user likes coffee." in output
    saved = Memory(path)
    assert saved.facts() == ["F2: The user likes tea."] and saved.lines() == []
    saved.close()


async def test_real_services_accept_our_settings():
    config = load_config({"OPENAI_API_KEY": "x", "ELEVENLABS_API_KEY": "y"})
    stt, llm, tts = create_services(config)
    assert stt._settings.model == config.stt_model
    assert llm._settings.model == config.openai_model
    assert llm._settings.reasoning.effort == "none"
    assert tts._settings.voice == config.voice_id


async def test_openrouter_key_never_goes_to_openai():
    config = load_config({"OPENAI_API_KEY": "sk-or-v1-x", "ELEVENLABS_API_KEY": "y"})
    _, llm, _ = create_services(config)
    assert str(llm._client.base_url).startswith("https://openrouter.ai/")
    params = llm.build_chat_completion_params({"messages": []})
    assert params["extra_body"]["reasoning"] == {"enabled": False}


class FakeAgent(LLMService):
    """Asks for one click, then reports the result it was given."""

    def __init__(self):
        super().__init__(settings=LLMSettings(**dict.fromkeys(LLM_SETTINGS)))
        self.requests = 0
        self.result = ""

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if not isinstance(frame, LLMContextFrame):
            await self.push_frame(frame, direction)
            return
        self.requests += 1
        await self.push_frame(LLMFullResponseStartFrame())
        if self.requests == 2:
            await self.run_function_calls(
                [FunctionCallFromLLM("click", "call-1", {"number": 2}, frame.context)]
            )
        else:
            self.result = str(frame.context.get_messages()[-1]["content"])
            await self.push_frame(LLMTextFrame("Hello. " if self.requests == 1 else "Done. "))
        await self.push_frame(LLMFullResponseEndFrame())


@pytest.mark.parametrize("answer, clicks", [("Yes, go ahead.", 1), ("No.", 0)])
async def test_a_spoken_answer_decides_whether_the_action_happens(answer, clicks):
    transport, agent, desktop, lines = FakeTransport(), FakeAgent(), FakeDesktop(), []
    control = ComputerControl(desktop, show=lines.append)
    worker = create_conversation(
        transport,
        FakeTranscriber(["Send the message.", answer]),
        agent,
        FakeVoice(),
        idle_minutes=1,
        control=control,
        show=lines.append,
    )
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    running = asyncio.create_task(runner.run())
    try:
        await until(lambda: any("JARVIS: Hello." in x for x in lines), 15, "the greeting")
        transport.mic.say(speech("question.wav"))
        await until(lambda: control.approvals.pending, 15, "the approval question")
        assert any("Shall I click Send in Mail?" in x for x in lines)
        await asyncio.sleep(0.5)
        assert desktop.done == [], "acted before being allowed to"

        transport.mic.say(speech("yes.wav"))
        await until(lambda: any("JARVIS: Done." in x for x in lines), 15, "the report")
    finally:
        await runner.cancel()
        await asyncio.wait_for(running, 10)
    assert len(desktop.done) == clicks
    assert ("Active window" in agent.result) == bool(clicks)
    assert not any("[interrupted]" in x for x in lines)
