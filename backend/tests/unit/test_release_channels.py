"""回归门禁、回归题文件和两种发布通道。"""

import base64
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.infra.release_gate import _env, build_channel, release_dir, seed_files
from app.infra.release_git import LocalGitChannel
from app.infra.release_github import GitHubChannel
from app.infra.settings import Settings
from app.infra.version import ROOT
from app.modules.feedback.gate import (
    FIXED_FILE,
    CaseOutcome,
    SuiteRun,
    diffs,
    dump_fixed,
    fixed_case,
    judge,
    load_fixed,
)
from app.modules.feedback.releases import ChannelError, Pull
from app.modules.semantic.additions import ADDITIONS_FILE
from evals.gate import fixed_cases

SEED = seed_files()
NEXT = {**SEED, ADDITIONS_FILE: "additions: [] # 新\n"}


def run(*bad: str, n: int = 6, kind: str = "status", extra: tuple[str, ...] = ()) -> SuiteRun:
    ids = [*(f"c{i}" for i in range(n)), *extra]
    return SuiteRun(
        planned=len(ids),
        results=[
            CaseOutcome(id=i, question=i, passed=i not in bad, failure=kind if i in bad else None)
            for i in ids
        ],
    )


def test_judge() -> None:
    base = run("c5")
    assert judge(base, run("c0", "c1", "c5", extra=("new",)), "new").passed
    assert not judge(base, run("c0", "c1", "c2", extra=("new",)), "new").passed
    failed = judge(base, run("new", extra=("new",)), "new")
    assert not failed.passed and "新题通过" in failed.summary
    assert not judge(base, run(), "new").passed
    assert judge(base, run(), None).passed
    for kind in ("leak", "number"):
        assert not judge(base, run("c5", kind=kind), None).passed
    short = SuiteRun(planned=6, results=run().results[:3])
    assert not judge(base, short, None).passed
    assert not judge(short, run(), None).passed


def test_fixed_file() -> None:
    expect = {"metrics": ["gmv"], "start": "2026-09-20", "end": "2026-10-05"}
    case = fixed_case("a" * 32, "all", "流水", expect)
    assert case.user == "hq" and case.notice
    assert load_fixed(dump_fixed([case])) == [case]
    fixed_cases((ROOT / FIXED_FILE).read_text(encoding="utf-8"))
    (graded,) = fixed_cases(dump_fixed([case]))
    assert graded.id == "fixed-aaaaaaaaaaaa" and graded.expect and graded.notice


def test_channel_settings() -> None:
    assert Settings.model_fields["release_channel"].default == "off"
    assert build_channel(Settings(release_channel="local")).name == "local"
    assert not release_dir(Settings()).resolve().is_relative_to(ROOT)
    with pytest.raises(ValueError):
        build_channel(Settings(release_channel="github"))
    env = _env(Settings(admin_password=SecretStr("x"), release_github_token=SecretStr("y")))
    assert "ADMIN_PASSWORD" not in env and "RELEASE_GITHUB_TOKEN" not in env
    assert env["RELEASE_CHANNEL"] == "off"


async def test_local_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_DIR", str(ROOT / ".git"))
    repo = tmp_path / "repo"
    ch = LocalGitChannel(repo, SEED)
    start = await ch.head()
    assert start.files == SEED and start.version is None and not repo.exists()

    dropped = await ch.open("improve/a", start.sha, NEXT, "甲", "")
    await ch.close(dropped)
    assert await ch.merged(dropped) is None
    assert (await ch.head()).version is None

    pull = await ch.open("improve/b", (await ch.head()).sha, NEXT, "乙", "")
    assert pull.number == 2
    sha = await ch.merge(pull, "乙")
    assert await ch.merged(pull) == sha
    now = await LocalGitChannel(repo, SEED).head()
    assert (now.sha, now.version, now.files) == (sha, sha, NEXT)
    with pytest.raises(ChannelError, match="新的提交"):
        await ch.open("improve/c", pull.base, NEXT, "丙", "")
    assert [d.path for d in diffs(SEED, NEXT)] == [ADDITIONS_FILE]

    with pytest.raises(ChannelError, match="开发仓库之外"):
        await LocalGitChannel(ROOT / "releases", SEED).open("x", "", NEXT, "x", "")
    assert not (ROOT / "releases").exists()


