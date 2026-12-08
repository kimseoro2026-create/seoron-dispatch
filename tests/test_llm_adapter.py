"""LLM 어댑터 테스트 — 실제 호출 없이 requests.post 를 가짜로 바꿔 검사한다."""
import json

import pytest
import requests

from adapters import llm

KEY = "sk-test-SECRET-VALUE"


class FakeResp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.ok = 200 <= status < 300

    def json(self):
        return self._body


def ok_body(text="{}"):
    return {"model": "m1", "content": [{"type": "text", "text": text}],
            "usage": {"input_tokens": 10, "output_tokens": 5}}


@pytest.fixture
def cfg():
    return llm.LLMConfig(base_url="https://gw.example", api_key=KEY, model="m1", max_retries=2)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)


def test_success_writes_cache_and_log_without_secret(monkeypatch, tmp_path, cfg):
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append((url, headers, json))
        return FakeResp(200, ok_body('{"a": 1}'))

    monkeypatch.setattr(requests, "post", fake_post)
    log = tmp_path / "log.jsonl"
    r = llm.complete("sys", "원문 텍스트", prompt_version="v1", config=cfg,
                     cache_dir=tmp_path / "c", log_path=log)
    assert r.text == '{"a": 1}' and r.source == "live"
    url, headers, body = calls[0]
    assert url == "https://gw.example/v1/messages"
    assert headers["Authorization"] == f"Bearer {KEY}"
    assert body["model"] == "m1" and body["system"] == "sys"

    log_text = log.read_text(encoding="utf-8")
    cache_text = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "c").iterdir())
    for t in (log_text, cache_text):
        assert KEY not in t
        assert "원문 텍스트" not in t  # 원문은 해시로만 남긴다
    assert json.loads(log_text)["input_hash"] == llm.sha256("원문 텍스트")


def test_cache_hit_skips_call(monkeypatch, tmp_path, cfg):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(200, ok_body("X")))
    llm.complete("s", "u", prompt_version="v1", config=cfg, cache_dir=tmp_path, log_path=None)

    def boom(*a, **k):
        raise AssertionError("호출하면 안 됨")

    monkeypatch.setattr(requests, "post", boom)
    r = llm.complete("s", "u", prompt_version="v1", config=cfg, cache_dir=tmp_path, log_path=None)
    assert r.source == "cache" and r.text == "X"


def test_cache_usable_without_key(monkeypatch, tmp_path, cfg):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(200, ok_body("X")))
    llm.complete("s", "u", prompt_version="v1", config=cfg, cache_dir=tmp_path, log_path=None)
    monkeypatch.setattr(llm, "load_config", lambda *a, **k: None)
    r = llm.complete("s", "u", prompt_version="v1", model="m1", cache_dir=tmp_path, log_path=None)
    assert r.source == "cache"


def test_prompt_version_changes_cache_key(cfg):
    assert llm.cache_key("m", "v1", "s", "u") != llm.cache_key("m", "v2", "s", "u")
    assert llm.cache_key("m", "v1", "s", "u") != llm.cache_key("m2", "v1", "s", "u")


def test_retry_then_success(monkeypatch, tmp_path, cfg):
    seq = [FakeResp(503, {}), FakeResp(429, {}), FakeResp(200, ok_body("ok"))]
    monkeypatch.setattr(requests, "post", lambda *a, **k: seq.pop(0))
    r = llm.complete("s", "u", prompt_version="v1", config=cfg, cache_dir=tmp_path, log_path=None)
    assert r.text == "ok"


def test_retry_exhausted_raises(monkeypatch, tmp_path, cfg):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(503, {}))
    with pytest.raises(llm.LLMError, match="503"):
        llm.complete("s", "u", prompt_version="v1", config=cfg, cache_dir=tmp_path, log_path=None)
    assert not any(tmp_path.iterdir())  # 실패는 저장하지 않는다


def test_auth_error_message_has_no_secret(monkeypatch, tmp_path, cfg):
    body = {"error": {"type": "authentication_error", "message": f"bad key {KEY} for 원문"}}
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(401, body))
    with pytest.raises(llm.LLMError) as e:
        llm.complete("s", "u", prompt_version="v1", config=cfg, cache_dir=tmp_path, log_path=None)
    assert KEY not in str(e.value) and "원문" not in str(e.value)
    assert "401" in str(e.value)


def test_empty_response_is_error(monkeypatch, tmp_path, cfg):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(200, ok_body("  ")))
    with pytest.raises(llm.LLMError):
        llm.complete("s", "u", prompt_version="v1", config=cfg, cache_dir=tmp_path, log_path=None)


