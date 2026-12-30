"""防造假门禁：改动已有测试、门禁配置或 CI 时失败，等仓库所有者加标签放行。

只依赖标准库和 git，PR 内容只作为 git 对象读取。
这里只覆盖常见改动，仅作提醒，最终由作者把关。
"""

import argparse
import ast
import fnmatch
import json
import os
import subprocess
import sys
import tomllib

APPROVAL_LABEL = "gate-change-approved"
GUARD_PATH = "scripts/guard.py"

GATE_PATTERNS = (
    ".github/*",
    "scripts/check.py",
    "scripts/guard.py",
    "scripts/gen_api.py",
    "backend/migrations/env.py",
)
# 按文件名匹配任意目录，这些文件可能改变测试或检查行为。
GATE_FILENAMES = (
    ".pre-commit-config.yaml",
    "conftest.py",
    "pytest.ini",
    ".pytest.ini",
    "pytest.toml",
    ".pytest.toml",
    "tox.ini",
    "setup.cfg",
    "setup.py",
    "sitecustomize.py",
    "usercustomize.py",
    "ruff.toml",
    ".ruff.toml",
    "pyrightconfig.json",
    ".importlinter",
    "importlinter.*",
    "alembic.ini",
    "eslint.config.*",
    ".eslintrc*",
    ".eslintignore",
    "playwright*.config.*",
    "vite.config.*",
    "vitest.config.*",
    ".dependency-cruiser.*",
    "tsconfig*.json",
    ".npmrc",
    "pnpm-workspace.yaml",
)
TEST_PATTERNS = ("backend/tests/*.py", "frontend/e2e/*", "frontend/src/*.test.ts*")


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout


def matches(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)


def is_gate(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    nested_manifest = name in ("pyproject.toml", "package.json") and path not in (
        "pyproject.toml",
        "frontend/package.json",
    )
    return nested_manifest or matches(path, GATE_PATTERNS) or matches(name, GATE_FILENAMES)


def show(rev: str, path: str) -> str:
    return git("show", f"{rev}:{path}")


def pyproject_gates(source: str) -> dict[str, object]:
    tool = tomllib.loads(source).get("tool", {})
    return {key: tool.get(key) for key in ("pytest", "ruff", "pyright", "importlinter")}


def package_gates(source: str) -> dict[str, object]:
    data = json.loads(source)
    return {key: data.get(key) for key in ("scripts", "eslintConfig")}


def python_units(source: str) -> dict[str, str]:
    """把测试文件拆成可比较的单元：每个函数或方法一项，其余顶层语句一项。"""

    units: dict[str, str] = {}

    def visit(nodes: list[ast.stmt], prefix: str) -> None:
        # 每个作用域单独记录其余语句，新增的类不会影响已有作用域。
        rest: list[str] = []
        for node in nodes:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                units[prefix + node.name] = ast.dump(node)
            elif isinstance(node, ast.ClassDef):
                bases = ast.dump(ast.Tuple(elts=[*node.bases, *node.decorator_list]))
                units[prefix + node.name] = bases
                visit(node.body, f"{prefix}{node.name}.")
            elif isinstance(node, ast.Assign | ast.AnnAssign) and not prefix:
                target = node.targets[0] if isinstance(node, ast.Assign) else node.target
                units[f"={ast.dump(target)}"] = ast.dump(node)
            elif not isinstance(node, ast.Import | ast.ImportFrom):
                rest.append(ast.dump(node))
        units[f"{prefix}<body>"] = "\n".join(rest)

    visit(ast.parse(source).body, "")
    return units


def changed_python_tests(before: str, after: str) -> list[str]:
    try:
        old, new = python_units(before), python_units(after)
    except SyntaxError:
        return ["无法解析"]
    changed = [name for name, body in old.items() if new.get(name) != body]
    # 新增模块级 pytestmark 可能跳过整个文件。
    mark = "=" + ast.dump(ast.Name(id="pytestmark", ctx=ast.Store()))
    if mark in new and mark not in old:
        changed.append("pytestmark")
    return changed


def find_changes(base: str, head: str) -> list[str]:
    merge_base = git("merge-base", base, head).strip()
    base_files = set(git("ls-tree", "-r", "-z", "--name-only", merge_base).split("\0"))
    # 基线里还没有本门禁时，新增的门禁文件属于首次创建，不拦截。
    guard_exists = GUARD_PATH in base_files
    findings: list[str] = []

    fields = git("diff", "--no-renames", "-z", "--name-status", merge_base, head).split("\0")
    for status, path in zip(fields[0::2], fields[1::2], strict=False):
        if is_gate(path):
            if status != "A" or guard_exists:
                findings.append(f"门禁或 CI 配置变更（{status}）：{path}")
            continue
        if status == "A":
            continue
        if path in ("pyproject.toml", "frontend/package.json"):
            extract = pyproject_gates if path == "pyproject.toml" else package_gates
            if status == "D" or extract(show(merge_base, path)) != extract(show(head, path)):
                findings.append(f"门禁配置变更（{status}）：{path}")
            continue
        if not matches(path, TEST_PATTERNS):
            continue
        if status == "D":
            findings.append(f"删除已有测试文件：{path}")
        elif path.endswith(".py"):
            changed = changed_python_tests(show(merge_base, path), show(head, path))
            if changed:
                findings.append(f"改动已有测试：{path}（{'、'.join(changed)}）")
        else:
            deleted = git(
                "--literal-pathspecs", "diff", "--numstat", merge_base, head, "--", path
            ).split("\t")[1]
            if deleted != "0":
                findings.append(f"改动已有测试：{path}")
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--approved", action="store_true", help="仓库所有者已放行")
    args = parser.parse_args()

    findings = find_changes(args.base, args.head)
    if not findings:
        print("没有改动已有测试、门禁配置或 CI。")
        return 0

    lines = ["以下改动需要仓库所有者确认：", *(f"- {item}" for item in findings)]
    if args.approved:
        lines.append(f"已通过标签 {APPROVAL_LABEL} 放行。")
    else:
        lines.append(f"请仓库所有者核对后给 PR 加上标签 {APPROVAL_LABEL} 放行。")
        for item in findings:
            # 文件名来自 PR，转义后避免注入工作流命令。
            safe = item.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            print(f"::error title=需要作者确认::{safe}")
    report = "\n".join(lines)
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(report + "\n")
    return 0 if args.approved else 1


if __name__ == "__main__":
    sys.exit(main())

# 临时验证门禁
