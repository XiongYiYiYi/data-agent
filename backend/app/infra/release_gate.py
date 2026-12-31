"""在子进程里运行发布前回归，并按配置选择发布通道。"""

import asyncio
import hashlib
import json
import logging
import os
import signal
import sys
import tempfile
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

import psycopg
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from app.infra.release_git import LocalGitChannel
from app.infra.release_github import GitHubChannel
from app.infra.settings import Settings
from app.infra.version import ROOT
from app.modules.feedback.gate import FILES, GateError, GateJob, SuiteRun, dump_fixed
from app.modules.feedback.releases import Channel, ChannelError, Pull, Snapshot
from app.modules.semantic.additions import ADDITIONS_FILE, dump_additions

logger = logging.getLogger(__name__)
GATE_TIMEOUT = 3600.0
_PRIVATE = ("admin_password", "release_github_token")


def seed_files() -> dict[str, str]:
    empty = {ADDITIONS_FILE: dump_additions([]), FILES[1]: dump_fixed([])}
    return {
        f: (ROOT / f).read_text(encoding="utf-8") if (ROOT / f).exists() else empty[f]
        for f in FILES
    }


def release_dir(settings: Settings) -> Path:
    """每个数据库一个独立目录，放在开发仓库之外。"""

    if settings.release_dir:
        return Path(settings.release_dir)
    url = make_url(settings.database_url)
    key = hashlib.sha256(f"{url.host}:{url.port}/{url.database}".encode()).hexdigest()[:8]
    home = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return home / "data-agent" / "releases" / f"{url.database}-{key}"


class OffChannel:
    """关闭发布时使用，只读随代码发布的配置。"""

    name = "off"

    async def head(self) -> Snapshot:
        return Snapshot("", seed_files(), None)

    async def open(
        self, branch: str, base: str, files: dict[str, str], title: str, body: str
    ) -> Pull:
        raise ChannelError("发布通道已关闭")

    async def merge(self, pull: Pull, title: str) -> str:
        raise ChannelError("发布通道已关闭")

    async def close(self, pull: Pull) -> None:
        pass

    async def merged(self, pull: Pull) -> str | None:
        return None


def build_channel(settings: Settings) -> Channel:
    match settings.release_channel:
        case "github":
            token = settings.release_github_token
            return GitHubChannel(
                settings.release_github_repo,
                token.get_secret_value().strip() if token else "",
                settings.release_github_branch,
                seed_files(),
            )
        case "off":
            return OffChannel()
        case _:
            return LocalGitChannel(release_dir(settings), seed_files())


def _env(settings: Settings) -> dict[str, str]:
    """把当前生效的配置传给子进程，不传管理员密码和发布令牌。"""

    env = {k: v for k, v in os.environ.items() if k.lower() not in _PRIVATE}
    for name in Settings.model_fields:
        value = getattr(settings, name)
        if name in _PRIVATE or value is None:
            continue
        env[name.upper()] = value.get_secret_value() if isinstance(value, SecretStr) else str(value)
    env |= {"PYTHONPATH": str(ROOT / "backend"), "RELEASE_CHANNEL": "off"}
    return env


class SubprocessGate:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _drop(self, name: str) -> None:
        url = make_url(self._settings.database_url).set(drivername="postgresql")
        with psycopg.connect(url.render_as_string(hide_password=False), autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'.encode())

    async def __call__(self, job: GateJob) -> tuple[SuiteRun, SuiteRun]:
        name = f"gate_{uuid4().hex[:10]}"
        payload = {
            "database": name,
            "base": dict(job.base),
            "candidate": dict(job.candidate),
            "baseline": job.baseline.model_dump(mode="json") if job.baseline else None,
        }
        with tempfile.TemporaryDirectory(prefix="gate-") as tmp:
            source, target, log = (Path(tmp) / n for n in ("in.json", "out.json", "log"))
            source.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            with log.open("wb") as sink:
                proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "release_gate",
                    str(source),
                    str(target),
                    cwd=ROOT,
                    env=_env(self._settings),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=sink,
                    stderr=sink,
                    start_new_session=True,
                )
            try:
                async with asyncio.timeout(GATE_TIMEOUT):
                    await proc.wait()
            except (TimeoutError, asyncio.CancelledError) as exc:
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                await proc.wait()
                await asyncio.to_thread(self._drop, name)
                if isinstance(exc, TimeoutError):
                    raise GateError("回归超时") from exc
                raise
            if proc.returncode or not target.exists():
                logger.error("回归进程失败：%s", log.read_text(errors="replace")[-2000:])
                await asyncio.to_thread(self._drop, name)
                raise GateError("回归环境出错，详见后端日志")
            out = json.loads(target.read_text(encoding="utf-8"))
        return SuiteRun.model_validate(out["base"]), SuiteRun.model_validate(out["after"])
