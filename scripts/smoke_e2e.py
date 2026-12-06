"""上线自检的零配置入口（B-85）。

    python scripts/smoke_e2e.py                          # 自己起临时服务，验证链路没坏
    python scripts/smoke_e2e.py --base-url http://<host>:<port> --admin-token <口令>
                                                         # 对着真实服务自检（上线前跑这一次）

零配置入口，跟 `scripts/host.py` / `scripts/lab.py` 一样替你挂好 `src/`；
实现与判据在 `src/arena/smoke.py`。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena.smoke import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
