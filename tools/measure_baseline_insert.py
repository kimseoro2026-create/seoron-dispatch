"""기존 방식 끼워 넣기 전/후 비교 측정. 화면(배정·승인)과 같은 계산 경로: load_day(travel=None) + 설정 이동수단 비율, AI 8초."""
import functools, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
import planner.baseline as B
from planner.data import load_day, worker_transit_share, service_dates
from planner.optimize import optimize
from verifier import verify

dates = sys.argv[1:] or ["2026-12-02"]
if dates == ["all"]:
    dates = service_dates(ROOT / "data" / "processed")
orig_nearest = B.nearest
share = worker_transit_share()

def people(inst, asg):
    by = {r["request_id"]: r["beneficiary_id"] for r in inst["requests"]}
    return len({by[a["request_id"]] for a in asg})

rows = []
for d in dates:
    inst = load_day(ROOT / "data" / "processed", d, travel=None, transit_share=share).as_instance()
    out = {"date": d, "requests": len(inst["requests"]),
           "people_total": len({r["beneficiary_id"] for r in inst["requests"]})}
    for ins, tag in ((False, "old"), (True, "new")):
        for name, f in (("ro", B.request_order), ("nn", orig_nearest)):
            r = f(inst, insert=ins)
            assert verify(inst, r.assignments).ok, (d, name, tag)
            out[f"{name}_{tag}"] = people(inst, r.assignments); out[f"{name}_{tag}_n"] = len(r.assignments)
        B.nearest = functools.partial(orig_nearest, insert=ins)      # AI 첫 해(근거리)도 같은 방식
        r = optimize(inst, time_limit_sec=8)
        B.nearest = orig_nearest
        assert verify(inst, r.assignments).ok, (d, "ai", tag)
        out[f"ai_{tag}"] = people(inst, r.assignments); out[f"ai_{tag}_n"] = len(r.assignments)
    rows.append(out); print(json.dumps(out, ensure_ascii=False), flush=True)

if len(rows) > 1:
    import statistics as S
    keys = [k for k in rows[0] if k not in ("date",)]
    print("AVG", json.dumps({k: round(S.mean(r[k] for r in rows), 2) for k in keys}, ensure_ascii=False))
