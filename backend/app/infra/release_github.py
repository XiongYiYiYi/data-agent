"""GitHub 发布通道，通过 REST 接口建分支、提交、开 PR、合并和关闭。"""

import base64
import logging
import re
from typing import Any

import httpx

from app.modules.feedback.gate import FILES
from app.modules.feedback.releases import ChannelError, Pull, Snapshot
from app.modules.semantic.additions import ADDITIONS_FILE

logger = logging.getLogger(__name__)

API = "https://api.github.com"
# 合并提交说明里的标记，用来认出由质量闭环发布的提交。
MARK = "Improve-Release: "


class GitHubChannel:
    name = "github"

    def __init__(
        self,
        repo: str,
        token: str,
        base: str,
        seed: dict[str, str],
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not token:
            raise ValueError("GitHub 发布通道需要配置 RELEASE_GITHUB_REPO 和 RELEASE_GITHUB_TOKEN")
        self._base = base
        self._seed = seed
        self._client = httpx.AsyncClient(
            base_url=f"{API}/repos/{repo}",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=20,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _call(self, method: str, path: str, missing: bool = False, **kw: Any) -> Any:
        try:
            response = await self._client.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise ChannelError(f"GitHub 请求失败：{type(exc).__name__}") from exc
        if missing and response.status_code == 404:
            return None
        if response.is_error:
            raise ChannelError(f"GitHub 返回 {response.status_code}（{method} {path}）")
        try:
            return response.json() if response.content else None
        except ValueError as exc:
            raise ChannelError("GitHub 返回了无法解析的内容") from exc

    async def _tip(self) -> str:
        return (await self._call("GET", f"/git/ref/heads/{self._base}"))["object"]["sha"]

    async def head(self) -> Snapshot:
        sha = await self._tip()
        files: dict[str, str] = {}
        for f in FILES:
            found = await self._call("GET", f"/contents/{f}", missing=True, params={"ref": sha})
            files[f] = base64.b64decode(found["content"]).decode() if found else self._seed[f]
        commits = await self._call(
            "GET", "/commits", params={"sha": sha, "path": ADDITIONS_FILE, "per_page": 20}
        )
        version = next(
            (c["sha"] for c in commits if MARK in c["commit"]["message"]),
            None,
        )
        return Snapshot(sha, files, version)

    async def _drop(self, branch: str) -> None:
        try:
            await self._call("DELETE", f"/git/refs/heads/{branch}")
        except ChannelError as exc:
            logger.warning("删除分支失败：%s", exc)

    async def open(
        self, branch: str, base: str, files: dict[str, str], title: str, body: str
    ) -> Pull:
        parent = await self._call("GET", f"/git/commits/{base}")
        tree = await self._call(
            "POST",
            "/git/trees",
            json={
                "base_tree": parent["tree"]["sha"],
                "tree": [
                    {"path": f, "mode": "100644", "type": "blob", "content": files[f]}
                    for f in FILES
                ],
            },
        )
        commit = await self._call(
            "POST",
            "/git/commits",
            json={"message": f"{title}\n\n{MARK}{branch}", "tree": tree["sha"], "parents": [base]},
        )
        head = commit["sha"]
        await self._call("POST", "/git/refs", json={"ref": f"refs/heads/{branch}", "sha": head})
        try:
            pull = await self._call(
                "POST",
                "/pulls",
                json={"title": title, "head": branch, "base": self._base, "body": body},
            )
        except ChannelError:
            await self._drop(branch)
            raise
        return Pull(pull["number"], branch, base, head, pull.get("html_url"))

    async def merge(self, pull: Pull, title: str) -> str:
        # 回归针对的是开 PR 时的配置，期间配置被改过就不能合并。
        if await self._tip() != pull.base:
            now = await self.head()
            then = await self._call(
                "GET", f"/contents/{ADDITIONS_FILE}", missing=True, params={"ref": pull.base}
            )
            old = base64.b64decode(then["content"]).decode() if then else self._seed[ADDITIONS_FILE]
            if now.files[ADDITIONS_FILE] != old:
                raise ChannelError("回归期间仓库里的配置已被改动")
        done = await self._call(
            "PUT",
            f"/pulls/{pull.number}/merge",
            json={
                "sha": pull.head,
                "merge_method": "squash",
                "commit_title": f"{title} (#{pull.number})",
                "commit_message": f"{MARK}{pull.branch}",
            },
        )
        await self._drop(pull.branch)
        return done["sha"]

    async def close(self, pull: Pull) -> None:
        await self._call("PATCH", f"/pulls/{pull.number}", json={"state": "closed"})
        await self._drop(pull.branch)

    async def merged(self, pull: Pull) -> str | None:
        found = await self._call("GET", f"/pulls/{pull.number}")
        return found.get("merge_commit_sha") if found.get("merged") else None
