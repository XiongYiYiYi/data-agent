"""从后端 OpenAPI 生成前端类型，或检查已提交的生成结果是否一致。"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
SPEC = FRONTEND / "openapi.json"
OUTPUT = FRONTEND / "src" / "api" / "generated"


def export_spec() -> str:
    sys.path.insert(0, str(ROOT / "backend"))
    from app.main import app

    return json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def generate(spec: Path, output: Path) -> None:
    subprocess.run(
        [
            "pnpm",
            "exec",
            "openapi-ts",
            "--input",
            str(spec),
            "--output",
            str(output),
            "--plugins",
            "@hey-api/typescript",
            "--no-log-file",
            "--silent",
        ],
        cwd=FRONTEND,
        check=True,
    )


def read_tree(directory: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只检查，不写入")
    args = parser.parse_args()
    spec = export_spec()

    with tempfile.TemporaryDirectory() as tmp:
        tmp_spec = Path(tmp) / "openapi.json"
        tmp_output = Path(tmp) / "generated"
        tmp_spec.write_text(spec, encoding="utf-8")
        generate(tmp_spec, tmp_output)
        if args.check:
            same_spec = SPEC.exists() and SPEC.read_text(encoding="utf-8") == spec
            if not same_spec or read_tree(tmp_output) != read_tree(OUTPUT):
                raise SystemExit(
                    "接口类型与后端不一致，请运行 uv run python scripts/gen_api.py 重新生成。"
                )
            print("接口类型一致。")
            return
        SPEC.write_text(spec, encoding="utf-8")
        shutil.rmtree(OUTPUT, ignore_errors=True)
        shutil.copytree(tmp_output, OUTPUT)


if __name__ == "__main__":
    main()
