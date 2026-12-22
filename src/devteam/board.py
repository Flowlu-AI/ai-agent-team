"""Ticket boards: real Jira Cloud, or a local JSON file with the same interface."""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx

TODO, IN_PROGRESS, DONE = "To Do", "In Progress", "Done"


class BoardError(Exception):
    pass


@dataclass
class Ticket:
    key: str
    title: str
    description: str
    role: str | None = None
    status: str = TODO
    comments: list[str] = field(default_factory=list)


class Board(Protocol):
    async def create(self, title: str, description: str, role: str) -> Ticket: ...
    async def get(self, key: str) -> Ticket: ...
    async def list_open(self) -> list[Ticket]: ...
    async def move(self, key: str, status: str) -> None: ...
    async def comment(self, key: str, text: str) -> None: ...


class LocalBoard:
    def __init__(self, path: Path):
        self._path = path
        self._tickets: dict[str, Ticket] = {}
        if path.exists():
            self._tickets = {t["key"]: Ticket(**t) for t in json.loads(path.read_text("utf-8"))}

    def _save(self) -> None:
        tickets = [asdict(t) for t in self._tickets.values()]
        self._path.write_text(json.dumps(tickets, indent=2), "utf-8")

    async def create(self, title: str, description: str, role: str) -> Ticket:
        ticket = Ticket(f"LOCAL-{len(self._tickets) + 1}", title, description, role)
        self._tickets[ticket.key] = ticket
        self._save()
        return ticket

    async def get(self, key: str) -> Ticket:
        if key not in self._tickets:
            raise BoardError(f"There is no ticket {key}")
        return self._tickets[key]

    async def list_open(self) -> list[Ticket]:
        return [t for t in self._tickets.values() if t.status != DONE]

    async def move(self, key: str, status: str) -> None:
        (await self.get(key)).status = status
        self._save()

    async def comment(self, key: str, text: str) -> None:
        (await self.get(key)).comments.append(text)
        self._save()


def to_adf(text: str) -> dict[str, Any]:
    """Jira's v3 API takes rich text as Atlassian Document Format, not strings."""
    paragraphs = [
        {"type": "paragraph", "content": [{"type": "text", "text": line}] if line else []}
        for line in text.splitlines() or [""]
    ]
    return {"type": "doc", "version": 1, "content": paragraphs}


def from_adf(node: dict[str, Any] | None) -> str:
    if not node:
        return ""
    if node["type"] == "text":
        return node["text"]
    if node["type"] == "hardBreak":
        return "\n"
    text = "".join(from_adf(child) for child in node.get("content", []))
    ends_line = node["type"] in ("paragraph", "heading", "codeBlock")
    return text + "\n" if ends_line else text


class JiraBoard:
    ROLE_LABEL = "agent-"

    def __init__(
        self,
        base_url: str,
        email: str,
        token: str,
        project: str,
        issue_type: str = "Task",
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._project = project
        self._issue_type = issue_type
        self._http = httpx.AsyncClient(
            base_url=f"{base_url.rstrip('/')}/rest/api/3",
            auth=(email, token),
            timeout=30,
            transport=transport,
        )

    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise BoardError(f"Could not reach Jira: {error!r}") from error
        if response.is_error:
            raise BoardError(
                f"Jira {method} {path} failed ({response.status_code}): {response.text[:500]}"
            )
        return response.json() if response.content else None

    def _ticket(self, issue: dict[str, Any]) -> Ticket:
        fields = issue["fields"]
        roles = [
            label.removeprefix(self.ROLE_LABEL)
            for label in fields.get("labels", [])
            if label.startswith(self.ROLE_LABEL)
        ]
        comments = (fields.get("comment") or {}).get("comments", [])
        return Ticket(
            key=issue["key"],
            title=fields["summary"],
            description=from_adf(fields.get("description")).strip(),
            role=roles[0] if roles else None,
            status=fields["status"]["name"],
            comments=[from_adf(c["body"]).strip() for c in comments],
        )

    async def create(self, title: str, description: str, role: str) -> Ticket:
        fields = {
            "project": {"key": self._project},
            "issuetype": {"name": self._issue_type},
            "summary": title,
            "description": to_adf(description),
            "labels": [f"{self.ROLE_LABEL}{role}"],
        }
        created = await self._call("POST", "/issue", json={"fields": fields})
        return Ticket(created["key"], title, description, role)

    async def get(self, key: str) -> Ticket:
        params = {"fields": "summary,description,status,labels,comment"}
        return self._ticket(await self._call("GET", f"/issue/{key}", params=params))

    async def list_open(self) -> list[Ticket]:
        """The 50 most recent open tickets, which is plenty for the PM to spot duplicates."""
        body = {
            "jql": f'project = "{self._project}" AND statusCategory != Done ORDER BY created DESC',
            "fields": ["summary", "description", "status", "labels"],
            "maxResults": 50,
        }
        found = await self._call("POST", "/search/jql", json=body)
        return [self._ticket(issue) for issue in found["issues"]]

    async def move(self, key: str, status: str) -> None:
        """Transition ids differ per project, so look one up by the status it leads to."""
        found = await self._call("GET", f"/issue/{key}/transitions")
        for transition in found["transitions"]:
            if transition["to"]["name"].lower() == status.lower():
                body = {"transition": {"id": transition["id"]}}
                await self._call("POST", f"/issue/{key}/transitions", json=body)
                return
        if (await self.get(key)).status.lower() != status.lower():
            available = ", ".join(t["to"]["name"] for t in found["transitions"])
            raise BoardError(f"{key} cannot move to '{status}'. Jira offers: {available}")

    async def comment(self, key: str, text: str) -> None:
        await self._call("POST", f"/issue/{key}/comment", json={"body": to_adf(text)})
