"""A scripted run that needs no API key.

The "agents" here replay fixed steps, but the tickets, files, messages, parallel build, tests and
fix loops all run for real. The first backend has a bug and a gap on purpose, so that QA and the
reviewer have something to catch.
"""

import asyncio
from collections import defaultdict
from typing import Any

IDEA = "A simple to-do list where I can add tasks and tick them off."

CONTRACT = """\
# To-do API

Tasks are kept in memory. A task is `{"id": 1, "title": "Buy milk", "done": false}`.

| Method | Path | Body | Success | Errors |
|---|---|---|---|---|
| GET | /api/tasks | none | 200, list of tasks | none |
| POST | /api/tasks | `{"title": "Buy milk"}` | 201, the task | 422 when the title is blank |
| PATCH | /api/tasks/{id} | `{"done": true}` | 200, the task | 404 when there is no such task |
"""

BACKEND = """\
from fastapi import FastAPI{imports}
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel{pydantic}

app = FastAPI()
tasks: dict[int, dict] = {{}}


class NewTask(BaseModel):
{title}


class TaskUpdate(BaseModel):
    done: bool


@app.get("/api/tasks")
def list_tasks() -> list[dict]:
    return list(tasks.values())


@app.post("/api/tasks", status_code=201)
def add_task(new: NewTask) -> dict:
    task = {{"id": len(tasks) + 1, "title": new.title, "done": False}}
    tasks[task["id"]] = task
    return task


@app.patch("/api/tasks/{{task_id}}")
def update_task(task_id: int, update: TaskUpdate) -> dict:
{guard}    tasks[task_id]["done"] = update.done
    return tasks[task_id]


app.mount("/", StaticFiles(directory="frontend", html=True))
"""

GUARD = """\
    if task_id not in tasks:
        raise HTTPException(404, "There is no such task")
"""
STRICT_TITLE = "    model_config = ConfigDict(str_strip_whitespace=True)\n\n"

BACKEND_V1 = BACKEND.format(imports="", pydantic="", title="    title: str", guard="")
BACKEND_V2 = BACKEND.format(
    imports=", HTTPException", pydantic="", title="    title: str", guard=GUARD
)
BACKEND_V3 = BACKEND.format(
    imports=", HTTPException",
    pydantic=", ConfigDict, Field",
    title=STRICT_TITLE + "    title: str = Field(min_length=1)",
    guard=GUARD,
)

TESTS = """\
import pytest
from fastapi.testclient import TestClient

from backend.main import app, tasks


@pytest.fixture
def client():
    tasks.clear()
    return TestClient(app, raise_server_exceptions=False)


def test_add_and_list(client):
    created = client.post("/api/tasks", json={"title": "Buy milk"})
    assert created.status_code == 201
    assert client.get("/api/tasks").json() == [{"id": 1, "title": "Buy milk", "done": False}]


def test_tick_off(client):
    client.post("/api/tasks", json={"title": "Buy milk"})
    assert client.patch("/api/tasks/1", json={"done": True}).json()["done"] is True


def test_unknown_task_is_404(client):
    assert client.patch("/api/tasks/99", json={"done": True}).status_code == 404


def test_page_is_served(client):
    assert "To-do" in client.get("/").text
"""

BLANK_TITLE_TEST = """

@pytest.mark.parametrize("title", ["", "   "])
def test_blank_title_is_rejected(client, title):
    assert client.post("/api/tasks", json={"title": title}).status_code == 422
"""

PAGE = """\
<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>To-do</title>
<style>
  body { font: 18px system-ui; max-width: 32rem; margin: 3rem auto; padding: 0 1rem; }
  form { display: flex; gap: .5rem; }
  input[name=title] { flex: 1; min-width: 0; font: inherit; padding: .5rem; }
  button { font: inherit; }
  ul { list-style: none; padding: 0; }
  li { padding: .5rem 0; }
  .done { text-decoration: line-through; opacity: .6; }
</style>
<h1>To-do</h1>
<form><input name="title" aria-label="New task" required><button>Add</button></form>
<p role="status"></p>
<ul></ul>
<script>
  const form = document.querySelector("form");
  const list = document.querySelector("ul");
  const status = document.querySelector("[role=status]");

  async function api(method, path, body) {
    const response = await fetch(path, {
      method,
      headers: { "Content-Type": "application/json" },
      body: body && JSON.stringify(body),
    });
    if (!response.ok) throw new Error("That did not work. Please try again.");
    return response.json();
  }

  async function refresh() {
    const tasks = await api("GET", "api/tasks");
    status.textContent = tasks.length ? "" : "Nothing to do yet.";
    list.replaceChildren(...tasks.map((task) => {
      const item = document.createElement("li");
      const label = document.createElement("label");
      const box = document.createElement("input");
      const title = document.createElement("span");
      box.type = "checkbox";
      box.checked = task.done;
      box.onchange = () => attempt(() => api("PATCH", `api/tasks/${task.id}`, { done: box.checked }));
      title.textContent = " " + task.title;
      title.className = task.done ? "done" : "";
      label.append(box, title);
      item.append(label);
      return item;
    }));
  }

  async function attempt(action) {
    try { await action(); await refresh(); } catch (error) { status.textContent = error.message; }
  }

  form.onsubmit = (event) => {
    event.preventDefault();
    attempt(async () => {
      await api("POST", "api/tasks", { title: form.elements.title.value });
      form.reset();
    });
  };
  attempt(async () => {});
</script>
</html>
"""