def test_no_config_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "load_config", lambda *a, **k: None)
    with pytest.raises(llm.LLMError, match="설정 없음"):
        llm.complete("s", "u", prompt_version="v1", cache_dir=tmp_path, log_path=None)


def test_config_repr_hides_key(cfg):
    assert KEY not in repr(cfg)


# ── 2026-12-08: 기본 모델이 늦으면 예비 모델에도 보내고 먼저 온 답을 쓴다 ──────────────
# 게이트웨이에서 같은 순간에도 모델마다 5초·60초 넘게 차이가 나 상담 메모 정리가 1분 넘게 걸렸다.
import threading
import time as _time


def _hedge_cfg(**kw):
    base = dict(base_url="https://gw.example", api_key=KEY, model="m1", max_retries=1,
                fallback_models=("m2",), hedge_after_s=0.05)
    base.update(kw)
    return llm.LLMConfig(**base)


def _model_body(model, text="ok"):
    b = ok_body(text)
    b["model"] = model
    return b


def test_slow_primary_uses_fallback_answer(monkeypatch, tmp_path):
    release = threading.Event()
    called = []

    def fake_post(url, headers, json, timeout):
        called.append(json["model"])
        if json["model"] == "m1":
            release.wait(2)                       # 기본 모델은 늦게 답한다
        return FakeResp(200, _model_body(json["model"], f"from {json['model']}"))

    monkeypatch.setattr(requests, "post", fake_post)
    log = tmp_path / "log.jsonl"
    t0 = _time.time()
    r = llm.complete("s", "u", prompt_version="v1", config=_hedge_cfg(), cache_dir=tmp_path / "c", log_path=log)
    release.set()
    assert _time.time() - t0 < 1.5
    assert r.text == "from m2" and r.model == "m2" and r.source == "live"   # 실제로 답한 모델을 밝힌다
    assert called[:2] == ["m1", "m2"]
    entry = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert entry["model"] == "m2" and entry["requested_model"] == "m1" and entry["error"] is None
    # 같은 메모를 다시 넣으면 저장 결과를 쓰고, 저장 결과에도 답한 모델이 남는다
    r2 = llm.complete("s", "u", prompt_version="v1", config=_hedge_cfg(), cache_dir=tmp_path / "c", log_path=None)
    assert r2.source == "cache" and r2.model == "m2"


def test_fast_primary_does_not_call_fallback(monkeypatch, tmp_path):
    called = []

    def fake_post(url, headers, json, timeout):
        called.append(json["model"])
        return FakeResp(200, _model_body(json["model"]))

    monkeypatch.setattr(requests, "post", fake_post)
    r = llm.complete("s", "u", prompt_version="v1", config=_hedge_cfg(hedge_after_s=1.0),
                     cache_dir=tmp_path, log_path=None)
    assert r.model == "m1" and called == ["m1"]


def test_primary_error_goes_to_fallback_at_once(monkeypatch, tmp_path):
    def fake_post(url, headers, json, timeout):
        if json["model"] == "m1":
            return FakeResp(529, {})
        return FakeResp(200, _model_body("m2"))

    monkeypatch.setattr(requests, "post", fake_post)
    r = llm.complete("s", "u", prompt_version="v1", config=_hedge_cfg(hedge_after_s=5.0),
                     cache_dir=tmp_path, log_path=None)
    assert r.model == "m2"


def test_all_models_fail_raises_and_saves_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(503, {}))
    with pytest.raises(llm.LLMError, match="503"):
        llm.complete("s", "u", prompt_version="v1", config=_hedge_cfg(), cache_dir=tmp_path, log_path=None)
    assert not any(tmp_path.iterdir())


def test_fallback_models_read_from_env(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://gw.example")
    monkeypatch.setenv("LLM_API_KEY", KEY)
    monkeypatch.setenv("LLM_MODEL", "m1")
    monkeypatch.setenv("LLM_FALLBACK_MODELS", " m2, m1 ,m3 ")
    c = llm.load_config(None)
    assert c.fallback_models == ("m2", "m3")      # 기본 모델과 같은 이름·빈칸은 뺀다
    monkeypatch.delenv("LLM_FALLBACK_MODELS")
    assert llm.load_config(None).fallback_models == ()


def test_fallback_off_uses_only_primary(monkeypatch, tmp_path):
    called = []

    def fake_post(url, headers, json, timeout):
        called.append(json["model"])
        return FakeResp(503, {})

    monkeypatch.setattr(requests, "post", fake_post)
    with pytest.raises(llm.LLMError):
        llm.complete("s", "u", prompt_version="v1", config=_hedge_cfg(), cache_dir=tmp_path, log_path=None,
                     fallback=False)
    assert set(called) == {"m1"}                   # 정확도 평가는 한 모델만 잰다
