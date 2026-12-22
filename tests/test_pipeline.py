import asyncio

import pytest

from devteam.board import DONE, IN_PROGRESS, LocalBoard
from devteam.brain import AgentError
from devteam.bus import MessageBus
from devteam.demo import IDEA, ScriptedBrain
from devteam.pipeline import Team
from devteam.workspace import Workspace


def run(tmp_path, brain, **options):
    board = LocalBoard(tmp_path / "board.json")
    bus = MessageBus(tmp_path / "messages.jsonl")
    team = Team(brain, board, Workspace(tmp_path / "app"), bus, **options)
    return board, bus, lambda: asyncio.run(team.build(IDEA))


def statuses(board):
    return {t.status for t in board._tickets.values()}


def test_bugs_and_review_findings_are_fixed_before_shipping(tmp_path):
    board, bus, build = run(tmp_path, ScriptedBrain())
    outcome = build()
    assert outcome.shipped
    assert outcome.rounds == 3
    assert statuses(board) == {DONE}
    said = [(m.sender, m.recipient, m.kind) for m in bus.messages]
    assert ("architect", "pm", "question") in said
    assert ("pm", "architect", "answer") in said
    assert ("qa", "backend", "bug") in said
    assert ("reviewer", "backend", "review") in said


def test_builders_work_at_the_same_time(tmp_path):
    _, bus, build = run(tmp_path, ScriptedBrain())
    build()
    log = [(m.sender, m.kind) for m in bus.messages]
    builders = ("backend", "frontend", "qa")
    last_start = max(log.index((role, "started")) for role in builders)
    first_done = min(log.index((role, "done")) for role in builders)
    assert last_start < first_done


def test_unapproved_work_does_not_ship(tmp_path):
    board, _, build = run(tmp_path, ScriptedBrain(), max_rounds=2)
    outcome = build()
    assert not outcome.shipped
    assert "Blank titles" in outcome.summary
    assert statuses(board) == {IN_PROGRESS}


def test_a_failing_agent_stops_the_team(tmp_path):
    class FailingFrontend(ScriptedBrain):
        async def run(self, role, phase, *args):
            if role == "frontend":
                raise AgentError("The frontend stopped early")
            return await super().run(role, phase, *args)

    _, _, build = run(tmp_path, FailingFrontend())
    with pytest.raises(AgentError, match="frontend"):
        build()
