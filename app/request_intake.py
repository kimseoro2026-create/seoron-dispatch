"""요청 접수 — 요청 카드 검토(상담 메모 → 카드)와 자료 불러오기(CSV)를 한 메뉴로 묶는다."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app._combine import combined  # noqa: E402

combined("요청 접수", "전화로 받은 요청은 '새 요청 넣기' 양식에 바로 채웁니다. 메모나 CSV로 받은 요청도 여기서 넣습니다. "
         "담당자가 확인한 요청만 그날 배정 계산에 들어갑니다.",
         {"새 요청 넣기": "request_form.py", "상담 메모 붙여넣기": "request_cards.py", "CSV 자료 불러오기": "import_data.py"},
         key="intake_view")