Step = tuple[str, dict[str, Any]]


def _write(path: str, content: str) -> Step:
    return "write_file", {"path": path, "content": content}


def _ticket(owner: str, title: str, description: str) -> Step:
    return "create_ticket", {"owner": owner, "title": title, "description": description}


# For each role and phase, what happens on each successive turn: tool calls, then a closing message.
SCRIPT: dict[tuple[str, str], list[tuple[list[Step], str]]] = {
    ("pm", "plan"): [
        (
            [
                ("list_open_tickets", {}),
                _ticket("architect", "Design the to-do API", "Cover adding, listing and ticking."),
                _ticket("backend", "Build the to-do API", "Blank titles are rejected."),
                _ticket("frontend", "Build the to-do page", "Add tasks and tick them off."),
                _ticket("qa", "Test the to-do app", "Cover the main path and errors."),
            ],
            "Four tickets are ready. Version one is add, list and tick off.",
        )
    ],
    ("architect", "design"): [
        (
            [
                (
                    "ask_teammate",
                    {"teammate": "pm", "question": "Do tasks have to survive a restart?"},
                ),
                _write("docs/api.md", CONTRACT),
            ],
            "The contract has three endpoints and keeps tasks in memory.",
        )
    ],
    ("pm", "answer"): [([], "Not in version one. Keeping them in memory is fine.")],
    ("backend", "build"): [
        ([_write("backend/main.py", BACKEND_V1)], "All three endpoints are in place.")
    ],
    ("frontend", "build"): [
        (
            [
                (
                    "ask_teammate",
                    {"teammate": "architect", "question": "What comes back for a blank title?"},
                ),
                _write("frontend/index.html", PAGE),
            ],
            "The page can add tasks and tick them off, and it shows errors.",
        )
    ],
    ("architect", "answer"): [([], "A 422. Show a short message and keep what they typed.")],
    ("qa", "build"): [
        ([_write("tests/test_tasks.py", TESTS)], "Four tests cover the main path and the 404.")
    ],
    ("qa", "triage"): [
        (
            [
                (
                    "file_bug",
                    {
                        "owner": "backend",
                        "description": "PATCH /api/tasks/99 crashes with a 500. "
                        "The contract says 404 when there is no such task.",
                    },
                )
            ],
            "One real bug, in the backend. The tests are right.",
        )
    ],
    ("backend", "fix"): [
        (
            [_write("backend/main.py", BACKEND_V2), ("run_tests", {})],
            "Unknown tasks now return 404.",
        ),
        ([_write("backend/main.py", BACKEND_V3)], "Blank titles now return 422."),
    ],
    ("qa", "fix"): [
        (
            [_write("tests/test_tasks.py", TESTS + BLANK_TITLE_TEST)],
            "Added tests for empty and whitespace titles.",
        )
    ],
    ("reviewer", "review"): [
        (
            [
                ("read_file", {"path": "docs/api.md"}),
                ("read_file", {"path": "backend/main.py"}),
                (
                    "submit_review",
                    {
                        "approved": False,
                        "summary": "Blank titles are accepted, and no test covers it.",
                        "findings": [
                            {
                                "owner": "backend",
                                "description": "POST /api/tasks accepts a blank title. "
                                "Return 422 as the contract says.",
                            },
                            {"owner": "qa", "description": "Add a test for blank titles."},
                        ],
                    },
                ),
            ],
            "Changes needed before this ships.",
        ),
        (
            [
                ("read_file", {"path": "backend/main.py"}),
                (
                    "submit_review",
                    {
                        "approved": True,
                        "summary": "The code matches the contract and the tests cover it.",
                        "findings": [],
                    },
                ),
            ],
            "Approved.",
        ),
    ],
}


class ScriptedBrain:
    def __init__(self, delay: float = 0):
        self._delay = delay
        self._turns: dict[tuple[str, str], int] = defaultdict(int)

    async def run(self, role: str, phase: str, system: str, task: str, tools: list[Any]) -> str:
        turn = self._turns[role, phase]
        self._turns[role, phase] += 1
        steps, summary = SCRIPT[role, phase][turn]
        by_name = {tool.name: tool for tool in tools}
        for name, arguments in steps:
            await asyncio.sleep(self._delay)
            await by_name[name].call(arguments)
        await asyncio.sleep(self._delay)
        return summary
