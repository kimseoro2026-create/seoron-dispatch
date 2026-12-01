"""요청 접수 '병원 찾기'용 넓은 병원 목록을 미리 받는다(국내에서 실행).

배포 서버(Streamlit Cloud, 해외)에서는 플랫폼 웹 방화벽이 실시간 병원 검색을 막는다(2026-12-02 확인).
그래서 권역 중심 반경(region.yaml hospital_wide_radius_m) 안의 병원기본목록을 받아 두고 화면에서 찾는다.
- 배정 실험용 hospitals.csv(권역 486곳)는 바꾸지 않는다.
- 모든 종별을 남기고, 좌표 없는 병원은 뺀다. 받은 날·반경·건수를 hospitals_wide.json 에 적는다.

실행: python -m tools.fetch_hospitals_wide
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "processed" / "hospitals_wide.csv"
META = ROOT / "data" / "processed" / "hospitals_wide.json"
COLUMNS = ["hospital_id", "name", "class_name", "address", "lat", "lon"]


def main() -> int:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    from f0.apiclient import PlatformClient
    region = yaml.safe_load((ROOT / "config" / "region.yaml").read_text(encoding="utf-8"))["region"]
    c, radius = region["center"], int(region["hospital_wide_radius_m"])
    client = PlatformClient()
    rows = client.call_all_pages("hospitals", lat=c["lat"], lon=c["lon"], radius=radius)
    fm = client.config["hospitals"]["field_map"]
    df = pd.DataFrame([{std: r.get(src) for std, src in fm.items()} for r in rows])
    n_raw = len(df)
    df["lat"] = pd.to_numeric(df["lat"], errors="coerce")
    df["lon"] = pd.to_numeric(df["lon"], errors="coerce")
    df = df.dropna(subset=["lat", "lon", "hospital_id"])
    df = df[COLUMNS].drop_duplicates("hospital_id").sort_values(["name", "address"]).reset_index(drop=True)
    df.to_csv(OUT, index=False, encoding="utf-8-sig")
    META.write_text(json.dumps({
        "source": "심평원 병원기본목록 API(공공데이터, 디지털융합플랫폼)",
        "fetched_at": dt.datetime.now().strftime("%Y-%m-%d"),
        "center": c, "radius_m": radius, "received": n_raw, "saved": len(df),
        "dropped_no_coords_or_duplicate": n_raw - len(df),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"저장: {OUT.name} {len(df)}곳 (받은 {n_raw}곳)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
