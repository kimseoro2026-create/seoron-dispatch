"""인력 — 인력·근무 관리와 인력 한 명의 확정 일정(읽기 전용)을 한 메뉴로 묶는다."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app._combine import combined  # noqa: E402

combined("인력·근무", "수행 서비스·자격·근무·휴게를 관리하고, 인력 한 명의 확정된 하루 일정을 봅니다.",
         {"근무 관리": "workers.py", "한 사람 일정 보기": "worker_schedule.py"}, key="people_view")
