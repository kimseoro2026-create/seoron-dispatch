"""오늘의 현황(status_board) 화면 테스트 공용 도구(2026-12-09)."""
import re


def status_counts(at) -> dict[str, int]:
    """진행 막대 아래 범례에서 상태별 건수. 0건인 상태는 범례에 없다."""
    for m in at.markdown:
        if "class='so-prog'" in m.value:
            lg = m.value.split("class='lg'>", 1)[1]
            return {k.strip(): int(v) for k, v in re.findall(r"</i>([^<]+?) (\d+)</span>", lg)}
    raise AssertionError("진행 막대가 없음")
