"""Command line entry point."""

import argparse
import asyncio
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import anthropic

from devteam.board import Board, BoardError, JiraBoard, LocalBoard
from devteam.brain import DEFAULT_MODEL, AgentError, Brain, ClaudeBrain
from devteam.bus import Message, MessageBus
from devteam.demo import IDEA, ScriptedBrain
from devteam.pipeline import Team
from devteam.roles import ROLES
from devteam.workspace import Workspace, clean_env

RUNS = Path("runs")
COLORS = {"pm": 35, "architect": 36, "backend": 32, "frontend": 33, "qa": 34, "reviewer": 31}


def show(message: Message) -> None:
    def name(who: str) -> str:
        label = ROLES.get(who, who.capitalize())
        color = COLORS.get(who) if sys.stdout.isatty() else None
        return f"\033[1;{color}m{label}\033[0m" if color else label

    direct = message.recipient != "team"
    who = f"{name(message.sender)} -> {name(message.recipient)}" if direct else name(message.sender)
    print(f"{who} [{message.kind}] {message.text}", flush=True)


def jira_from_env() -> JiraBoard:
    names = ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN", "JIRA_PROJECT_KEY")
    if missing := [name for name in names if not os.environ.get(name)]:
        raise BoardError(f"Set these to use Jira: {', '.join(missing)}")
    issue_type = os.environ.get("JIRA_ISSUE_TYPE") or "Task"
    return JiraBoard(*(os.environ[name] for name in names), issue_type=issue_type)


async def build(args: argparse.Namespace) -> int:
    is_demo = args.command == "demo"
    jira = None if is_demo or not args.jira else jira_from_env()
    run_dir = RUNS / datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True)
    board: Board = jira or LocalBoard((run_dir if is_demo else RUNS) / "board.json")

    brain: Brain
    if is_demo:
        brain, request = ScriptedBrain(delay=0.4), IDEA
        print("Scripted demo: the agents' lines are pre-written, the rest is real.\n")
    else:
        brain = ClaudeBrain(
            anthropic.AsyncAnthropic(),
            model=os.environ.get("DEVTEAM_MODEL") or DEFAULT_MODEL,
            effort=os.environ.get("DEVTEAM_EFFORT") or "medium",
            max_output_tokens=args.max_output_tokens,
        )
        request = args.idea
        if args.ticket:
            ticket = await board.get(args.ticket)
            request = f"{ticket.key}: {ticket.title}\n\n{ticket.description}"

    app_dir = run_dir / "app"
    bus = MessageBus(run_dir / "messages.jsonl", show)
    team = Team(brain, board, Workspace(app_dir), bus)
    try:
        outcome = await team.build(request)
    finally:
        if isinstance(brain, ClaudeBrain):
            used = ", ".join(f"{count:,} {kind}" for kind, count in brain.usage.items())
            print(f"\nTokens used: {used or 'none'}")
    if not is_demo and args.ticket:
        await board.comment(args.ticket, outcome.summary)
    print(f"\n{outcome.summary}")
    print(f"App: {app_dir}\nConversation: {run_dir / 'messages.jsonl'}")
    if outcome.shipped:
        print(f"Open it with: devteam serve {app_dir}")
    return 0 if outcome.shipped else 1


def serve(app_dir: Path, port: int) -> int:
    if not (app_dir / "backend" / "main.py").is_file():
        print(f"There is no app in {app_dir}", file=sys.stderr)
        return 1
    command = [sys.executable, "-m", "uvicorn", "backend.main:app", "--port", str(port)]
    return subprocess.run(command, cwd=app_dir, env=clean_env()).returncode


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="devteam", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="scripted run, no API key needed")
    run = commands.add_parser("run", help="build something with the real agents")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("idea", nargs="?", help="what to build, in plain words")
    source.add_argument("--ticket", help="build an existing ticket, such as ABC-12")
    run.add_argument("--jira", action="store_true", help="use Jira instead of the local board")
    run.add_argument("--max-output-tokens", type=int, default=300_000, help="spending guard")
    serve_app = commands.add_parser("serve", help="open an app that the team built")
    serve_app.add_argument("app_dir", type=Path)
    serve_app.add_argument("--port", type=int, default=8000)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return (
            serve(args.app_dir, args.port) if args.command == "serve" else asyncio.run(build(args))
        )
    except (AgentError, BoardError, anthropic.AnthropicError) as error:
        print(f"\nStopped: {error}", file=sys.stderr)
        return 1
    except TypeError as error:
        # The SDK has no dedicated error for missing credentials.
        if "authentication method" not in str(error):
            raise
        print("\nStopped: set ANTHROPIC_API_KEY or run `ant auth login` first", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
