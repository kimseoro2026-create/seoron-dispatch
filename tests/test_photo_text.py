"""사진 글자 읽기: AI 먼저, 안 되면 Tesseract, 둘 다 없으면 '연결 안 됨'(실제 호출 없이 가짜로 검사)."""
import io

import pytest
import requests

from adapters import llm
from app import _photo_text as pt


class FakeResp:
    def __init__(self, status, body):
        self.status_code, self._body, self.ok = status, body, 200 <= status < 300

    def json(self):
        return self._body


def _png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 20), "white").save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def cfg(monkeypatch, tmp_path):
    c = llm.LLMConfig(base_url="https://gw.example", api_key="sk-SECRET", model="m1", max_retries=0)
    monkeypatch.setattr(llm, "load_config", lambda *a, **k: c)
    monkeypatch.setattr(pt, "ROOT", tmp_path)          # 저장·기록을 임시 폴더로
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    return c


def test_ai_reads_photo_and_sends_image_block(cfg, monkeypatch):
    sent = {}

    def fake_post(url, headers, json, timeout):
        sent.update(json)
        return FakeResp(200, {"model": "m1", "content": [{"type": "text", "text": "김순자 어르신\n12/9 병원 "}]})
    monkeypatch.setattr(requests, "post", fake_post)
    text, why = pt.read_photo_text(_png())
    assert (text, why) == ("김순자 어르신\n12/9 병원", "")
    content = sent["messages"][0]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["media_type"] == "image/png"
    assert content[-1]["type"] == "text"


def test_same_photo_uses_saved_result(cfg, monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(200, {"content": [{"type": "text", "text": "가"}]}))
    pt.read_photo_text(_png())
    monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("다시 부르면 안 됨"))
    assert pt.read_photo_text(_png()) == ("가", "")


def test_ai_says_no_text(cfg, monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(200, {"content": [{"type": "text", "text": "글자 없음"}]}))
    assert pt.read_photo_text(_png()) == (None, pt.NO_TEXT)


def test_ai_failure_is_not_hidden(cfg, monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(401, {"error": {"type": "authentication_error"}}))
    monkeypatch.setattr(pt, "_read_tesseract", lambda d: (None, pt.NOT_CONNECTED))
    text, why = pt.read_photo_text(_png())
    assert text is None and "AI가 사진을 읽지 못함" in why and "401" in why and "SECRET" not in why


def test_ai_failure_falls_back_to_tesseract(cfg, monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(400, {}))
    monkeypatch.setattr(pt, "_read_tesseract", lambda d: ("테서랙트 글", ""))
    assert pt.read_photo_text(_png()) == ("테서랙트 글", "")


def test_no_key_uses_tesseract_path(monkeypatch):
    monkeypatch.setattr(llm, "load_config", lambda *a, **k: None)
    monkeypatch.setattr(pt, "_read_tesseract", lambda d: (None, pt.NOT_CONNECTED))
    assert pt.read_photo_text(_png()) == (None, pt.NOT_CONNECTED)


def test_unknown_image_format_is_error(cfg, monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("보내면 안 됨"))
    monkeypatch.setattr(pt, "_read_tesseract", lambda d: (None, pt.NOT_CONNECTED))
    text, why = pt.read_photo_text(b"not an image at all")
    assert text is None and "지원하지 않는 사진 형식" in why
