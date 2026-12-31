"""后端启动发布前回归的入口。产品代码不直接引用评测模块。"""

import sys
from pathlib import Path

from evals.gate import main

if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
