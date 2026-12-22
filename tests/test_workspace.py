import asyncio

import pytest

from devteam.workspace import Workspace, WorkspaceError


@pytest.mark.parametrize(
    ("role", "path"),
    [
        ("backend", "tests/test_api.py"),
        ("backend", "backend/../tests/test_api.py"),
        ("backend", "../outside.py"),
        ("backend", "/tmp/outside.py"),
        ("backend", "backend"),
        ("reviewer", "backend/main.py"),
    ],
)
def test_roles_cannot_write_outside_their_area(tmp_path, role, path):
    with pytest.raises(WorkspaceError):
        Workspace(tmp_path).write(role, path, "x")


def test_cannot_read_outside_the_project(tmp_path):
    (tmp_path / "secret").write_text("x")
    with pytest.raises(WorkspaceError):
        Workspace(tmp_path / "app").read("../secret")


def test_generated_code_does_not_see_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    workspace = Workspace(tmp_path)
    code = "import os\ndef test_env():\n    assert 'ANTHROPIC_API_KEY' not in os.environ\n"
    workspace.write("qa", "tests/test_env.py", code)
    assert asyncio.run(workspace.run_tests()).passed


def test_hanging_tests_are_stopped(tmp_path):
    workspace = Workspace(tmp_path, test_timeout=1)
    workspace.write("qa", "tests/test_hang.py", "def test_hang():\n    while True: pass\n")
    result = asyncio.run(workspace.run_tests())
    assert not result.passed
    assert "timed out" in result.output


def test_having_no_tests_is_a_failure(tmp_path):
    assert not asyncio.run(Workspace(tmp_path).run_tests()).passed
