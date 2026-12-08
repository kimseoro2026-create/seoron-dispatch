"""배포 서버가 예전 코드를 붙잡고 있지 않도록, 바뀐 프로젝트 모듈을 다시 읽는다.

Streamlit Cloud 는 git push 뒤 화면 파일(app/*.py)은 다시 실행하지만, 이미 import 한
planner·intake 같은 모듈은 프로세스를 다시 켜기 전까지 예전 것을 쓴다.
그러면 새 화면이 옛 함수를 불러 '알 수 없는 인자' 오류가 난다(11/13 배포에서 실제로 발생).

판단 기준: 파일 수정 시각이 '프로세스 시작 시각' 또는 '마지막으로 다시 읽은 시각'보다 늦으면 다시 읽는다.
한 번 다시 읽은 파일은 또 바뀌기 전까지 다시 읽지 않는다.
"""
from __future__ import annotations

import importlib
import os
import sys
import time
import types
from pathlib import Path

_STATE_ATTR = "_seoron_fresh_state"   # sys 에 붙여 화면 재실행 사이에도 유지한다


def _process_start() -> float:
    """프로세스 시작 시각(리눅스). 알 수 없으면 지금 시각 — 그 뒤 바뀐 파일만 다시 읽는다."""
    try:
        return os.stat(f"/proc/{os.getpid()}").st_ctime
    except OSError:
        return time.time()


def _state() -> dict:
    st = getattr(sys, _STATE_ATTR, None)
    if st is None:
        st = {"baseline": _process_start(), "loaded": {}}
        setattr(sys, _STATE_ATTR, st)
    return st


def project_modules(root: Path) -> list[str]:
    """root 아래 파일에서 온 모듈 이름(가상환경·화면 파일 제외), 이름순."""
    root = root.resolve()
    out = []
    for name, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", None)
        # 화면 파일(app/*.py)은 Streamlit 이 다시 실행하므로 뺀다. 다만 화면이 같이 쓰는 도움 모듈(app._names 등)은
        # 다시 실행되지 않아 예전 것이 남으므로 넣는다(2026-12-07 로컬에서 실제로 발생). 이 파일 자신은 뺀다.
        if not f or name == "__main__" or name == "app" or name == "app._fresh" \
                or (name.startswith("app.") and not name.startswith("app._")):
            continue
        try:
            p = Path(f).resolve()
        except OSError:
            continue
        if root not in p.parents:
            continue
        rel = p.relative_to(root).parts
        if rel and rel[0] in {".venv", "venv", "site-packages"}:
            continue
        out.append(name)
    return sorted(out)


def _deps(name: str, names: set[str]) -> set[str]:
    """name 모듈이 쓰는 프로젝트 모듈: 전역 이름이 그 모듈이거나, 그 모듈에서 가져온 함수·클래스인 것."""
    mod = sys.modules.get(name)
    out = set()
    for v in list(vars(mod).values()) if mod else []:
        n = v.__name__ if isinstance(v, types.ModuleType) else getattr(v, "__module__", None)
        if isinstance(n, str) and n in names and n != name:
            out.add(n)
    return out


def reload_stale(root: Path) -> list[str]:
    """바뀐 프로젝트 모듈과, 그 모듈에서 이름을 가져다 쓰는 모듈을 의존 순서대로 다시 읽는다.

    바뀐 모듈만 다시 읽으면 'from f0.apiclient import ApiCallError' 처럼 이름을 가져간 모듈이 옛 클래스를 들고 있어
    except 가 새 예외를 못 잡거나(12/02 배포), 패키지가 옛 Store 를 내보낸다. 그래서 쓰는 쪽까지 함께,
    쓰이는 모듈 먼저 다시 읽는다. 반환: 다시 읽은 모듈 이름(읽은 순서).
    """
    state = _state()
    names = project_modules(root)
    changed = {}
    for name in names:
        mod = sys.modules.get(name)
        try:
            mtime = Path(mod.__file__).stat().st_mtime
        except (OSError, AttributeError, TypeError):
            continue
        if mtime > state["loaded"].get(name, state["baseline"]):
            changed[name] = mtime
    if not changed:
        return []
    name_set = set(names)
    deps = {n: _deps(n, name_set) for n in names}
    todo = set(changed)
    grew = True
    while grew:                                   # 바뀐 모듈을 (직간접으로) 쓰는 모듈까지
        add = {n for n in names if n not in todo and deps[n] & todo}
        grew = bool(add)
        todo |= add
    order, done = [], set()

    def visit(n: str, path: set[str]) -> None:   # 쓰이는 모듈 먼저(순환은 이름순으로 끊음)
        if n in done or n in path:
            return
        path.add(n)
        for d in sorted(deps[n] & todo):
            visit(d, path)
        path.discard(n)
        done.add(n)
        order.append(n)

    for n in sorted(todo):
        visit(n, set())
    reloaded = []
    for name in order:
        mod = sys.modules.get(name)
        if mod is None:
            continue
        try:
            importlib.reload(mod)
        except Exception:   # 다시 읽기 실패는 화면을 막지 않는다(예전 모듈 그대로 사용)
            continue
        if name in changed:
            state["loaded"][name] = changed[name]
        reloaded.append(name)
    return reloaded
