"""What does an agent's thinking. ClaudeBrain is the real one; demo.py has a scripted stand-in."""

from collections import Counter
from typing import Any, Protocol

from anthropic import AsyncAnthropic

DEFAULT_MODEL = "claude-opus-5-6"


class AgentError(Exception):
    """An agent could not finish its turn."""


class Brain(Protocol):
    async def run(self, role: str, phase: str, system: str, task: str, tools: list[Any]) -> str:
        """Work on the task, calling tools as needed, and return the agent's closing message."""
        ...


class ClaudeBrain:
    def __init__(
        self,
        client: AsyncAnthropic,
        model: str = DEFAULT_MODEL,
        effort: str = "medium",
        max_output_tokens: int = 300_000,
        max_steps: int = 40,
    ):
        self._client = client
        self._model = model
        self._effort = effort
        self._max_output_tokens = max_output_tokens
        self._max_steps = max_steps
        self.usage: Counter[str] = Counter()

    async def run(self, role: str, phase: str, system: str, task: str, tools: list[Any]) -> str:
        self._check_budget()
        runner = self._client.beta.messages.tool_runner(
            model=self._model,
            max_tokens=64_000,
            max_iterations=self._max_steps,
            system=system,
            messages=[{"role": "user", "content": task}],
            tools=tools,
            output_config={"effort": self._effort},
            cache_control={"type": "ephemeral"},
            # If a safety classifier declines a turn, let the API retry it on another model.
            # Message threads can skip that fallback, so they are off.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            thread=False,
            stream=True,
        )
        message = None
        async for stream in runner:
            message = await stream.get_final_message()
            self._count(message.usage)
            if message.stop_reason == "tool_use":
                self._check_budget()
        if message is None or message.stop_reason != "end_turn":
            reason = message.stop_reason if message else "no reply"
            hint = f" after {self._max_steps} steps" if reason == "tool_use" else ""
            raise AgentError(f"The {role} stopped early during {phase}: {reason}{hint}")
        return "".join(block.text for block in message.content if block.type == "text").strip()

    def _count(self, usage: Any) -> None:
        self.usage["input"] += usage.input_tokens
        self.usage["cache_write"] += usage.cache_creation_input_tokens or 0
        self.usage["cache_read"] += usage.cache_read_input_tokens or 0
        self.usage["output"] += usage.output_tokens

    def _check_budget(self) -> None:
        if self.usage["output"] >= self._max_output_tokens:
            raise AgentError(
                f"The team used its limit of {self._max_output_tokens:,} output tokens"
            )
