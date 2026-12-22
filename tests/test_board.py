import asyncio
import json

import httpx
import pytest

from devteam.board import DONE, BoardError, JiraBoard, LocalBoard, from_adf, to_adf


def jira(handler):
    transport = httpx.MockTransport(handler)
    return JiraBoard("https://x.atlassian.net/", "me@x.com", "token", "ABC", transport=transport)


def test_adf_round_trip():
    assert from_adf(to_adf("Need\n\n- one")) == "Need\n\n- one\n"


def test_jira_create_sends_adf_and_role_label():
    def handler(request):
        assert request.url.path == "/rest/api/3/issue"
        assert request.headers["authorization"].startswith("Basic ")
        fields = json.loads(request.content)["fields"]
        assert fields["project"] == {"key": "ABC"}
        assert fields["labels"] == ["agent-qa"]
        assert fields["description"]["type"] == "doc"
        return httpx.Response(201, json={"id": "1", "key": "ABC-1"})

    ticket = asyncio.run(jira(handler).create("Test it", "All of it", "qa"))
    assert (ticket.key, ticket.role) == ("ABC-1", "qa")


def test_jira_reads_tickets():
    issue = {
        "key": "ABC-1",
        "fields": {
            "summary": "Build it",
            "description": to_adf("Please"),
            "status": {"name": "To Do"},
            "labels": ["other", "agent-backend"],
        },
    }

    def handler(request):
        assert request.url.path == "/rest/api/3/search/jql"
        return httpx.Response(200, json={"issues": [issue], "isLast": True})

    [ticket] = asyncio.run(jira(handler).list_open())
    assert (ticket.title, ticket.description, ticket.role) == ("Build it", "Please", "backend")


def test_jira_move_finds_the_transition_by_status():
    posted = []

    def handler(request):
        if request.method == "POST":
            posted.append(json.loads(request.content))
            return httpx.Response(204)
        transitions = [{"id": "11", "to": {"name": "To Do"}}, {"id": "31", "to": {"name": "Done"}}]
        return httpx.Response(200, json={"transitions": transitions})

    asyncio.run(jira(handler).move("ABC-1", DONE))
    assert posted == [{"transition": {"id": "31"}}]


def test_jira_errors_are_reported():
    board = jira(lambda request: httpx.Response(401, text="Bad token"))
    with pytest.raises(BoardError, match="401.*Bad token"):
        asyncio.run(board.get("ABC-1"))


def test_local_board_persists(tmp_path):
    async def use():
        board = LocalBoard(tmp_path / "board.json")
        ticket = await board.create("Build it", "Please", "backend")
        await board.move(ticket.key, DONE)
        await board.comment(ticket.key, "Shipped")

    asyncio.run(use())
    ticket = asyncio.run(LocalBoard(tmp_path / "board.json").get("LOCAL-1"))
    assert (ticket.status, ticket.comments) == (DONE, ["Shipped"])
