"""本地 git 模拟通道：在独立的裸仓库里用分支模拟 PR。"""

import asyncio
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from app.infra.version import ROOT
from app.modules.feedback.gate import FILES
from app.modules.feedback.releases import ChannelError, Pull, Snapshot

MAIN = "refs/heads/main"
_WHO = {
    f"GIT_{role}_{k}": v
    for role in ("AUTHOR", "COMMITTER")
    for k, v in (("NAME", "data-agent"), ("EMAIL", "release@data-agent.invalid"))
}


class LocalGitChannel:
    name = "local"

    def __init__(self, path: Path, seed: dict[str, str]) -> None:
        self._path = path.resolve()
        self._seed = seed
        self._lock = asyncio.Lock()

    def _git(self, *args: str, data: str | None = None, ok: bool = False) -> str:
        # 不继承外部的 git 环境和全局配置，避免作用到别的仓库。
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env |= _WHO | {
            "GIT_DIR": str(self._path),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        try:
            done = subprocess.run(
                ["git", *args],
                cwd=self._path,
                env=env,
                input=data,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
        except FileNotFoundError as exc:
            raise ChannelError("本机没有安装 git，无法使用本地发布通道") from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise ChannelError(f"git 执行失败：{type(exc).__name__}") from exc
        if done.returncode:
            if ok:
                return ""
            raise ChannelError(f"git {args[0]} 失败：{done.stderr.strip()[:200]}")
        return done.stdout

    def _ref(self, ref: str) -> str:
        return self._git("rev-parse", "--verify", "--quiet", ref, ok=True).strip()

    def _tree(self, files: dict[str, str]) -> str:
        """按路径逐层建树。"""

        here: list[str] = []
        below: dict[str, dict[str, str]] = {}
        for path, content in files.items():
            name, _, rest = path.partition("/")
            if rest:
                below.setdefault(name, {})[rest] = content
            else:
                blob = self._git("hash-object", "-w", "--stdin", data=content).strip()
                here.append(f"100644 blob {blob}\t{name}")
        for name, inner in below.items():
            here.append(f"040000 tree {self._tree(inner)}\t{name}")
        return self._git("mktree", data="\n".join(here) + "\n").strip()

    def _commit(self, tree: str, parents: list[str], message: str) -> str:
        args = [x for p in parents for x in ("-p", p)]
        return self._git("commit-tree", tree, *args, "-m", message).strip()

    def _ensure(self) -> None:
        if self._path.is_relative_to(ROOT) or ROOT.is_relative_to(self._path):
            raise ChannelError("本地发布仓库必须放在开发仓库之外的独立目录")
        if (self._path / "HEAD").exists():
            if self._git("rev-parse", "--is-bare-repository").strip() != "true":
                raise ChannelError("发布目录不是本地发布仓库")
            return
        if self._path.exists() and any(self._path.iterdir()):
            raise ChannelError("发布目录不为空")
        self._path.mkdir(parents=True, exist_ok=True)
        self._git("init", "--bare", "--quiet", "--initial-branch=main")
        self._git("update-ref", MAIN, self._commit(self._tree(self._seed), [], "初始配置"))

    def _head(self) -> Snapshot:
        if not (self._path / "HEAD").exists():
            # 第一次发布前不建仓库。
            return Snapshot("", dict(self._seed), None)
        self._ensure()
        sha = self._ref(MAIN)
        files = {f: self._git("show", f"{sha}:{f}") for f in FILES}
        first = self._git("rev-list", "--max-parents=0", sha).strip()
        return Snapshot(sha, files, None if sha == first else sha)

    def _open(self, branch: str, base: str, files: dict[str, str], title: str) -> Pull:
        self._ensure()
        current = self._ref(MAIN)
        if base and base != current:
            raise ChannelError("仓库已有新的提交")
        number = int(self._git("for-each-ref", "refs/pulls").count("\n")) + 1
        head = self._commit(self._tree(files), [current], title)
        self._git("update-ref", f"refs/heads/{branch}", head)
        self._git("update-ref", f"refs/pulls/{number}", head)
        return Pull(number, branch, current, head)

    def _merged(self, pull: Pull) -> str | None:
        return self._ref(f"refs/merged/{pull.number}") or None

    def _merge(self, pull: Pull, title: str) -> str:
        if self._ref(MAIN) != pull.base:
            raise ChannelError("仓库已有新的提交")
        tree = self._ref(f"{pull.head}^{{tree}}")
        sha = self._commit(tree, [pull.base, pull.head], f"合并 #{pull.number}：{title}")
        self._git(
            "update-ref",
            "--stdin",
            data=f"update {MAIN} {sha} {pull.base}\ncreate refs/merged/{pull.number} {sha}\n"
            f"delete refs/heads/{pull.branch}\n",
        )
        return sha

    def _close(self, pull: Pull) -> None:
        self._git("update-ref", "-d", f"refs/heads/{pull.branch}")

    async def _call[T](self, fn: Callable[..., T], *args: object) -> T:
        async with self._lock:
            return await asyncio.to_thread(fn, *args)

    async def head(self) -> Snapshot:
        return await self._call(self._head)

    async def open(
        self, branch: str, base: str, files: dict[str, str], title: str, body: str
    ) -> Pull:
        return await self._call(self._open, branch, base, files, title)

    async def merge(self, pull: Pull, title: str) -> str:
        return await self._call(self._merge, pull, title)

    async def close(self, pull: Pull) -> None:
        await self._call(self._close, pull)

    async def merged(self, pull: Pull) -> str | None:
        return await self._call(self._merged, pull)
