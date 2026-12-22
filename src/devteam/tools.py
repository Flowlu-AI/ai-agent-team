"""The tools each agent is given. A role gets only what its job needs."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from anthropic import beta_async_tool
from anthropic.lib.tools import ToolError
from pydantic import BaseModel

from devteam.board import Board, BoardError, Ticket
from devteam.bus import MessageBus
from devteam.workspace import Workspace, WorkspaceError

Owner = Literal["architect", "backend", "frontend", "qa"]
Teammate = Literal["pm", "architect", "backend", "frontend", "qa", "reviewer"]
Ask = Callable[[str, str, str], Awaitable[str]]


class Finding(BaseModel):
    owner: Owner
    description: str


@dataclass
class Review:
    approved: bool
    summary: str
    findings: list[Finding]


@dataclass
class TeamState:
    """What the agents have handed in so far, which the pipeline acts on."""

    tickets: list[Ticket] = field(default_factory=list)
    bugs: list[Finding] = field(default_factory=list)
    review: Review | None = None


def _describe(ticket: Ticket) -> str:
    head = f"{ticket.key} [{ticket.status}] ({ticket.role or 'unassigned'}) {ticket.title}"
    return "\n".join([head, ticket.description, *(f"Comment: {c}" for c in ticket.comments)])


def reading_tools(workspace: Workspace) -> list[Any]:
    @beta_async_tool
    async def list_files() -> str:
        """List every file in the project."""
        return "\n".join(workspace.files()) or "The project is empty."

    @beta_async_tool
    async def read_file(path: str) -> str:
        """Read one project file.

        Args:
            path: Path from the project root, such as docs/api.md.
        """
        try:
            return workspace.read(path)
        except WorkspaceError as error:
            raise ToolError(str(error)) from error

    return [list_files, read_file]


def tools_for(
    role: str,
    workspace: Workspace,
    board: Board,
    bus: MessageBus,
    state: TeamState,
    ask: Ask,
) -> list[Any]:
    @beta_async_tool
    async def ask_teammate(teammate: Teammate, question: str) -> str:
        """Ask a teammate a question and wait for the answer.

        Args:
            teammate: Who to ask.
            question: One specific question, with the context they need to answer it.
        """
        if teammate == role:
            raise ToolError("You cannot ask yourself")
        return await ask(role, teammate, question)

    @beta_async_tool
    async def write_file(path: str, content: str) -> str:
        """Create or replace a project file. You can only write in your own folder.

        Args:
            path: Path from the project root, such as backend/main.py.
            content: The complete file content.
        """
        try:
            workspace.write(role, path, content)
        except WorkspaceError as error:
            raise ToolError(str(error)) from error
        bus.post(role, "team", "file", path)
        return f"Wrote {path}"

    @beta_async_tool
    async def run_tests() -> str:
        """Run the project's test suite and get its output."""
        result = await workspace.run_tests()
        return ("PASSED\n" if result.passed else "FAILED\n") + result.output

    @beta_async_tool
    async def list_open_tickets() -> str:
        """List the open tickets on the board."""
        try:
            tickets = await board.list_open()
        except BoardError as error:
            raise ToolError(str(error)) from error
        return "\n\n".join(map(_describe, tickets)) or "There are no open tickets."

    @beta_async_tool
    async def create_ticket(title: str, description: str, owner: Owner) -> str:
        """Create a ticket and assign it to a teammate.

        Args:
            title: Short summary of the outcome.
            description: The user need, then acceptance criteria, one per line.
            owner: The teammate who will do the work.
        """
        try:
            ticket = await board.create(title, description, owner)
        except BoardError as error:
            raise ToolError(str(error)) from error
        state.tickets.append(ticket)
        bus.post(role, owner, "ticket", f"{ticket.key}: {title}")
        return f"Created {ticket.key}"

    @beta_async_tool
    async def file_bug(owner: Literal["architect", "backend", "frontend"], description: str) -> str:
        """Report a bug to the teammate who has to fix it.

        Args:
            owner: Whose code or contract is wrong.
            description: What happens, what the contract says should happen, and how to see it.
        """
        state.bugs.append(Finding(owner=owner, description=description))
        bus.post(role, owner, "bug", description)
        return "Bug filed"

    @beta_async_tool
    async def submit_review(approved: bool, summary: str, findings: list[Finding]) -> str:
        """Submit your review verdict.

        Args:
            approved: True when the code is ready to ship as it is.
            summary: The verdict in one or two sentences.
            findings: What must change and who owns it. Empty when approved.
        """
        if approved == bool(findings):
            raise ToolError("Approve with no findings, or list the findings that block approval")
        state.review = Review(approved, summary, findings)
        for finding in findings:
            bus.post(role, finding.owner, "review", finding.description)
        return "Review submitted"

    own = {
        "pm": [list_open_tickets, create_ticket],
        "architect": [write_file],
        "backend": [write_file, run_tests],
        "frontend": [write_file],
        "qa": [write_file, run_tests, file_bug],
        "reviewer": [run_tests, submit_review],
    }
    return [*reading_tools(workspace), ask_teammate, *own[role]]
