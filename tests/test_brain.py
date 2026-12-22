"""ClaudeBrain against a fake API: the real SDK and tool loop, with canned replies."""

import asyncio
import json

import httpx2
import pytest
from anthropic import AsyncAnthropic, DefaultAsyncHttpxClient, beta_async_tool

from devteam.brain import AgentError, ClaudeBrain


def reply(stop_reason, block, delta):
    message = {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6",
        "content": [], "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 1},
    }  # fmt: skip
    events = [
        {"type": "message_start", "message": message},
        {"type": "content_block_start", "index": 0, "content_block": block},
        {"type": "content_block_delta", "index": 0, "delta": delta},
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": 50},
        },
        {"type": "message_stop"},
    ]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


def says(text, stop_reason="end_turn"):
    return reply(stop_reason, {"type": "text", "text": ""}, {"type": "text_delta", "text": text})


def calls(name, arguments):
    block = {"type": "tool_use", "id": "toolu_1", "name": name, "input": {}}
    delta = {"type": "input_json_delta", "partial_json": json.dumps(arguments)}
    return reply("tool_use", block, delta)


def run(replies, **options):
    requests, greeted = [], []

    def handler(request):
        requests.append(json.loads(request.content))
        headers = {"content-type": "text/event-stream"}
        return httpx2.Response(200, headers=headers, text=replies[len(requests) - 1])

    @beta_async_tool
    async def greet(name: str) -> str:
        """Greet someone."""
        greeted.append(name)
        return f"Hello {name}"

    async def go():
        http = DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler))
        async with AsyncAnthropic(api_key="test", http_client=http) as client:
            brain = ClaudeBrain(client, **options)
            return await brain.run("qa", "build", "You test.", "Go", [greet]), brain.usage

    return go, requests, greeted


def test_runs_tools_until_the_agent_is_done():
    go, requests, greeted = run([calls("greet", {"name": "Ada"}), says("All done")])
    text, usage = asyncio.run(go())
    assert text == "All done"
    assert greeted == ["Ada"]
    assert usage["output"] == 100
    assert requests[0]["model"] == "claude-opus-5-6"
    assert requests[1]["messages"][-1]["content"][0]["tool_use_id"] == "toolu_1"


def test_a_cut_off_reply_is_an_error():
    go, _, _ = run([says("Half an ans", "max_tokens")])
    with pytest.raises(AgentError, match="max_tokens"):
        asyncio.run(go())


def test_running_out_of_steps_is_an_error():
    go, _, _ = run([calls("greet", {"name": "Ada"})] * 2, max_steps=2)
    with pytest.raises(AgentError, match="after 2 steps"):
        asyncio.run(go())


def test_the_token_limit_stops_the_agent():
    go, requests, _ = run([calls("greet", {"name": "Ada"})] * 9, max_output_tokens=100)
    with pytest.raises(AgentError, match="limit of 100"):
        asyncio.run(go())
    assert len(requests) == 2
