"""요청 접수 — 요청 카드 검토(상담 메모 → 카드)와 자료 불러오기(CSV)를 한 메뉴로 묶는다."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app._combine import combined  # noqa: E402

combined("요청 접수", "상담 메모나 CSV로 들어온 요청을 정리하고, 담당자가 '확인 완료'하면 그날 배정 계산에 들어갑니다.",
         {"상담 메모 → 요청 카드": "request_cards.py", "CSV 자료 불러오기": "import_data.py"}, key="intake_view")
