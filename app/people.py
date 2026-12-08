"""인력 — 인력·근무 화면 하나. 한 사람의 확정 일정은 인력 카드의 '일정' 탭에서 본다(2026-12-07 개편).

예전 '한 사람 일정 보기'(worker_schedule.py)는 파일만 남겨 둔다(테스트·현장 화면용).
"""
from __future__ import annotations

import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

runpy.run_path(str(Path(__file__).resolve().parent / "workers.py"), run_name="__main__")
