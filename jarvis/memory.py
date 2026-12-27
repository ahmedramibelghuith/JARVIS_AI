"""What JARVIS remembers between conversations, kept in one SQLite file on this computer.

Every line is saved as it is said. When a conversation ends, one model request turns those
lines into a short summary and lasting facts, and the word-for-word lines are deleted. If that
request fails or JARVIS is closed early, the lines stay and are included next time.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

import httpx

from jarvis.config import Config

# Not in the project folder: SQLite cannot lock files there when the folder is inside WSL.
MEMORY_FILE = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Jarvis" / "memory.db"

RECENT_CONVERSATIONS = 10
RECENT_LINES = 12
MAX_FACT_LENGTH = 300
ATTEMPTS = 2
TIMEOUT = 25

INSTRUCTIONS = """\
You maintain the long-term memory of JARVIS, a voice assistant. You are given what it already \
remembers and the transcript of its latest conversation with the user. The transcript comes \
from speech recognition and may contain misheard words.

Reply with only a JSON object:
{"summary": "...", "new_facts": ["..."], "forget": ["F1"]}

summary: one or two sentences on what was discussed, for picking the topic up later.
new_facts: lasting facts about the user, such as their name, preferences, projects, plans and \
people in their life, and anything they asked JARVIS to remember. Each is one short \
self-contained sentence starting with "The user". Only include what the user said or clearly \
confirmed, never JARVIS's own statements or guesses. Skip small talk, anything already \
remembered, and passwords, codes and card or account numbers. Often this list is empty.
forget: labels of existing memories to delete. Usually empty. When the user asks to forget \
something, check every line under "Already remembered" and list the label of each one that \
mentions it, both facts (F) and past conversations (C). Also list facts that the new \
conversation replaces.
If the user asked to forget something, the summary must not say what it was: write only that \
they asked you to forget something."""

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "new_facts": {"type": "array", "items": {"type": "string"}},
        "forget": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "new_facts", "forget"],
    "additionalProperties": False,
}


class LearningError(Exception):
    """The conversation could not be summarised. Its lines are still saved."""


class Memory:
    """Facts are labelled F1, F2... and past conversations C1, C2..."""

    def __init__(self, path: Path = MEMORY_FILE):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        # Overwrite deleted text, so that forgotten things really leave the file.
        self._db.execute("PRAGMA secure_delete = ON")
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL UNIQUE);
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL, summary TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS lines (
                id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL,
                speaker TEXT NOT NULL, text TEXT NOT NULL);
            """
        )

    def close(self) -> None:
        self._db.close()

    def add_line(self, speaker: str, text: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO lines (time, speaker, text) VALUES (?, ?, ?)",
                (datetime.now().isoformat(" ", "minutes"), speaker, text),
            )

    def lines(self) -> list[tuple[int, str, str, str]]:
        """Lines that have not been summarised yet, as (id, time, speaker, text)."""
        return self._db.execute("SELECT id, time, speaker, text FROM lines ORDER BY id").fetchall()

    def facts(self) -> list[str]:
        rows = self._db.execute("SELECT id, text FROM facts ORDER BY id")
        return [f"F{id}: {text}" for id, text in rows]

    def conversations(self, limit: int = -1) -> list[str]:
        rows = self._db.execute(
            "SELECT id, time, summary FROM conversations ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [f"C{id}: ({time}) {summary}" for id, time, summary in reversed(rows)]

    def forget(self, labels: Iterable[str]) -> int:
        """Delete memories by label. Returns how many existed."""
        count = 0
        with self._db:
            for label in labels:
                table = {"F": "facts", "C": "conversations"}.get(label[:1].upper())
                if table and label[1:].isdecimal():
                    count += self._db.execute(
                        f"DELETE FROM {table} WHERE id = ?", (int(label[1:]),)
                    ).rowcount
        return count

    def forget_everything(self) -> None:
        with self._db:
            for table in ("facts", "conversations", "lines"):
                self._db.execute(f"DELETE FROM {table}")

    def discard_lines(self, last_id: int) -> None:
        with self._db:
            self._db.execute("DELETE FROM lines WHERE id <= ?", (last_id,))

    def learn(self, last_id: int, time: str, summary: str, facts: list[str]) -> None:
        """Replace the lines up to ``last_id`` with what was learned from them."""
        with self._db:
            self._db.execute(
                "INSERT INTO conversations (time, summary) VALUES (?, ?)", (time, summary)
            )
            self._db.executemany(
                "INSERT OR IGNORE INTO facts (text) VALUES (?)", [(f,) for f in facts]
            )
            self._db.execute("DELETE FROM lines WHERE id <= ?", (last_id,))

    def as_prompt(self) -> str:
        """Describe the memories for JARVIS's instructions."""
        now = datetime.now().strftime("%A %d %B %Y, %H:%M")
        parts = [f"This conversation started on {now}."]
        sections = (
            ("What you remember about the user:", self.facts()),
            ("Earlier conversations, oldest first:", self.conversations(RECENT_CONVERSATIONS)),
            (
                "The end of your last conversation:",
                [f"{speaker}: {text}" for _, _, speaker, text in self.lines()[-RECENT_LINES:]],
            ),
        )
        for title, items in sections:
            if items:
                parts.append("\n".join([title, *items]))
        if len(parts) == 1:
            parts.append("You have no memories of the user yet.")
        return "\n\n".join(parts)


def _parse(content: str) -> tuple[str, list[str], list[str]]:
    """Read the model's reply, tolerating text or code fences around the JSON."""
    try:
        data = json.loads(content[content.index("{") : content.rindex("}") + 1])
        summary, facts, forget = data["summary"], data["new_facts"], data["forget"]
    except (ValueError, KeyError, TypeError):
        raise LearningError("the model's reply was not in the expected format") from None
    if not isinstance(summary, str) or not summary.strip():
        raise LearningError("the model returned no summary")
    if not all(isinstance(x, list) and all(isinstance(i, str) for i in x) for x in (facts, forget)):
        raise LearningError("the model's reply was not in the expected format")
    facts = [f.strip() for f in facts if 0 < len(f.strip()) <= MAX_FACT_LENGTH]
    return summary.strip(), facts, [label.strip() for label in forget]


async def _ask(config: Config, client: httpx.AsyncClient, prompt: str) -> str:
    if config.uses_openrouter:
        url = "https://openrouter.ai/api/v1/chat/completions"
        options = {"reasoning": {"enabled": False}}
    else:
        url = "https://api.openai.com/v1/chat/completions"
        options = {"reasoning_effort": "none", "store": False}
    try:
        response = await client.post(
            url,
            headers={"Authorization": f"Bearer {config.openai_api_key}"},
            json={
                "model": config.openai_model,
                "messages": [
                    {"role": "system", "content": INSTRUCTIONS},
                    {"role": "user", "content": prompt},
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "memory", "strict": True, "schema": SCHEMA},
                },
                **options,
            },
        )
        if response.status_code != 200:
            raise LearningError(f"the model service answered HTTP {response.status_code}")
        return response.json()["choices"][0]["message"]["content"] or ""
    except httpx.HTTPError as e:
        raise LearningError(f"the model service could not be reached ({type(e).__name__})") from None
    except (ValueError, KeyError, IndexError, TypeError):
        raise LearningError("the model service sent an unexpected reply") from None


async def learn_from_conversation(
    config: Config, memory: Memory, client: httpx.AsyncClient | None = None
) -> list[str]:
    """Summarise the saved lines into memory. Returns the new facts."""
    lines = memory.lines()
    if not lines:
        return []
    last_id, last_time = lines[-1][0], lines[-1][1]
    if not any(speaker == "User" for _, _, speaker, _ in lines):
        memory.discard_lines(last_id)
        return []

    remembered = memory.facts() + memory.conversations()
    prompt = "Already remembered:\n{}\n\nTranscript:\n{}".format(
        "\n".join(remembered) or "(nothing)",
        "\n".join(f"[{time}] {speaker}: {text}" for _, time, speaker, text in lines),
    )

    async with client or httpx.AsyncClient(timeout=TIMEOUT) as http:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                summary, facts, forget = _parse(await _ask(config, http, prompt))
                break
            except LearningError:
                if attempt == ATTEMPTS:
                    raise
    # Only what the model was shown can be forgotten.
    shown = {item.split(":", 1)[0] for item in remembered}
    memory.forget(label for label in forget if label in shown)
    memory.learn(last_id, last_time, summary, facts)
    return facts
