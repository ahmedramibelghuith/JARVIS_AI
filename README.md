# JARVIS

A voice assistant for Windows that you can interrupt, that remembers you, and that can use your
apps. Vision and a wake word come next.

Microphone → ElevenLabs transcription → OpenAI or OpenRouter → ElevenLabs voice → speakers, connected by
[Pipecat](https://github.com/pipecat-ai/pipecat). Speech and end-of-turn detection run locally.

## Set up

Needs Python 3.11 or newer. In PowerShell, from this folder:

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

If this folder is inside WSL, create the environment on the Windows drive instead, where it loads
much faster. `start.cmd` looks there too:

```powershell
py -m venv $env:LOCALAPPDATA\Jarvis\venv
```

Put your ElevenLabs key and your OpenAI key in `.env`. An OpenRouter key (`sk-or-...`) also works
as `OPENAI_API_KEY`: JARVIS then uses `openrouter/free`, which picks a free model at random for
each reply. Set `OPENAI_MODEL` to choose one. Then test the keys:

```powershell
.venv\Scripts\python -m jarvis --check
```

The check makes one tiny paid request to each service.

## Talk

Double-click `start.cmd`, or run:

```powershell
.venv\Scripts\python -m jarvis
```

Use headphones. There is no echo cancellation, so on speakers JARVIS can hear and interrupt
itself. Press Ctrl+C to quit.

**While JARVIS is running, everything the microphone picks up is streamed to ElevenLabs**, which
also uses your credits. It stops by itself after 5 minutes without conversation.

## Options

| Command | Use |
|---|---|
| `--check` | Test the keys, models, voice and audio devices |
| `--devices` | List microphones and speakers |
| `--memory` | Show what JARVIS remembers |
| `--forget F2 C5` | Forget those facts or conversations |
| `--forget-everything` | Erase the whole memory |
| `--debug` | Show detailed logs, including what is said |

Models, voice, devices and the idle limit are set in `.env`. JARVIS's personality is
`SYSTEM_PROMPT` in `jarvis/conversation.py`.

## Computer control

JARVIS can open apps and websites, read the active window, click, type, press keys and scroll.
Code, not the model, decides when it must ask you first:

| Action | Approval |
|---|---|
| Opening apps, reading, scrolling, volume and media keys | None |
| Opening a website | None, until JARVIS has read a window. Then once per site |
| Clicking and typing | One "yes" per app and conversation |
| Pressing Enter, most shortcuts, unnamed buttons, terminals, and buttons that look like send, delete, buy, install or confirm | Every time |

Answer out loud with a plain "yes" or "no". Anything else, or 45 seconds of silence, counts as no.
Talk over JARVIS to stop it. The risky buttons are recognised by their names in English and French,
so an unusual name can slip through: watch what it does in apps you have approved.

It never types into password fields, cannot see images, and cannot control apps running as
administrator. **What JARVIS reads in the active window is sent to OpenAI or OpenRouter.** Set
`JARVIS_COMPUTER_CONTROL=off` in `.env` to turn all of this off.

## Memory

JARVIS keeps facts about you and summaries of past conversations in
`%LOCALAPPDATA%\Jarvis\memory.db` on this computer. When you quit, one model request turns the conversation into a summary and new facts,
and the word-for-word transcript is deleted. If that fails, the transcript is kept for next time.

You can say "remember that..." or "forget that..." and it takes effect when the conversation
ends. Check with `--memory` when it matters, since the model decides what to delete. The facts, the last 10 summaries and any unsummarised lines are part of JARVIS's
instructions, so they are sent to OpenAI or OpenRouter with every reply. The file is not encrypted.

## Tests

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

They need no keys, microphone or speakers.
