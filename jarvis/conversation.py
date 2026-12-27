"""The live conversation: microphone -> text -> OpenAI -> ElevenLabs voice -> speakers.

Pipecat runs the stages concurrently, so JARVIS starts speaking before the whole
answer is written. When you talk over it, playback stops and the unspoken rest of
the answer is dropped, so the model only remembers what you actually heard.
"""

from __future__ import annotations

from collections.abc import Callable

from pipecat.frames.frames import ErrorFrame, LLMRunFrame
from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker, ProcessorUnusablePolicy
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.services.elevenlabs.stt import ElevenLabsRealtimeSTTService
from pipecat.services.elevenlabs.tts import ElevenLabsTTSService
from pipecat.services.openai.responses.llm import (
    OpenAIResponsesLLMService,
    OpenAIResponsesReasoningConfig,
)
from pipecat.services.openrouter.llm import OpenRouterLLMService
from pipecat.transports.base_transport import BaseTransport
from pipecat.transports.local.audio import LocalAudioTransport, LocalAudioTransportParams
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from jarvis.config import Config
from jarvis.control import ApprovalListener, ComputerControl, start_strategies

SYSTEM_PROMPT = """\
You are JARVIS, a personal desktop assistant: calm, capable and courteous, with a dry wit \
you use sparingly.

Everything you write is spoken aloud. Use plain sentences with no markdown, lists, emojis or \
raw links. Keep answers to one to three sentences unless asked for more detail. Reply in the \
language the user is speaking.

What you hear comes from speech recognition, so allow for misheard words and ask when a \
request is unclear. The user may interrupt you: move on to what they said without remarking \
on it.

You have a memory. When a conversation ends, what matters is saved, and anything the user asked \
you to forget is removed. Use what you remember when it helps, without reciting it. Never claim \
to remember something that is not written below.

You cannot set reminders, and you know when this conversation started but have no clock. Say so \
plainly if asked, and never pretend to have done something."""

GREETING = "Greet the user in one short sentence, by name only if you remember it."


def _create_llm(config: Config, instructions: str) -> FrameProcessor:
    # Thinking before each reply would add an audible pause, so it is off for both.
    if config.uses_openrouter:
        return OpenRouterLLMService(
            api_key=config.openai_api_key,
            settings=OpenRouterLLMService.Settings(
                model=config.openai_model,
                system_instruction=instructions,
                extra={"extra_body": {"reasoning": {"enabled": False}}},
            ),
        )
    return OpenAIResponsesLLMService(
        api_key=config.openai_api_key,
        settings=OpenAIResponsesLLMService.Settings(
            model=config.openai_model,
            system_instruction=instructions,
            reasoning=OpenAIResponsesReasoningConfig(effort="none"),
        ),
    )


def create_services(
    config: Config, instructions: str = SYSTEM_PROMPT
) -> tuple[FrameProcessor, FrameProcessor, FrameProcessor]:
    """Create the speech-to-text, language model and text-to-speech services."""
    stt = ElevenLabsRealtimeSTTService(
        api_key=config.elevenlabs_api_key,
        settings=ElevenLabsRealtimeSTTService.Settings(model=config.stt_model),
    )
    tts = ElevenLabsTTSService(
        api_key=config.elevenlabs_api_key,
        settings=ElevenLabsTTSService.Settings(model=config.tts_model, voice=config.voice_id),
    )
    return stt, _create_llm(config, instructions), tts


def create_transport(config: Config) -> LocalAudioTransport:
    """Open the microphone and speakers."""
    return LocalAudioTransport(
        LocalAudioTransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            input_device_index=config.input_device,
            output_device_index=config.output_device,
        )
    )


def create_conversation(
    transport: BaseTransport,
    stt: FrameProcessor,
    llm: FrameProcessor,
    tts: FrameProcessor,
    *,
    idle_minutes: float,
    control: ComputerControl | None = None,
    show: Callable[[str], None] = print,
    save: Callable[[str, str], None] = lambda speaker, text: None,
) -> PipelineWorker:
    """Connect the stages. ``show`` receives the transcript, one line at a time.

    ``save`` receives each speaker ("User" or "JARVIS") and what they said.
    """
    # Speech and the end of your turn are detected on this computer.
    if control:
        context = LLMContext(tools=control.tools())
        user_params = LLMUserAggregatorParams(
            user_turn_strategies=UserTurnStrategies(start=start_strategies(control.approvals))
        )
        hearing = [stt, ApprovalListener(control.approvals)]
    else:
        context, user_params, hearing = LLMContext(), None, [stt]
    user, assistant = LLMContextAggregatorPair(context, user_params=user_params)
    latency = UserBotLatencyObserver()
    failed = False

    worker = PipelineWorker(
        Pipeline([transport.input(), *hearing, user, llm, tts, transport.output(), assistant]),
        idle_timeout_secs=idle_minutes * 60,
        observers=[latency],
        processor_unusable_policy=ProcessorUnusablePolicy.END,
    )

    @worker.event_handler("on_pipeline_started")
    async def on_started(_worker, _frame):
        if failed:
            return
        show("Listening. Talk whenever you like, and press Ctrl+C to quit.")
        context.add_message({"role": "developer", "content": GREETING})
        await worker.queue_frames([LLMRunFrame()])

    @worker.event_handler("on_pipeline_error")
    async def on_error(_worker, frame: ErrorFrame):
        nonlocal failed
        if not failed:
            show("Something went wrong. 'python -m jarvis --check' tests your keys and devices.")
        failed = True
        show(f"  {frame.error}")

    @worker.event_handler("on_idle_timeout")
    async def on_idle(_worker):
        show(f"No conversation for {idle_minutes:g} minutes, so JARVIS is stopping.")

    @user.event_handler("on_user_turn_stopped")
    async def on_user_turn(_aggregator, _strategy, message):
        if message.content:
            show(f"You:    {message.content}")
            save("User", message.content)
            if control:
                control.new_request()

    @assistant.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn(_aggregator, message):
        if message.content:
            show(f"JARVIS: {message.content}{' [interrupted]' if message.interrupted else ''}")
            save("JARVIS", message.content)

    @latency.event_handler("on_latency_measured")
    async def on_latency(_observer, seconds):
        show(f"        (replied in {seconds:.1f}s)")

    return worker
