"""The order of work: plan, design, build in parallel, then test and review until it is ready."""

import asyncio
from collections import defaultdict
from collections.abc import Coroutine
from dataclasses import dataclass
from typing import Any

from devteam.board import DONE, IN_PROGRESS, Board, Ticket
from devteam.brain import AgentError, Brain
from devteam.bus import MessageBus
from devteam.roles import system_prompt
from devteam.tools import Finding, TeamState, reading_tools, tools_for
from devteam.workspace import CONTRACT, Workspace


@dataclass(frozen=True)
class Outcome:
    shipped: bool
    rounds: int
    summary: str


async def together(*jobs: Coroutine[Any, Any, None]) -> None:
    """Run jobs at the same time. If one fails, cancel the rest and raise its error."""
    try:
        async with asyncio.TaskGroup() as group:
            for job in jobs:
                group.create_task(job)
    except* Exception as errors:
        raise errors.exceptions[0] from None


class Team:
    def __init__(
        self,
        brain: Brain,
        board: Board,
        workspace: Workspace,
        bus: MessageBus,
        max_rounds: int = 4,
    ):
        self._brain = brain
        self._board = board
        self._workspace = workspace
        self._bus = bus
        self._max_rounds = max_rounds
        self._state = TeamState()

    async def build(self, request: str) -> Outcome:
        await self._work("pm", "plan", f"Plan this request:\n\n{request}")
        roles = {ticket.role for ticket in self._state.tickets}
        if missing := {"architect", "backend", "qa"} - roles:
            raise AgentError(f"The pm made no ticket for: {', '.join(sorted(missing))}")

        await self._start("architect")
        await self._work("architect", "design", f"Write {CONTRACT} for these tickets.")
        if CONTRACT not in self._workspace.files():
            raise AgentError(f"The architect did not write {CONTRACT}")

        builders = [role for role in ("backend", "frontend", "qa") if role in roles]
        await together(*(self._build_part(role) for role in builders))

        outcome = await self._test_and_review()
        for ticket in self._state.tickets:
            await self._board.comment(ticket.key, outcome.summary)
            if outcome.shipped:
                await self._board.move(ticket.key, DONE)
        return outcome

    async def _build_part(self, role: str) -> None:
        await self._start(role)
        await self._work(role, "build", f"Do your ticket, following {CONTRACT}.")

    async def _test_and_review(self) -> Outcome:
        """The pipeline runs the tests itself, so no agent can just claim that they pass."""
        blocker = ""
        for round_number in range(1, self._max_rounds + 1):
            result = await self._workspace.run_tests()
            self._bus.post("pipeline", "team", "tests", "passed" if result.passed else "failed")
            if result.passed:
                self._state.review = None
                await self._work("reviewer", "review", "All tests pass. Review the project.")
                review = self._state.review
                if review is None:
                    raise AgentError("The reviewer did not submit a review")
                if review.approved:
                    return Outcome(True, round_number, f"Shipped. {review.summary}")
                blocker = f"The reviewer asked for changes: {review.summary}"
                findings = review.findings
            else:
                self._state.bugs = []
                task = f"The test suite failed. Work out why and act on it.\n\n{result.output}"
                await self._work("qa", "triage", task)
                blocker = "Tests were failing."
                findings = self._state.bugs
            if round_number < self._max_rounds:
                await self._fix(findings)
        return Outcome(False, self._max_rounds, f"Not shipped. {blocker}")

    async def _fix(self, findings: list[Finding]) -> None:
        by_owner: dict[str, list[str]] = defaultdict(list)
        for finding in findings:
            by_owner[finding.owner].append(finding.description)
        # A contract change has to land before anyone codes against it.
        if contract_problems := by_owner.pop("architect", None):
            await self._fix_part("architect", contract_problems)
        await together(*(self._fix_part(role, problems) for role, problems in by_owner.items()))

    async def _fix_part(self, role: str, problems: list[str]) -> None:
        listed = "\n".join(f"- {problem}" for problem in problems)
        await self._work(role, "fix", f"Fix these problems in your part:\n{listed}")

    async def _start(self, role: str) -> None:
        for ticket in self._tickets_for(role):
            await self._board.move(ticket.key, IN_PROGRESS)

    def _tickets_for(self, role: str) -> list[Ticket]:
        return [ticket for ticket in self._state.tickets if ticket.role == role]

    def _context(self) -> str:
        tickets = "\n\n".join(
            f"{t.key} ({t.role}): {t.title}\n{t.description}" for t in self._state.tickets
        )
        return f"The team's tickets:\n\n{tickets}\n\n" if tickets else ""

    async def _work(self, role: str, phase: str, task: str) -> None:
        self._bus.post(role, "team", "started", phase)
        tools = tools_for(role, self._workspace, self._board, self._bus, self._state, self._answer)
        summary = await self._brain.run(
            role, phase, system_prompt(role), self._context() + task, tools
        )
        self._bus.post(role, "team", "done", summary)

    async def _answer(self, sender: str, recipient: str, question: str) -> str:
        """Have the recipient answer. They can read files but not ask on, so chats cannot loop."""
        self._bus.post(sender, recipient, "question", question)
        task = (
            f"{self._context()}The {sender} asks you:\n\n{question}\n\n"
            "Reply with just the answer. Read the project files if you need to."
        )
        reply = await self._brain.run(
            recipient, "answer", system_prompt(recipient), task, reading_tools(self._workspace)
        )
        self._bus.post(recipient, sender, "answer", reply)
        return reply
