"""The folder the agents build in. Each role can write only to its own part of it."""

import asyncio
import os
import signal
import sys
from dataclasses import dataclass
from pathlib import Path

WRITE_AREAS = {
    "architect": "docs",
    "backend": "backend",
    "frontend": "frontend",
    "qa": "tests",
}
CONTRACT = "docs/api.md"
IGNORED = {"__pycache__", ".pytest_cache"}


class WorkspaceError(Exception):
    pass


@dataclass(frozen=True)
class CheckResult:
    passed: bool
    output: str


class Workspace:
    def __init__(self, root: Path, test_timeout: float = 120):
        self.root = root.resolve()
        self._test_timeout = test_timeout
        for area in WRITE_AREAS.values():
            (self.root / area).mkdir(parents=True, exist_ok=True)

    def _resolve(self, path: str) -> Path:
        resolved = (self.root / path).resolve()
        if not resolved.is_relative_to(self.root):
            raise WorkspaceError(f"{path} is outside the project")
        return resolved

    def files(self) -> list[str]:
        return sorted(
            p.relative_to(self.root).as_posix()
            for p in self.root.rglob("*")
            if p.is_file() and not IGNORED & set(p.parts)
        )

    def read(self, path: str) -> str:
        target = self._resolve(path)
        if not target.is_file():
            raise WorkspaceError(f"There is no file {path}")
        try:
            return target.read_text("utf-8")
        except UnicodeDecodeError as error:
            raise WorkspaceError(f"{path} is not a text file") from error

    def write(self, role: str, path: str, content: str) -> None:
        target = self._resolve(path)
        area = WRITE_AREAS.get(role)
        if area is None:
            raise WorkspaceError(f"The {role} cannot write files")
        if not target.is_relative_to(self.root / area) or target == self.root / area:
            raise WorkspaceError(f"The {role} can only write files inside {area}/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, "utf-8")

    async def run_tests(self) -> CheckResult:
        """Run the project's tests in a separate process that never sees your credentials.

        This is not a sandbox: the code still runs as your user.
        """
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "pytest", "tests", "-q", "--tb=short", "-p", "no:cacheprovider",
            f"--rootdir={self.root}",
            cwd=self.root,
            env=clean_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )  # fmt: skip
        try:
            output, _ = await asyncio.wait_for(process.communicate(), self._test_timeout)
        except TimeoutError:
            return CheckResult(False, f"Tests timed out after {self._test_timeout:g} seconds")
        finally:
            if process.returncode is None:
                if sys.platform == "win32":
                    process.kill()
                else:
                    os.killpg(process.pid, signal.SIGKILL)
                await process.wait()
        return CheckResult(process.returncode == 0, output.decode(errors="replace")[-8000:])


def clean_env() -> dict[str, str]:
    allowed = ("PATH", "LANG", "TMPDIR", "TEMP", "SYSTEMROOT")
    env = {name: os.environ[name] for name in allowed if name in os.environ}
    return env | {"PYTHONPATH": ".", "PYTHONDONTWRITEBYTECODE": "1"}
