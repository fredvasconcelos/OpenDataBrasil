"""Limitador de requisições (V1 do relatório de 13/12/2026)."""

from __future__ import annotations

import asyncio
import os
from typing import Any

import pytest

from odb_api.middleware import RateLimiter, SharedRateLimiter, rate_key


def test_descarta_so_o_menos_recente_ao_passar_do_teto() -> None:
    """Girar IPs não zera o balde dos outros clientes (antes: ``clear()`` de todos)."""
    limiter = RateLimiter(1, clock=lambda: 0.0, max_clients=3)
    assert limiter.allow("antigo")
    assert limiter.allow("abusador")
    assert not limiter.allow("abusador")  # esgotou
    assert limiter.allow("giro-1")  # 3 clientes: no teto
    assert limiter.allow("giro-2")  # 4º: sai só o menos recente ("antigo")
    assert not limiter.allow("abusador")  # continua barrado
    assert not limiter.allow("giro-1")


def test_cliente_usado_sobe_na_fila_e_nao_e_expulso() -> None:
    limiter = RateLimiter(1, clock=lambda: 0.0, max_clients=2)
    assert limiter.allow("a")
    assert limiter.allow("b")
    assert not limiter.allow("a")  # usado de novo: vira o mais recente
    assert limiter.allow("c")  # expulsa b, não a
    assert not limiter.allow("a")


@pytest.mark.parametrize(
    ("address", "key"),
    [
        ("203.0.113.9", "203.0.113.9"),
        ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:ffff:ffff:ffff:ffff", "2001:db8:1:2::/64"),
        ("::ffff:203.0.113.9", "203.0.113.9"),
        ("unknown", "unknown"),
    ],
)
def test_ipv6_agrupado_por_64(address: str, key: str) -> None:
    assert rate_key(address) == key


class _Pipe:
    def __init__(self, store: dict[str, int], fail: bool) -> None:
        self._store = store
        self._fail = fail
        self._ops: list[tuple[str, str]] = []

    async def __aenter__(self) -> _Pipe:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    def incr(self, key: str) -> None:
        self._ops.append(("incr", key))

    def expire(self, key: str, _seconds: int) -> None:
        self._ops.append(("expire", key))

    async def execute(self) -> list[Any]:
        if self._fail:
            raise ConnectionError("valkey fora")
        out: list[Any] = []
        for op, key in self._ops:
            if op == "incr":
                self._store[key] = self._store.get(key, 0) + 1
                out.append(self._store[key])
            else:
                out.append(True)
        return out


class _FakeValkey:
    def __init__(self) -> None:
        self.store: dict[str, int] = {}
        self.fail = False

    def pipeline(self, transaction: bool = True) -> _Pipe:
        assert transaction
        return _Pipe(self.store, self.fail)


def test_contador_comum_vale_para_todos_os_processos() -> None:
    fake = _FakeValkey()
    now = {"t": 120.0}
    # Dois "processos" com o mesmo Valkey: o limite é do serviço, não de cada um.
    a = SharedRateLimiter(fake, 3, RateLimiter(3), clock=lambda: now["t"])
    b = SharedRateLimiter(fake, 3, RateLimiter(3), clock=lambda: now["t"])

    async def run() -> list[bool]:
        return [
            await a.check("ip"),
            await b.check("ip"),
            await a.check("ip"),
            await b.check("ip"),
        ]

    assert asyncio.run(run()) == [True, True, True, False]
    now["t"] = 180.0  # minuto seguinte
    assert asyncio.run(a.check("ip"))


def test_sem_valkey_cai_para_o_balde_do_processo_e_volta() -> None:
    fake = _FakeValkey()
    fake.fail = True
    now = {"t": 0.0}
    limiter = SharedRateLimiter(
        fake, 2, RateLimiter(2, clock=lambda: now["t"]), clock=lambda: now["t"], retry_after_s=30
    )
    results = [asyncio.run(limiter.check("ip")) for _ in range(3)]
    assert results == [True, True, False]  # nunca "sem limite"
    fake.fail = False
    now["t"] = 10.0  # ainda na espera: não tenta o Valkey
    asyncio.run(limiter.check("outro"))
    assert fake.store == {}
    now["t"] = 31.0  # passou a espera: volta ao contador comum
    assert asyncio.run(limiter.check("ip"))
    assert fake.store == {"odb:rl:ip:0": 1}


def test_limite_zero_desliga() -> None:
    limiter = SharedRateLimiter(_FakeValkey(), 0, RateLimiter(0))
    assert asyncio.run(limiter.check("x"))


@pytest.mark.skipif(not os.environ.get("ODB_TEST_VALKEY_URL"), reason="sem Valkey de teste")
def test_valkey_real() -> None:
    """Com ``ODB_TEST_VALKEY_URL``, confere INCR/EXPIRE num Valkey de verdade."""
    url = os.environ["ODB_TEST_VALKEY_URL"]

    async def run() -> list[bool]:
        limiter = SharedRateLimiter.from_url(url, 2, prefix=f"odb:test:{os.getpid()}")
        try:
            return [await limiter.check("ip") for _ in range(3)]
        finally:
            await limiter.aclose()

    assert asyncio.run(run()) == [True, True, False]
