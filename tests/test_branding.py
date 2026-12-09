"""탭 아이콘·링크 미리보기 파일이 제자리에 있고, 미리보기 페이지에 필요한 og 값이 다 있는지."""
from __future__ import annotations

import re
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


def test_icon_files():
    assert Image.open(ROOT / "app" / "assets" / "favicon.png").size == (64, 64)
    assert Image.open(WEB / "apple-touch-icon.png").size == (180, 180)
    assert Image.open(WEB / "icon-512.png").size == (512, 512)
    assert (WEB / "favicon.ico").stat().st_size > 0
    for name in ("apply", "main"):
        assert Image.open(WEB / "og" / f"{name}.png").size == (1200, 630)


def test_og_pages():
    want = {"apply": ("돌봄인력 지원서 · 서로ON", "/apply"), "main": ("서로ON 돌봄배정", "/")}
    for name, (title, path) in want.items():
        text = (WEB / "og" / f"{name}.html").read_text(encoding="utf-8")
        og = dict(re.findall(r'<meta property="(og:[a-z:_]+)" content="([^"]*)"', text))
        assert og["og:title"] == title
        assert og["og:url"] == f"__SITE__{path}"
        assert og["og:image"] == f"__SITE__/og/{name}.png"
        assert og["og:description"] and og["og:site_name"] == "서로ON"


def test_robots_blocks_search_but_allows_preview():
    text = (WEB / "robots.txt").read_text(encoding="utf-8")
    assert "User-agent: kakaotalk-scrap" in text and "Disallow: /" in text


def test_pages_use_logo_icon():
    for f in ("main.py", "apply.py"):
        assert "favicon.png" in (ROOT / "app" / f).read_text(encoding="utf-8")
