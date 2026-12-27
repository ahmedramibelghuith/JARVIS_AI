import json

import httpx
import pytest

from jarvis.config import load_config
from jarvis.memory import LearningError, Memory, learn_from_conversation

OPENROUTER = load_config({"OPENAI_API_KEY": "sk-or-v1-x", "ELEVENLABS_API_KEY": "y"})
OPENAI = load_config({"OPENAI_API_KEY": "sk-x", "ELEVENLABS_API_KEY": "y"})


@pytest.fixture
def memory(tmp_path):
    memory = Memory(tmp_path / "data" / "memory.db")
    yield memory
    memory.close()


def model(*replies):
    """A stand-in for the model service that gives each reply once, and records requests."""
    replies, requests = list(replies), []

    def handle(request):
        requests.append(request)
        reply = replies.pop(0)
        if isinstance(reply, int):
            return httpx.Response(reply)
        content = reply if isinstance(reply, str) else json.dumps(reply)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    return httpx.AsyncClient(transport=httpx.MockTransport(handle)), requests


def reply(summary="They talked.", new_facts=(), forget=()):
    return {"summary": summary, "new_facts": list(new_facts), "forget": list(forget)}


async def test_facts_and_summary_survive_a_restart(tmp_path):
    path = tmp_path / "memory.db"
    memory = Memory(path)
    memory.add_line("User", "I prefer tea.")
    client, requests = model(reply("They discussed tea.", ["The user prefers tea."]))
    assert await learn_from_conversation(OPENROUTER, memory, client) == ["The user prefers tea."]
    assert "I prefer tea." in requests[0].content.decode()
    memory.close()

    memory = Memory(path)
    prompt = memory.as_prompt()
    assert "The user prefers tea." in prompt and "They discussed tea." in prompt
    assert memory.lines() == []
    memory.close()


@pytest.mark.parametrize("bad", [429, "I cannot do that", "[]", {"summary": "x"}, reply(summary=" ")])
async def test_failure_keeps_the_conversation_for_next_time(memory, bad):
    memory.add_line("User", "I live in Oslo.")
    client, requests = model(bad, bad)
    with pytest.raises(LearningError):
        await learn_from_conversation(OPENROUTER, memory, client)
    assert len(requests) == 2
    assert "I live in Oslo." in memory.as_prompt()

    client, _ = model(429, "```json\n" + json.dumps(reply(new_facts=["The user lives in Oslo."])) + "\n```")
    assert await learn_from_conversation(OPENROUTER, memory, client) == ["The user lives in Oslo."]


async def test_only_the_requested_memories_are_forgotten(memory):
    memory.add_line("User", "x")
    client, _ = model(reply(new_facts=["The user likes jazz.", "The user has a cat."]))
    await learn_from_conversation(OPENROUTER, memory, client)
    memory.add_line("User", "Forget that I like jazz.")
    client, _ = model(reply(forget=["F1", "F99", "facts", "", "C"]))
    await learn_from_conversation(OPENROUTER, memory, client)
    assert memory.facts() == ["F2: The user has a cat."]
    assert len(memory.conversations()) == 2
    assert memory.forget(["f2", "c1", "nope"]) == 2


async def test_forgotten_text_leaves_the_file(tmp_path):
    path = tmp_path / "memory.db"
    memory = Memory(path)
    memory.add_line("User", "zebra-secret")
    assert b"zebra-secret" in path.read_bytes()
    memory.forget_everything()
    memory.close()
    assert b"zebra-secret" not in path.read_bytes()


async def test_a_greeting_alone_costs_no_request(memory):
    memory.add_line("JARVIS", "Hello.")
    client, requests = model()
    assert await learn_from_conversation(OPENROUTER, memory, client) == []
    assert requests == [] and memory.lines() == []


@pytest.mark.parametrize(
    "config, host", [(OPENROUTER, "openrouter.ai"), (OPENAI, "api.openai.com")]
)
async def test_key_goes_only_to_its_own_provider(memory, config, host):
    memory.add_line("User", "Hi.")
    client, requests = model(reply())
    await learn_from_conversation(config, memory, client)
    assert [r.url.host for r in requests] == [host]
