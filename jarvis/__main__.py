"""Command line: ``python -m jarvis``."""

from __future__ import annotations

import argparse
import asyncio
import signal
import sys

from loguru import logger

from jarvis.config import Config, ConfigError, load_config
from jarvis.memory import LearningError, Memory, learn_from_conversation


async def talk(config: Config, memory: Memory) -> None:
    from pipecat.workers.runner import WorkerRunner

    from jarvis.control import CONTROL_PROMPT, NO_CONTROL_PROMPT, ComputerControl
    from jarvis.conversation import (
        SYSTEM_PROMPT,
        create_conversation,
        create_services,
        create_transport,
    )

    control = None
    if config.computer_control:
        from jarvis.desktop import Desktop

        control = ComputerControl(Desktop(), save=memory.add_line)
    abilities = CONTROL_PROMPT if control else NO_CONTROL_PROMPT

    worker = create_conversation(
        create_transport(config),
        *create_services(config, f"{SYSTEM_PROMPT}\n\n{abilities}\n\n{memory.as_prompt()}"),
        idle_minutes=config.idle_minutes,
        control=control,
        save=memory.add_line,
    )
    runner = WorkerRunner()
    await runner.add_workers(worker)
    await runner.run()


def learn(config: Config, memory: Memory) -> None:
    """Save what matters from the conversation that just ended."""
    if not memory.lines():
        return
    print("Saving what I learned. This can take a moment...")
    before = memory.facts() + memory.conversations()
    try:
        facts = asyncio.run(learn_from_conversation(config, memory))
    except (LearningError, KeyboardInterrupt) as e:
        reason = str(e) or "stopped"
        print(f"Not finished: {reason}. The conversation is kept and included next time.")
        return
    for fact in facts:
        print(f"  Remembered: {fact}")
    after = memory.facts() + memory.conversations()
    for item in before:
        if item not in after:
            print(f"  Forgot: {item}")


def show_memory(memory: Memory) -> None:
    for title, items in (
        ("Facts", memory.facts()),
        ("Conversations", memory.conversations()),
        ("Not summarised yet", [f"{who}: {text}" for _, _, who, text in memory.lines()]),
    ):
        if items:
            print(title, *(f"  {item}" for item in items), sep="\n")
    if not (memory.facts() or memory.conversations() or memory.lines()):
        print("JARVIS remembers nothing yet.")


def main() -> int:
    parser = argparse.ArgumentParser(prog="jarvis", description="Talk to JARVIS.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="test keys, models, voice and audio")
    mode.add_argument("--devices", action="store_true", help="list microphones and speakers")
    mode.add_argument("--memory", action="store_true", help="show what JARVIS remembers")
    mode.add_argument("--forget", nargs="+", metavar="LABEL", help="forget memories, e.g. F2 C5")
    mode.add_argument("--forget-everything", action="store_true", help="erase the whole memory")
    parser.add_argument("--debug", action="store_true", help="show detailed logs")
    args = parser.parse_args()

    # Transcripts can contain characters that the console's code page lacks.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    logger.remove()
    logger.add(sys.stderr, level="DEBUG" if args.debug else "ERROR")

    if args.devices:
        from jarvis.devices import list_devices

        print(list_devices())
        return 0

    if args.memory or args.forget or args.forget_everything:
        memory = Memory()
        if args.forget_everything:
            memory.forget_everything()
        elif args.forget:
            print(f"Forgot {memory.forget(args.forget)} of {len(args.forget)}.")
        show_memory(memory)
        memory.close()
        return 0

    try:
        config = load_config()
    except ConfigError as e:
        print(e)
        return 1

    from jarvis.check import CheckFailed, check_audio, run_checks

    if args.check:
        return 0 if asyncio.run(run_checks(config)) else 1

    print("Starting JARVIS...")
    try:
        # Opening a device that doesn't exist crashes Python inside PortAudio.
        asyncio.run(check_audio(config))
    except CheckFailed as e:
        print(f"Cannot use the {e}. Run 'python -m jarvis --devices' to list the choices.")
        return 1
    memory = Memory()
    try:
        asyncio.run(talk(config, memory))
    except KeyboardInterrupt:
        pass
    except OSError as e:
        print(f"Could not open the microphone or speakers: {e}")
        return 1
    # Pipecat replaces the Ctrl+C handler. Restore it, so Ctrl+C can skip the saving.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    learn(config, memory)
    memory.close()
    print("Goodbye.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
