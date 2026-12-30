"""Janelas fixas por IP, chave pessoal (UUID) e serviço da API externa."""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from odb_api.middleware import MAX_TRACKED_CLIENTS
from odb_catalog.api_access import GlobalLimits, Plan

SAO_PAULO = ZoneInfo("America/Sao_Paulo")
AUTH_WINDOW_SECONDS = 10 * 60
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Window:
    name: str
    reset: int


def _failure_window(client: str, now: int) -> Window:
    end = now - now % AUTH_WINDOW_SECONDS + AUTH_WINDOW_SECONDS
    return Window(f"odb:externa:ip:{client}:auth:{end}", end)


@dataclass
class Counter:
    """Maior leitura compartilhada e incrementos feitos durante a indisponibilidade."""

    shared: int = 0
    local: int = 0


@dataclass
class Quota:
    key_id: UUID
    plan: Plan
    day: date
    row_window: Window
    headers: dict[str, str]
    retry_after: int


class Quotas:
    """Contadores compartilhados com cópia local para as quedas do Valkey."""

    def __init__(
        self, client: Any, limits: GlobalLimits, clock: Callable[[], float] = time.time
    ) -> None:
        self.client = client
        self.limits = limits
        self.clock = clock
        self._retry_at = 0.0
        self._local: dict[Window, Counter] = {}
        self._ips: OrderedDict[Window, Counter] = OrderedDict()
        self._cleanup_at = 0

    async def _shared_counts(
        self, now: int, windows: list[Window], read: Window | None, amount: int
    ) -> list[int] | None:
        """Um pipeline por etapa. Se o Valkey cair, aguarda 30 s antes de tentar de novo."""
        if now < self._retry_at:
            return None
        try:
            async with self.client.pipeline(transaction=True) as pipe:
                for window in windows:
                    if amount == 1:
                        pipe.incr(window.name)
                    else:
                        pipe.incrby(window.name, amount)
                    pipe.expire(window.name, max(1, window.reset - now + 1))
                if read is not None:
                    pipe.get(read.name)
                shared = [int(value or 0) for value in (await pipe.execute())[::2]]
            self._retry_at = 0
            return shared
        except Exception as exc:
            if not self._retry_at:
                # Tipo e mensagem distinguem timeout do cliente de conexão recusada (E2,
                # 29/12/2026). A mensagem do cliente traz host e porta, nunca a senha.
                logger.warning(
                    "Valkey indisponível (%s: %s). Quotas por processo por 30 segundos.",
                    type(exc).__name__,
                    str(exc)[:200],
                )
            self._retry_at = now + 30
            return None

    async def _count(
        self,
        windows: list[Window],
        *,
        read: Window | None = None,
        amount: int = 1,
        by_ip: bool = False,
    ) -> list[int]:
        """Incrementa e expira as janelas em uma transação, com leitura opcional ao fim."""
        now = int(self.clock())
        if now >= self._cleanup_at:
            self._local = {k: v for k, v in self._local.items() if k.reset > now}
            self._ips = OrderedDict((k, v) for k, v in self._ips.items() if k.reset > now)
            self._cleanup_at = now + 60
        shared = await self._shared_counts(now, windows, read, amount)
        # A cópia não zera na queda nem na recuperação. Só o laço de eventos a modifica.
        counts = []
        local = self._ips if by_ip else self._local
        for i, current in enumerate([*windows, read] if read else windows):
            counter = local.setdefault(current, Counter())
            if by_ip:
                self._ips.move_to_end(current)
            if shared:
                # Pipelines concorrentes podem terminar fora de ordem. Cada pedido
                # usa a própria leitura; só a cópia para a contingência usa o máximo.
                counter.shared = max(counter.shared, shared[i])
                counts.append(shared[i] + counter.local)
            else:
                if current != read:
                    counter.local += amount
                counts.append(counter.shared + counter.local)
        # Duas janelas por IP. A rotação de clientes não expulsa quotas de chaves ou globais.
        while len(self._ips) > 2 * MAX_TRACKED_CLIENTS:
            self._ips.popitem(last=False)
        return counts

    async def check_ip(self, client: str, per_minute: int, max_failures: int) -> int:
        """Debita o pedido antes da autenticação e consulta as recusas já registradas."""
        now = int(self.clock())
        minute = now - now % 60 + 60
        requests = Window(f"odb:externa:ip:{client}:m:{minute}", minute)
        failures = _failure_window(client, now)
        count, denied = await self._count([requests], read=failures, by_ip=True)
        if denied >= max_failures:
            return failures.reset - now
        return minute - now if count > per_minute else 0

    async def auth_failed(self, client: str) -> None:
        """Chaves pessoais e tokens do Keycloak compartilham o teto de respostas 401."""
        await self._count([_failure_window(client, int(self.clock()))], by_ip=True)

    async def check(self, key_id: UUID, plan: Plan) -> Quota:
        now = int(self.clock())
        local = datetime.fromtimestamp(now, SAO_PAULO)
        midnight = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0)
        end = int(midnight.timestamp())
        minute = now - now % 60 + 60
        prefix = f"odb:externa:{key_id}"
        rows = Window(f"{prefix}:rows:{end}", end)
        second, requests, daily, used_rows = await self._count(
            [
                Window(f"{prefix}:s:{now}", now + 1),
                Window(f"{prefix}:m:{minute}", minute),
                Window(f"{prefix}:d:{end}", end),
            ],
            read=rows,
        )
        if daily > plan.requests_per_day or used_rows >= plan.rows_per_day:
            retry = end - now
        elif requests > plan.requests_per_minute:
            retry = minute - now
        elif second > plan.burst:
            retry = 1
        else:
            retry = await self._check_global(now, minute, end)
        return Quota(
            key_id,
            plan,
            local.date(),
            rows,
            {
                "RateLimit-Limit": str(plan.requests_per_minute),
                "RateLimit-Remaining": str(max(0, plan.requests_per_minute - requests)),
                "RateLimit-Reset": str(minute - now),
                "X-ODB-Quota-Day-Remaining": str(max(0, plan.requests_per_day - daily)),
                "X-ODB-Rows-Day-Remaining": str(max(0, plan.rows_per_day - used_rows)),
            },
            retry,
        )

    def passthrough(self, key_id: UUID, plan: Plan) -> Quota:
        """Pedido sobre um Parquet já pronto (ADR-0067): não consome janelas.

        O arquivo foi debitado ao ser gerado, e servi-lo de novo, inteiro ou por
        intervalos, custa só a leitura do disco.
        """
        now = int(self.clock())
        local = datetime.fromtimestamp(now, SAO_PAULO)
        midnight = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0)
        end = int(midnight.timestamp())
        rows = Window(f"odb:externa:{key_id}:rows:{end}", end)
        return Quota(key_id, plan, local.date(), rows, {}, 0)

    async def _check_global(self, now: int, minute: int, end: int) -> int:
        """Somente pedidos dentro das quotas da chave consomem os dois tetos do serviço."""
        requests, daily = await self._count(
            [
                Window(f"odb:externa:global:m:{minute}", minute),
                Window(f"odb:externa:global:d:{end}", end),
            ]
        )
        if daily > self.limits.requests_per_day:
            return end - now
        return minute - now if requests > self.limits.requests_per_minute else 0

    async def add_rows(self, quota: Quota, amount: int) -> None:
        """Atribui as linhas ao dia de início do pedido, mesmo na virada do dia."""
        (used,) = await self._count([quota.row_window], amount=amount)
        quota.headers["X-ODB-Rows-Day-Remaining"] = str(max(0, quota.plan.rows_per_day - used))
