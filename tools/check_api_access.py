"""이 컴퓨터(서버)에서 플랫폼 API를 부를 수 있는지 시험한다(2026-12-04).

배포 서버(Streamlit Cloud, 해외)는 플랫폼 웹 방화벽에 막혔다(2026-12-02). 국내 클라우드(네이버 클라우드 등)로
옮기기 전에, 그 서버에서 이 스크립트를 한 번 돌려 API별로 '정상 / 방화벽 차단 / 키 문제 / 연결 실패'를 확인한다.

- 각 API를 한 번씩만 부른다(다시 시도하지 않음). 호출량은 병원 30건·인구 1쪽·예보 1쪽·길찾기 1건이다.
- 키 값은 화면에 쓰지 않는다. 응답 앞부분을 보여줄 때도 키는 *** 로 가린다.
- 실패를 성공으로 바꾸지 않는다. 하나라도 정상이 아니면 끝 코드 1.

실행:
  python -m tools.check_api_access              # .env 의 KOREACONNECT_API_USER_KEY_ID 사용
  python -m tools.check_api_access --show-ip    # 이 서버의 공인 IP 도 보여준다(api.ipify.org 에 한 번 물어봄)
  python -m tools.check_api_access --json out.json   # 결과를 파일로도 남긴다(키 없음)
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

KST = dt.timezone(dt.timedelta(hours=9))
FIREWALL_MARKS = ("web firewall", "contrary to the web firewall")
APIS = [("hospital_search", "심평원 병원기본목록"), ("population", "행안부 행정동별 인구"),
        ("weather", "기상청 단기예보"), ("transit", "ODsay 대중교통 길찾기")]

# 결과 분류 → 화면 문구
VERDICT_KO = {
    "ok": "정상",
    "firewall": "방화벽 차단(이 서버의 IP를 막음)",
    "auth": "키 문제(키·사용 승인 범위 확인)",
    "provider_error": "공급자 오류 코드(요청값·승인 범위 확인)",
    "network": "연결 실패(서버의 바깥 연결·DNS 확인)",
    "timeout": "시간 초과",
    "server": "공급자 서버 오류(HTTP 5xx, 잠시 뒤 다시 시험)",
    "not_configured": "설정 없음(.env 키 또는 apis.yaml 주소)",
    "other": "그 밖의 오류",
}


def _values(api: str, region: dict, now: dt.datetime) -> dict:
    c = region["center"]
    if api == "hospital_search":
        return {"name": "병원"}
    if api == "population":
        p = region["population"]
        return {"admmCd": str(p["admm_cd"]), "ym": str(p["stats_ym"]), "lv": str(p["lv"]), "page": 1}
    if api == "weather":
        from adapters.weather import latest_base, latlon_to_grid
        nx, ny = latlon_to_grid(c["lat"], c["lon"])
        base_date, base_time = latest_base(now)
        return {"base_date": base_date, "base_time": base_time, "nx": nx, "ny": ny, "page": 1}
    if api == "transit":                         # 권역 중심에서 북동쪽 약 2km
        return {"sx": c["lon"], "sy": c["lat"], "ex": c["lon"] + 0.015, "ey": c["lat"] + 0.012}
    raise KeyError(api)


def classify(exc: BaseException | None) -> tuple[str, str]:
    """호출 결과 → (분류, 짧은 설명). 설명에 키는 들어가지 않는다(ApiCallError 가 이미 가림)."""
    from f0.apiclient import ApiCallError, ApiNotConfigured
    if exc is None:
        return "ok", ""
    if isinstance(exc, ApiNotConfigured):
        return "not_configured", str(exc)
    if isinstance(exc, ApiCallError):
        head = getattr(exc, "body_head", "") or ""
        if any(m in head.lower() for m in FIREWALL_MARKS):
            return "firewall", f"응답 앞부분: {head[:160]}"
        detail = str(exc) + (f" / 응답 앞부분: {head[:160]}" if head else "")
        if exc.kind in ("auth", "forbidden"):
            return "auth", detail
        if exc.kind in ("provider_error", "network", "timeout", "server"):
            return exc.kind, detail
        return "other", detail
    return "other", f"{type(exc).__name__}"


def check(client, api: str, region: dict, now: dt.datetime) -> dict:
    t0 = time.perf_counter()
    exc: BaseException | None = None
    try:
        client.fetch_body(api, **_values(api, region, now))
    except Exception as e:                       # 분류해서 보여준다(숨기지 않음)
        exc = e
    verdict, detail = classify(exc)
    return {"api": api, "verdict": verdict, "detail": detail, "seconds": round(time.perf_counter() - t0, 2)}


def public_ip() -> str:
    import requests
    try:
        return requests.get("https://api.ipify.org", timeout=10).text.strip()
    except Exception as e:
        return f"확인 실패({type(e).__name__})"


def make_client():
    """다시 시도 없이 짧게 기다리는 플랫폼 클라이언트(시험용)."""
    from f0.apiclient import PlatformClient, load_api_config
    cfg = copy.deepcopy(load_api_config())
    for api, _ in APIS:
        cfg[api]["retries"] = 0
        cfg[api]["timeout_sec"] = 20
        if "numOfRows" in (cfg[api].get("params") or {}) and api == "weather":
            cfg[api]["params"]["numOfRows"] = 50   # 접속 확인에는 50행이면 충분
    return PlatformClient(config=cfg)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="플랫폼 API 접속 시험(키 값은 출력하지 않음)")
    ap.add_argument("--show-ip", action="store_true", help="이 서버의 공인 IP 표시(api.ipify.org 에 한 번 요청)")
    ap.add_argument("--json", help="결과를 JSON 파일로도 저장")
    args = ap.parse_args(argv)

    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    region = yaml.safe_load((ROOT / "config" / "region.yaml").read_text(encoding="utf-8"))["region"]
    now = dt.datetime.now(KST)
    client = make_client()

    print(f"플랫폼 API 접속 시험 — {now:%Y-%m-%d %H:%M} (한국 시각)")
    ip = public_ip() if args.show_ip else None
    if ip:
        print(f"이 서버의 공인 IP: {ip}")
    print(f"인증키: {'있음' if client.api_key else '없음'} (값은 표시하지 않습니다)\n")

    results = []
    for api, label in APIS:
        r = check(client, api, region, now) | {"label": label}
        results.append(r)
        mark = "O" if r["verdict"] == "ok" else "X"
        print(f"[{mark}] {label:<18} {VERDICT_KO[r['verdict']]}  ({r['seconds']}초)")
        if r["detail"]:
            print(f"      {r['detail']}")

    n_ok = sum(r["verdict"] == "ok" for r in results)
    print(f"\n정상 {n_ok} / {len(results)}")
    if any(r["verdict"] == "firewall" for r in results):
        print("→ 방화벽 차단이 있습니다. 이 서버에서는 해당 API를 쓸 수 없습니다. 운영처에 허용 IP 등록이 필요한지 문의해 주세요.")
    elif n_ok == len(results):
        print("→ 모든 API가 이 서버에서 정상입니다.")
    if args.json:
        Path(args.json).write_text(json.dumps({"checked_at": now.isoformat(timespec="seconds"), "public_ip": ip,
                                               "results": results}, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
        print(f"결과 저장: {args.json}")
    return 0 if n_ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
