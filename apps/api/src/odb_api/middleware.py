"""Limite de requisições por cliente e log estruturado de cada requisição (§18.5, §25).

Dois limitadores com a mesma interface (``check``):

* ``RateLimiter``: balde de fichas em memória, por processo;
* ``SharedRateLimiter``: contador por minuto em Valkey, que vale para todos os
  processos e contêineres (V1 do relatório de 13/12/2026). Se o Valkey falhar, cai
  para o balde do próprio processo, com aviso no log, e nunca para "sem limite".

O cliente é o IP; no IPv6, o prefixo /64, para que girar endereços dentro da mesma
rede não multiplique o limite.
"""

from __future__ import annotations

import ipaddress
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Protocol

from fastapi import Request, Response

from odb_api.errors import error_response

logger = logging.getLogger("odb_api.access")
_log = logging.getLogger("odb_api.ratelimit")

# Teto de clientes acompanhados por processo; acima dele, sai o menos recente.
MAX_TRACKED_CLIENTS = 10_000
_IPV6_PREFIX = 64


class Limiter(Protocol):
    """O que o middleware precisa de um limitador."""

    async def check(self, client: str) -> bool:
        """Consome uma requisição do cliente; ``False``: acima do limite."""
        ...

    async def aclose(self) -> None:
        """Libera conexões, se houver."""
        ...


class RateLimiter:
    """Balde de fichas por cliente: ``per_minute`` requisições, recarga contínua."""

    def __init__(
        self,
        per_minute: int,
        clock: Callable[[], float] = time.monotonic,
        max_clients: int = MAX_TRACKED_CLIENTS,
    ) -> None:
        """``per_minute`` = 0 desliga o limite."""
        self._rate = per_minute / 60.0
        self._capacity = float(per_minute)
        self._clock = clock
        self._max_clients = max_clients
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, client: str) -> bool:
        """Consome uma ficha do cliente.

        Ao passar do teto de clientes, sai só o menos recente. Antes, todos os baldes
        eram apagados de uma vez, e quem girava IPs zerava o limite de todos (V1).
        """
        if self._capacity <= 0:
            return True
        now = self._clock()
        with self._lock:
            tokens, last = self._buckets.pop(client, (self._capacity, now))
            tokens = min(self._capacity, tokens + (now - last) * self._rate)
            allowed = tokens >= 1
            self._buckets[client] = (tokens - 1 if allowed else tokens, now)
            while len(self._buckets) > self._max_clients:
                self._buckets.popitem(last=False)
            return allowed

    async def check(self, client: str) -> bool:
        """Interface assíncrona comum aos limitadores."""
        return self.allow(client)

    async def aclose(self) -> None:
        """Nada a fechar: o balde vive na memória do processo."""


def valkey_client(url: str) -> Any:
    """Cliente assíncrono com tempos curtos para os limitadores dos dois serviços.

    Leitura com 1 s: na E2 de 29/12/2026, com a API saturada, 200 ms estouravam com o Valkey
    ocioso (a resposta chegava, mas o laço de eventos não a lia a tempo) e as quotas caíam para
    a contagem por processo.
    """
    import valkey.asyncio as valkey_asyncio  # noqa: PLC0415 - só quando configurado

    return valkey_asyncio.from_url(  # type: ignore[no-untyped-call]
        url, socket_timeout=1.0, socket_connect_timeout=0.2, health_check_interval=30
    )


class SharedRateLimiter:
    """Contador por cliente e minuto em Valkey (janela fixa), comum a todos os processos.

    A janela fixa admite até o dobro do limite na virada do minuto; é um limite contra
    abuso, não uma cobrança exata. Quotas por chave da API externa (ADR-0066) usam o
    mesmo serviço.
    """

    def __init__(
        self,
        client: Any,
        per_minute: int,
        fallback: RateLimiter,
        *,
        prefix: str = "odb:rl",
        clock: Callable[[], float] = time.time,
        retry_after_s: float = 30.0,
    ) -> None:
        """``client``: cliente ``valkey.asyncio``; ``fallback``: balde do processo."""
        self._client = client
        self._limit = per_minute
        self._fallback = fallback
        self._prefix = prefix
        self._clock = clock
        self._retry_after = retry_after_s
        self._down_until = 0.0

    @classmethod
    def from_url(cls, url: str, per_minute: int, **kwargs: Any) -> SharedRateLimiter:
        """Cliente com tempos curtos: o limitador não pode segurar a requisição."""
        client = valkey_client(url)
        return cls(client, per_minute, RateLimiter(per_minute), **kwargs)

    async def check(self, client: str) -> bool:
        """Conta a requisição no minuto corrente; sem Valkey, usa o balde do processo."""
        if self._limit <= 0:
            return True
        now = self._clock()
        if now < self._down_until:
            return self._fallback.allow(client)
        key = f"{self._prefix}:{client}:{int(now // 60)}"
        try:
            async with self._client.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, 120)
                count, _ = await pipe.execute()
        except Exception:  # qualquer falha do Valkey cai para o balde local
            if self._down_until == 0.0:
                _log.warning("valkey indisponível; limite por processo por %ss", self._retry_after)
            self._down_until = now + self._retry_after
            return self._fallback.allow(client)
        self._down_until = 0.0
        return int(count) <= self._limit

    async def aclose(self) -> None:
        """Fecha as conexões com o Valkey (fim do processo ou do teste)."""
        await self._client.aclose()


def rate_key(address: str) -> str:
    """Chave do limite: o IP, ou o prefixo /64 de um IPv6."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/{_IPV6_PREFIX}", strict=False))
    return str(ip)


def client_ip(
    peer: str | None,
    forwarded_for: str | None,
    trusted: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> str:
    """IP do cliente: o último da cadeia ``X-Forwarded-For`` se a conexão vem de um proxy
    confiável; senão, o da própria conexão.

    O último é o que o proxy de borda (Caddy) anotou; os anteriores vêm do cliente e
    podem ser forjados. Valores que não são IP são ignorados.
    """
    if not peer:
        return "unknown"
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    if forwarded_for and any(address in net for net in trusted):
        last = forwarded_for.split(",")[-1].strip()
        try:
            return str(ipaddress.ip_address(last))
        except ValueError:
            return peer
    return peer


def make_middleware(
    limiter: Limiter,
    trusted_proxies: Sequence[str] = (),
) -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    """Middleware HTTP: limite por cliente (exceto ``/health``) e log de acesso."""
    trusted = [ipaddress.ip_network(cidr, strict=False) for cidr in trusted_proxies]

    async def middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        start = time.perf_counter()
        client = client_ip(
            request.client.host if request.client else None,
            request.headers.get("x-forwarded-for"),
            trusted,
        )
        if request.url.path != "/health" and not await limiter.check(rate_key(client)):
            response: Response = error_response(429, "rate_limited", "limite de requisições")
        else:
            response = await call_next(request)
        logger.info(
            "request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - start) * 1000, 1),
                "release_id": response.headers.get("x-odb-release"),
            },
        )
        return response

    return middleware
