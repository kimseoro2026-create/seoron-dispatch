"""배포 서버가 예전 모듈을 붙잡는 문제(11/13) 방지: 바뀐 프로젝트 모듈만 다시 읽는지 확인."""
import os
import sys
import time

from app import _fresh


def test_reload_only_changed_project_module(tmp_path, monkeypatch):
    pkg = tmp_path / "fakepkg_fresh"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    mod_file = pkg / "data.py"
    mod_file.write_text("def load_day(a):\n    return 'old'\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(sys, _fresh._STATE_ATTR, {"baseline": time.time(), "loaded": {}}, raising=False)

    import fakepkg_fresh.data as m
    assert m.load_day(1) == "old"
    assert _fresh.reload_stale(tmp_path) == []           # 시작 뒤 바뀌지 않음 → 다시 읽지 않음

    mod_file.write_text("def load_day(a, extra_requests=None):\n    return 'new'\n", encoding="utf-8")
    future = time.time() + 5
    os.utime(mod_file, (future, future))
    sys.dont_write_bytecode = True
    try:
        assert _fresh.reload_stale(tmp_path) == ["fakepkg_fresh.data", "fakepkg_fresh"]   # 상위 패키지도
    finally:
        sys.dont_write_bytecode = False
    assert m.load_day(1, extra_requests=[]) == "new"     # 같은 모듈 객체가 새 코드를 쓴다
    assert _fresh.reload_stale(tmp_path) == []           # 또 바뀌기 전까지 다시 읽지 않음

    for k in [k for k in sys.modules if k.startswith("fakepkg_fresh")]:
        del sys.modules[k]


def test_parent_package_reexport_gets_new_class(tmp_path, monkeypatch):
    """store/__init__.py 처럼 하위 모듈의 클래스를 다시 내보내면, 하위 모듈만 바뀌어도 패키지 쪽 이름이 새것이어야 한다."""
    pkg = tmp_path / "fakestore_fresh"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("from fakestore_fresh.db import Store\n", encoding="utf-8")
    db = pkg / "db.py"
    db.write_text("class Store:\n    pass\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(sys, _fresh._STATE_ATTR, {"baseline": time.time(), "loaded": {}}, raising=False)
    import fakestore_fresh
    assert not hasattr(fakestore_fresh.Store, "places")
    db.write_text("class Store:\n    def places(self):\n        return []\n", encoding="utf-8")
    future = time.time() + 5
    os.utime(db, (future, future))
    sys.dont_write_bytecode = True
    try:
        _fresh.reload_stale(tmp_path)
    finally:
        sys.dont_write_bytecode = False
    assert fakestore_fresh.Store().places() == []
    for k in [k for k in sys.modules if k.startswith("fakestore_fresh")]:
        del sys.modules[k]


def test_importer_of_changed_module_gets_new_exception_class(tmp_path, monkeypatch):
    """12/02 배포: 'from pkg.client import CallError' 를 쓰는 모듈은 client 가 바뀌면 함께 다시 읽어야 except 가 잡는다."""
    pkg = tmp_path / "fakeapi_fresh"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    client = pkg / "client.py"
    client.write_text("class CallError(Exception):\n    pass\ndef call():\n    raise CallError('x')\n", encoding="utf-8")
    (pkg / "zuser.py").write_text(
        "from fakeapi_fresh.client import CallError, call\n"
        "def safe():\n    try:\n        call()\n    except CallError:\n        return 'caught'\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(sys, _fresh._STATE_ATTR, {"baseline": time.time(), "loaded": {}}, raising=False)
    import fakeapi_fresh.zuser as u
    assert u.safe() == "caught"
    client.write_text("class CallError(Exception):\n    pass\ndef call():\n    raise CallError('y')\n", encoding="utf-8")
    future = time.time() + 5
    os.utime(client, (future, future))
    sys.dont_write_bytecode = True
    try:
        order = _fresh.reload_stale(tmp_path)
    finally:
        sys.dont_write_bytecode = False
    assert order.index("fakeapi_fresh.client") < order.index("fakeapi_fresh.zuser")
    assert u.safe() == "caught"
    for k in [k for k in sys.modules if k.startswith("fakeapi_fresh")]:
        del sys.modules[k]
