"""병원 이름으로 심평원 병원기본목록 API 를 찾는다(요청 접수 화면의 '병원 찾기').

- 요청변수·응답 항목은 config/apis.yaml(hospital_search·hospitals.field_map)에서 읽는다(플랫폼 화면에서 확인한 값).
- 실패는 실패로 돌려준다. 빈 결과로 바꾸지 않는다(오류 종류와 쉬운 설명).
- 좌표가 없는 병원은 후보에서 뺀다(이동시간을 계산할 수 없으므로).
- 인증키는 환경변수에서만 읽고, 오류 문구에 키를 넣지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from f0.apiclient import ApiCallError, ApiNotConfigured, PlatformClient, load_api_config


@dataclass
class SearchResult:
    ok: bool
    hospitals: list[dict] = field(default_factory=list)
    total: int | None = None
    error: str | None = None        # 쉬운 말 설명(키·원문 없음)


def search_hospitals(name: str, client: PlatformClient | None = None) -> SearchResult:
    name = (name or "").strip()
    if len(name) < 2:
        return SearchResult(ok=False, error="병원 이름을 두 글자 이상 적어 주세요.")
    if client is None:
        # 로컬은 .env, 배포(Streamlit Cloud)는 Secrets 최상위 값이 환경변수로 들어온다. 이미 있는 값은 덮지 않는다.
        import dotenv
        dotenv.load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    try:
        cfg = load_api_config()
        fm = cfg["hospitals"]["field_map"]
        client = client or PlatformClient(config=cfg)
        items, total = client.call("hospital_search", name=name)
    except ApiNotConfigured:
        return SearchResult(ok=False, error="병원 검색 API 인증키가 설정되지 않아 찾을 수 없습니다.")
    except ApiCallError as e:
        msg = {"timeout": "병원 검색 API가 제때 응답하지 않았습니다.",
               "rate_limited": "병원 검색 API 호출이 너무 잦습니다. 잠시 뒤 다시 찾아 주세요.",
               "auth": "병원 검색 API 인증에 실패했습니다.", "forbidden": "병원 검색 API 사용 권한이 없습니다."}
        return SearchResult(ok=False, error=msg.get(e.kind, f"병원 검색 API 호출에 실패했습니다({e.kind})."))
    out = []
    for it in items:
        try:
            lat, lon = float(it.get(fm["lat"])), float(it.get(fm["lon"]))
        except (TypeError, ValueError):
            continue
        hid = str(it.get(fm["hospital_id"]) or "").strip()
        if not hid:
            continue
        out.append({"hospital_id": hid, "name": str(it.get(fm["name"]) or "").strip(),
                    "class_name": str(it.get(fm["class_name"]) or "").strip(),
                    "address": str(it.get(fm["address"]) or "").strip(), "lat": lat, "lon": lon})
    return SearchResult(ok=True, hospitals=out, total=total)
