"""Aquecimento do release na partida (warmup.py): um processo de cada vez, sem travar a API."""

from __future__ import annotations

import itertools
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from odb_api.app import create_app
from odb_api.config import ApiSettings
from odb_api.deps import ApiDeps
from odb_api.warmup import exclusive, warm


@dataclass
class _Ctx:
    release_id: str = "r1"


class _Resolver:
    def current(self) -> _Ctx:
        return _Ctx()


@dataclass
class _Kpis:
    delay_s: float = 0.0
    fail: bool = False
    calls: list[str] = field(default_factory=list)
    spans: list[tuple[float, float]] = field(default_factory=list)

    def serialized_index(self, ctx: Any) -> bytes:
        start = time.perf_counter()
        if self.fail:
            raise RuntimeError("release ilegível")
        time.sleep(self.delay_s)
        self.calls.append(ctx.release_id)
        self.spans.append((start, time.perf_counter()))
        return b"{}"


@dataclass
class _Deps:
    kpis: _Kpis
    resolver: _Resolver = field(default_factory=_Resolver)


def test_warm_builds_active_release(tmp_path: Path) -> None:
    deps = _Deps(_Kpis())
    assert warm(deps, tmp_path / "w.lock") is True  # type: ignore[arg-type]
    assert deps.kpis.calls == ["r1"]


def test_warm_failure_does_not_raise(tmp_path: Path) -> None:
    # A API sobe mesmo assim; o release é montado no primeiro pedido.
    assert warm(_Deps(_Kpis(fail=True)), tmp_path / "w.lock") is False  # type: ignore[arg-type]


def test_one_at_a_time(tmp_path: Path) -> None:
    # Cada aquecimento abre a trava por conta própria (como processos distintos): as
    # montagens não se sobrepõem.
    kpis = _Kpis(delay_s=0.15)
    deps = _Deps(kpis)
    threads = [threading.Thread(target=warm, args=(deps, tmp_path / "w.lock")) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    spans = sorted(kpis.spans)
    assert len(spans) == 3
    assert all(a[1] <= b[0] for a, b in itertools.pairwise(spans))


def test_lock_released_after_use(tmp_path: Path) -> None:
    lock = tmp_path / "sub" / "w.lock"
    with exclusive(lock):
        pass
    with exclusive(lock) as waited:
        assert waited < 0.1


def _deps(kpis: _Kpis, settings: ApiSettings) -> ApiDeps:
    return ApiDeps(
        settings=settings,
        resolver=_Resolver(),  # type: ignore[arg-type]
        gold=None,  # type: ignore[arg-type]
        kpis=kpis,  # type: ignore[arg-type]
        catalog=None,  # type: ignore[arg-type]
        engine=None,  # type: ignore[arg-type]
    )


def test_app_warms_on_start_only_when_enabled(tmp_path: Path) -> None:
    off = _Kpis()
    with TestClient(create_app(_deps(off, ApiSettings(rate_limit_per_minute=0)))):
        pass
    assert off.calls == []
    on = _Kpis()
    settings = ApiSettings(
        rate_limit_per_minute=0, warm_on_start=True, warm_lock_path=str(tmp_path / "w.lock")
    )
    with TestClient(create_app(_deps(on, settings))):
        assert on.calls == ["r1"]
