"""防造假门禁的判定逻辑。"""

import importlib.util
import subprocess
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parents[3] / "scripts" / "guard.py"
spec = importlib.util.spec_from_file_location("guard", GUARD)
assert spec is not None and spec.loader is not None
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

TEST_FILE = "backend/tests/unit/test_a.py"
TEST_BODY = "def test_a():\n    assert 1 == 1\n"


def commit(repo: Path, files: dict[str, str | None]) -> str:
    for name, content in files.items():
        target = repo / name
        if content is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

    def git(*args: str) -> str:
        return subprocess.run(
            [
                "git",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@users.noreply.github.com",
                *args,
            ],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("add", "-A")
    git("commit", "-qm", "c")
    return git("rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_first_creation_is_allowed(repo: Path) -> None:
    base = commit(repo, {"README.md": "x"})
    head = commit(
        repo,
        {
            "scripts/guard.py": "",
            "scripts/check.py": "",
            ".github/workflows/ci.yml": "",
            TEST_FILE: TEST_BODY,
        },
    )
    assert guard.find_changes(base, head) == []


def test_adding_tests_is_allowed(repo: Path) -> None:
    base = commit(repo, {"scripts/guard.py": "", TEST_FILE: TEST_BODY})
    head = commit(repo, {TEST_FILE: TEST_BODY + "\ndef test_b():\n    assert True\n"})
    assert guard.find_changes(base, head) == []


@pytest.mark.parametrize(
    "change",
    [
        {TEST_FILE: "def test_a():\n    assert True\n"},
        {TEST_FILE: ""},
        {TEST_FILE: None},
        {TEST_FILE: "pytestmark = 1\n" + TEST_BODY},
        {"scripts/check.py": "changed"},
        {".github/workflows/new.yml": "x"},
        {"pyproject.toml": "[tool.ruff]\nline-length = 200\n"},
        {"frontend/e2e/a.spec.ts": "expect(2)\n"},
    ],
)
def test_changes_need_approval(repo: Path, change: dict[str, str | None]) -> None:
    base = commit(
        repo,
        {
            "scripts/guard.py": "",
            "scripts/check.py": "",
            "pyproject.toml": "[tool.ruff]\nline-length = 100\n",
            "frontend/e2e/a.spec.ts": "expect(1)\n",
            TEST_FILE: TEST_BODY,
        },
    )
    head = commit(repo, change)
    assert len(guard.find_changes(base, head)) == 1
