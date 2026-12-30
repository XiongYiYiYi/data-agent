"""确定写入执行日志的代码版本。"""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def code_version(configured: str) -> str:
    """优先用配置的提交号，其次读本地 git，都没有时记为 unknown。"""

    if configured:
        return configured[:64]
    try:
        done = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return done.stdout.strip() or "unknown"
