"""测试导入仓库根目录下 simulator 包的入口。"""

import importlib
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def load_module(name: str) -> Any:
    if str(ROOT) not in sys.path:
        sys.path.append(str(ROOT))
    return importlib.import_module(f"simulator.{name}")


gen = load_module("generate")
loader = load_module("load")


def records(data: Any, table: str) -> list[dict[str, Any]]:
    return [dict(zip(gen.COLUMNS[table], row, strict=True)) for row in data.tables[table]]
