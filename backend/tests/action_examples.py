"""读取行动闭环规格的手算例子。"""

from pathlib import Path
from typing import Any

import pytest
import yaml

EXAMPLES: dict[str, list[dict[str, Any]]] = yaml.safe_load(
    (Path(__file__).parent / "fixtures" / "action_examples.yaml").read_text("utf-8")
)


def cases(name: str) -> Any:
    return pytest.mark.parametrize("case", EXAMPLES[name], ids=lambda c: c["id"])
