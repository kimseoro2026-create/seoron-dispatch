"""API 접속 시험 도구(2026-12-04): 결과를 바르게 나누고, 실패를 정상으로 바꾸지 않고, 키를 출력하지 않는다."""
from f0.apiclient import ApiCallError, ApiNotConfigured
from tools import check_api_access as cka


def _err(kind, head=""):
    e = ApiCallError(kind, "실패")
    if head:
        e.body_head = head
    return e


def test_classify_firewall_auth_network_and_ok():
    assert cka.classify(None)[0] == "ok"
    fw = _err("invalid_response", "<html> The request / response that are contrary to the Web firewall security policies")
    assert cka.classify(fw)[0] == "firewall"
    assert cka.classify(_err("forbidden"))[0] == "auth"
    assert cka.classify(_err("network"))[0] == "network"
    assert cka.classify(_err("server"))[0] == "server"
    assert cka.classify(_err("provider_error"))[0] == "provider_error"
    assert cka.classify(ApiNotConfigured("키 없음"))[0] == "not_configured"


class _FakeClient:
    api_key = "SECRET-KEY-123"

    def __init__(self, fail=None):
        self.fail = fail or {}
        self.calls = []

    def fetch_body(self, api, **values):
        self.calls.append((api, values))
        if api in self.fail:
            raise self.fail[api]
        return "{}"


def test_main_reports_failure_exit_code_and_hides_key(monkeypatch, capsys, tmp_path):
    fake = _FakeClient({"transit": _err("invalid_response", "contrary to the Web firewall")})
    monkeypatch.setattr(cka, "make_client", lambda: fake)
    out = tmp_path / "r.json"
    code = cka.main(["--json", str(out)])
    text = capsys.readouterr().out
    assert code == 1                                            # 하나라도 실패면 1
    assert "정상 3 / 4" in text and "방화벽 차단" in text
    assert "SECRET-KEY-123" not in text and "SECRET-KEY-123" not in out.read_text(encoding="utf-8")
    assert [c[0] for c in fake.calls] == ["hospital_search", "population", "weather", "transit"]
    pop = dict(fake.calls)["population"]
    assert pop["admmCd"] == "4159700000" and pop["page"] == 1


def test_main_all_ok(monkeypatch, capsys):
    monkeypatch.setattr(cka, "make_client", lambda: _FakeClient())
    assert cka.main([]) == 0
    assert "모든 API가 이 서버에서 정상" in capsys.readouterr().out