class FakeGitHub:
    """只实现通道用到的接口。"""

    def __init__(self) -> None:
        self.commits: dict[str, dict[str, Any]] = {
            "c0": {"files": dict(SEED), "message": "初始", "parent": None}
        }
        self.trees: dict[str, dict[str, str]] = {"t-c0": dict(SEED)}
        self.refs = {"main": "c0"}
        self.pulls: dict[int, dict[str, Any]] = {}
        self.calls: list[str] = []
        self.broken = False

    def _add(self, files: dict[str, str], message: str, parent: str) -> str:
        sha = f"c{len(self.commits)}"
        self.commits[sha] = {"files": files, "message": message, "parent": parent}
        self.trees[f"t-{sha}"] = files
        return sha

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.github.com"
        assert request.headers["authorization"] == "Bearer secret"
        path = request.url.path.removeprefix("/repos/o/r")
        self.calls.append(f"{request.method} {path}")
        body = json.loads(request.content) if request.content else {}
        if self.broken:
            return httpx.Response(500, json={"message": "secret"})
        parts = path.strip("/").split("/")
        match request.method, parts:
            case "GET", ["git", "ref", "heads", *name]:
                return httpx.Response(200, json={"object": {"sha": self.refs["/".join(name)]}})
            case "GET", ["contents", *name]:
                files = self.commits[request.url.params["ref"]]["files"]
                content = base64.b64encode(files["/".join(name)].encode()).decode()
                return httpx.Response(200, json={"content": content})
            case "GET", ["commits"]:
                out, sha = [], request.url.params["sha"]
                while sha:
                    c = self.commits[sha]
                    out.append({"sha": sha, "commit": {"message": c["message"]}})
                    sha = c["parent"]
                return httpx.Response(200, json=out)
            case "GET", ["git", "commits", sha]:
                return httpx.Response(200, json={"tree": {"sha": f"t-{sha}"}})
            case "POST", ["git", "trees"]:
                files = self.trees[body["base_tree"]] | {
                    t["path"]: t["content"] for t in body["tree"]
                }
                self.trees["new"] = files
                return httpx.Response(201, json={"sha": "new"})
            case "POST", ["git", "commits"]:
                sha = self._add(self.trees[body["tree"]], body["message"], body["parents"][0])
                return httpx.Response(201, json={"sha": sha})
            case "POST", ["git", "refs"]:
                self.refs[body["ref"].removeprefix("refs/heads/")] = body["sha"]
                return httpx.Response(201, json={})
            case "DELETE", ["git", "refs", "heads", *name]:
                del self.refs["/".join(name)]
                return httpx.Response(204)
            case "POST", ["pulls"]:
                n = len(self.pulls) + 1
                self.pulls[n] = {"head": self.refs[body["head"]], "state": "open"}
                return httpx.Response(201, json={"number": n, "html_url": f"https://x/{n}"})
            case "PUT", ["pulls", n, "merge"]:
                pull = self.pulls[int(n)]
                assert body["sha"] == pull["head"]
                sha = self._add(
                    self.commits[pull["head"]]["files"], body["commit_message"], self.refs["main"]
                )
                self.refs["main"] = sha
                pull |= {"merged": True, "merge_commit_sha": sha}
                return httpx.Response(200, json={"sha": sha})
            case "PATCH", ["pulls", n]:
                self.pulls[int(n)]["state"] = body["state"]
                return httpx.Response(200, json={})
            case "GET", ["pulls", n]:
                return httpx.Response(200, json=self.pulls[int(n)])
        return httpx.Response(404)


async def test_github() -> None:
    hub = FakeGitHub()
    ch = GitHubChannel("o/r", "secret", "main", SEED, httpx.MockTransport(hub.handle))
    start = await ch.head()
    assert (start.sha, start.files, start.version) == ("c0", SEED, None)

    dropped = await ch.open("improve/a", "c0", NEXT, "甲", "说明")
    assert dropped.url == "https://x/1" and await ch.merged(dropped) is None
    await ch.close(dropped)
    assert hub.pulls[1]["state"] == "closed" and list(hub.refs) == ["main"]

    pull = await ch.open("improve/b", "c0", NEXT, "乙", "说明")
    sha = await ch.merge(pull, "乙")
    assert await ch.merged(pull) == sha and list(hub.refs) == ["main"]
    now = await ch.head()
    assert (now.version, now.files) == (sha, NEXT)

    stale = await ch.open("improve/c", "c0", SEED, "丙", "说明")
    with pytest.raises(ChannelError, match="已被改动"):
        await ch.merge(stale, "丙")

    hub.refs["main"] = hub._add({**NEXT, FIXED_FILE: "cases: [] # 改\n"}, "手改", sha)
    with pytest.raises(ChannelError, match="已被改动"):
        await ch.merge(Pull(9, "improve/d", sha, sha), "丁")

    hub.broken = True
    with pytest.raises(ChannelError, match="500") as caught:
        await ch.head()
    assert "secret" not in str(caught.value)
    await ch.aclose()
