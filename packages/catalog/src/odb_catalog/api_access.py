"""Contas, chaves de API e auditoria da API externa (ADR-0066), no banco ``odb_access``.

Formato da chave: ``odb_<prefixo>_<segredo>``.

- O prefixo tem 8 caracteres base32 minúsculos e identifica a chave em listas e na
  auditoria.
- O segredo tem 32 bytes aleatórios em base64url, sem preenchimento (43 caracteres).

Do segredo só o SHA-256 vai para o banco. Por ter 256 bits aleatórios, ele não precisa de
sal nem de hash lento. A chave inteira é devolvida uma única vez, por ``issue_key``.

``AccessAdmin`` é usado pela CLI ``odb api-clients`` e pela página de administração. Cada
ação grava a auditoria na mesma transação. ``KeyVerifier`` é usado pelo serviço
api-externa (E4c).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import tomllib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import IntegrityError

from odb_common.settings import Settings

Role = Literal["admin", "api"]
Status = Literal["ativa", "suspensa"]

KEY_PREFIX = "odb_"
PREFIX_LENGTH = 8
SECRET_BYTES = 32
DEFAULT_KEY_DAYS = 365
MAX_KEY_DAYS = 366
_KEY_RE = re.compile(r"^odb_([a-z2-7]{8})_([A-Za-z0-9_-]{43})$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PLAN_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


class AccessError(ValueError):
    """Pedido recusado (conta inexistente, plano desconhecido, chave já revogada...)."""

    def __init__(self, message: str, *, code: str = "requisicao_invalida") -> None:
        super().__init__(message)
        self.code = code


# --- Chaves ------------------------------------------------------------------------------


def generate_key() -> tuple[str, bytes, str]:
    """Nova chave: ``(prefixo, segredo, chave completa)``."""
    prefix = base64.b32encode(secrets.token_bytes(5)).decode("ascii").lower()
    secret = secrets.token_bytes(SECRET_BYTES)
    encoded = base64.urlsafe_b64encode(secret).decode("ascii").rstrip("=")
    return prefix, secret, f"{KEY_PREFIX}{prefix}_{encoded}"


def parse_key(token: str) -> tuple[str, bytes] | None:
    """``(prefixo, segredo)`` de uma chave bem formada; ``None`` caso contrário."""
    match = _KEY_RE.fullmatch(token)
    if match is None:
        return None
    raw = base64.urlsafe_b64decode(match.group(2) + "=")
    if len(raw) != SECRET_BYTES:  # pragma: no cover - 43 caracteres sempre dão 32 bytes
        return None
    return match.group(1), raw


def secret_digest(secret: bytes) -> bytes:
    """SHA-256 do segredo, como fica guardado em ``api_key.secret_sha256``."""
    return hashlib.sha256(secret).digest()


# --- Planos ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    """Quotas de um plano (``configs/api_externa/planos.toml``)."""

    name: str
    description: str
    requests_per_minute: int
    burst: int
    requests_per_day: int
    rows_per_day: int
    rows_per_file: int | None = None


@dataclass(frozen=True)
class GlobalLimits:
    """Teto do serviço api-externa, somando todas as chaves."""

    requests_per_minute: int
    requests_per_day: int
    expensive_concurrent: int


def _positive(table: Mapping[str, Any], key: str, where: str) -> int:
    value = table.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        msg = f"{where}: '{key}' precisa ser um inteiro positivo"
        raise AccessError(msg)
    return value


def load_plans(path: str | Path) -> tuple[GlobalLimits, dict[str, Plan]]:
    """Lê e valida o arquivo de planos."""
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    raw_global = data.get("global")
    raw_plans = data.get("planos")
    if not isinstance(raw_global, dict) or not isinstance(raw_plans, dict) or not raw_plans:
        msg = f"{path}: faltam as seções [global] e [planos.<nome>]"
        raise AccessError(msg)
    limits = GlobalLimits(
        requests_per_minute=_positive(raw_global, "requisicoes_por_minuto", "[global]"),
        requests_per_day=_positive(raw_global, "requisicoes_por_dia", "[global]"),
        expensive_concurrent=_positive(raw_global, "consultas_caras_simultaneas", "[global]"),
    )
    plans: dict[str, Plan] = {}
    for name, table in raw_plans.items():
        where = f"[planos.{name}]"
        if not _PLAN_RE.fullmatch(name) or not isinstance(table, dict):
            msg = f"{where}: nome inválido (minúsculas, dígitos e _, até 32)"
            raise AccessError(msg)
        plan = Plan(
            name=name,
            description=str(table.get("descricao", "")),
            requests_per_minute=_positive(table, "requisicoes_por_minuto", where),
            burst=_positive(table, "rajada", where),
            requests_per_day=_positive(table, "requisicoes_por_dia", where),
            rows_per_day=_positive(table, "linhas_por_dia", where),
            rows_per_file=_positive(table, "linhas_por_arquivo", where)
            if "linhas_por_arquivo" in table
            else None,
        )
        if plan.requests_per_minute > limits.requests_per_minute:
            msg = f"{where}: requisicoes_por_minuto acima do teto global"
            raise AccessError(msg)
        plans[name] = plan
    return limits, plans


# --- Conexão -----------------------------------------------------------------------------


def access_engine(settings: Settings, role: Role) -> Engine | None:
    """Conexão ao ``odb_access`` com o papel pedido; ``None`` sem a senha configurada."""
    secret = settings.access_admin_password if role == "admin" else settings.access_api_password
    if not secret.get_secret_value():
        return None
    target = settings.model_copy(
        update={
            "pg_database": settings.access_database,
            "pg_user": f"odb_access_{role}",
            "pg_password": secret,
        }
    )
    return create_engine(
        target.postgres_url(),
        pool_size=2,
        max_overflow=0,
        pool_pre_ping=True,
        connect_args={"application_name": f"odb-access-{role}"},
    )


def owner_url(settings: Settings) -> str:
    """URL do ``odb_access`` com o papel da configuração (o dono, para as migrações)."""
    return settings.model_copy(update={"pg_database": settings.access_database}).postgres_url()


# --- Administração -----------------------------------------------------------------------


@dataclass(frozen=True)
class Account:
    """Conta da API externa, como a administração a vê."""

    account_id: UUID
    email: str
    display_name: str
    plan: str
    status: str
    created_at: datetime
    active_keys: int


@dataclass(frozen=True)
class ApiKey:
    """Chave sem o segredo."""

    key_id: UUID
    email: str
    prefix: str
    label: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    revoked_reason: str | None
    last_used_at: datetime | None


@dataclass(frozen=True)
class IssuedKey:
    """Chave recém-emitida. ``token`` só existe aqui: mostre uma vez e descarte."""

    key_id: UUID
    prefix: str
    token: str
    expires_at: datetime


@dataclass(frozen=True)
class AuditEvent:
    """Linha da auditoria."""

    event_id: int
    at: datetime
    actor: str
    action: str
    email: str | None
    prefix: str | None
    detail: dict[str, Any]


@dataclass(frozen=True)
class DailyUsage:
    """Consumo de todas as chaves de uma conta em um dia de São Paulo."""

    day: date
    email: str
    requests: int
    rows: int


def normalize_email(email: str) -> str:
    """E-mail em minúsculas, sem espaços nas pontas; recusa formato inválido."""
    value = email.strip().lower()
    if len(value) > 254 or "\x00" in value or not _EMAIL_RE.fullmatch(value):  # noqa: PLR2004
        msg = f"e-mail inválido: {email!r}"
        raise AccessError(msg)
    return value


def _audit(
    actor: str,
    conn: Connection,
    action: str,
    account_id: UUID | None,
    key_id: UUID | None = None,
    *,
    detail: str = "{}",
) -> None:
    conn.execute(
        text(
            "INSERT INTO audit_event (actor, action, account_id, key_id, detail) "
            "VALUES (:actor, :action, :account_id, :key_id, CAST(:detail AS jsonb))"
        ),
        {
            "actor": actor,
            "action": action,
            "account_id": account_id,
            "key_id": key_id,
            "detail": detail,
        },
    )


def _issue_key(conn: Connection, actor: str, account_id: UUID, label: str, days: int) -> IssuedKey:
    expires_at = datetime.now(UTC) + timedelta(days=days)
    for _ in range(5):
        prefix, secret, token = generate_key()
        try:
            with conn.begin_nested():
                key_id: UUID = conn.execute(
                    text(
                        "INSERT INTO api_key "
                        "(account_id, prefix, secret_sha256, label, expires_at) "
                        "VALUES (:account, :prefix, :digest, :label, :expires) "
                        "RETURNING key_id"
                    ),
                    {
                        "account": account_id,
                        "prefix": prefix,
                        "digest": secret_digest(secret),
                        "label": label,
                        "expires": expires_at,
                    },
                ).scalar_one()
            break
        except IntegrityError:  # prefixo repetido (40 bits): sorteia de novo
            continue
    else:  # pragma: no cover - cinco colisões seguidas de 40 bits
        msg = "não foi possível sortear um prefixo livre"
        raise AccessError(msg)
    _audit(
        actor,
        conn,
        "chave_emitida",
        account_id,
        key_id,
        detail=_json({"prefixo": prefix, "rotulo": label, "dias": days}),
    )
    return IssuedKey(key_id=key_id, prefix=prefix, token=token, expires_at=expires_at)


def _revoke_key(
    conn: Connection, actor: str, account_id: UUID, key_id: UUID, prefix: str, *, reason: str
) -> None:
    conn.execute(
        text("UPDATE api_key SET revoked_at = now(), revoked_reason = :reason WHERE key_id = :id"),
        {"reason": reason, "id": key_id},
    )
    _audit(
        actor,
        conn,
        "chave_revogada",
        account_id,
        key_id,
        detail=_json({"prefixo": prefix.strip().lower(), "motivo": reason}),
    )


class AccessAdmin:
    """Ações de administração; cada uma grava a auditoria na mesma transação."""

    def __init__(self, engine: Engine, actor: str, plans: Mapping[str, Plan]) -> None:
        if not 1 <= len(actor) <= 120:  # noqa: PLR2004
            msg = "ator da auditoria precisa ter de 1 a 120 caracteres"
            raise AccessError(msg)
        self._engine = engine
        self._actor = actor
        self._plans = plans

    def _check_plan(self, plan: str) -> None:
        if plan not in self._plans:
            known = ", ".join(sorted(self._plans)) or "nenhum"
            msg = f"plano desconhecido: {plan!r} (disponíveis: {known})"
            raise AccessError(msg, code="plano_invalido")

    @staticmethod
    def _account_row(conn: Connection, email: str) -> Any:
        row = conn.execute(
            text("SELECT account_id, plan, status FROM account WHERE email = :email FOR UPDATE"),
            {"email": normalize_email(email)},
        ).one_or_none()
        if row is None:
            msg = f"conta não encontrada: {email}"
            raise AccessError(msg, code="conta_inexistente")
        return row

    def create_account(self, email: str, display_name: str, plan: str) -> UUID:
        """Cria a conta para vínculo posterior pelo e-mail."""
        address = normalize_email(email)
        name = display_name.strip()
        if not 1 <= len(name) <= 120:  # noqa: PLR2004
            msg = "nome precisa ter de 1 a 120 caracteres"
            raise AccessError(msg)
        self._check_plan(plan)
        with self._engine.begin() as conn:
            try:
                with conn.begin_nested():
                    account_id: UUID = conn.execute(
                        text(
                            "INSERT INTO account (email, display_name, plan) "
                            "VALUES (:email, :name, :plan) RETURNING account_id"
                        ),
                        {"email": address, "name": name, "plan": plan},
                    ).scalar_one()
            except IntegrityError as exc:
                msg = f"já existe conta com o e-mail {address}"
                raise AccessError(msg, code="conta_existente") from exc
            _audit(self._actor, conn, "conta_criada", account_id, detail=_json({"plano": plan}))
        return account_id

    def set_status(self, email: str, status: Status, reason: str) -> None:
        """Suspende ou reativa a conta. Suspensa, nenhuma chave dela é aceita."""
        reason = _reason(reason)
        with self._engine.begin() as conn:
            row = self._account_row(conn, email)
            if row.status == status:
                msg = f"a conta já está {status}"
                raise AccessError(msg)
            conn.execute(
                text(
                    "UPDATE account SET status = :status, updated_at = now() WHERE account_id = :id"
                ),
                {"status": status, "id": row.account_id},
            )
            action = "conta_suspensa" if status == "suspensa" else "conta_reativada"
            _audit(self._actor, conn, action, row.account_id, detail=_json({"motivo": reason}))

    def set_plan(self, email: str, plan: str) -> None:
        """Troca o plano (as quotas) da conta."""
        self._check_plan(plan)
        with self._engine.begin() as conn:
            row = self._account_row(conn, email)
            if row.plan == plan:
                msg = f"a conta já está no plano {plan}"
                raise AccessError(msg)
            conn.execute(
                text("UPDATE account SET plan = :plan, updated_at = now() WHERE account_id = :id"),
                {"plan": plan, "id": row.account_id},
            )
            _audit(
                self._actor,
                conn,
                "plano_alterado",
                row.account_id,
                detail=_json({"de": row.plan, "para": plan}),
            )

    def issue_key(self, email: str, label: str, days: int = DEFAULT_KEY_DAYS) -> IssuedKey:
        """Emite uma chave para a conta. A chave completa só existe no retorno."""
        label = label.strip()
        if not 1 <= len(label) <= 80:  # noqa: PLR2004
            msg = "rótulo precisa ter de 1 a 80 caracteres"
            raise AccessError(msg)
        if not 1 <= days <= MAX_KEY_DAYS:
            msg = f"validade precisa ser de 1 a {MAX_KEY_DAYS} dias"
            raise AccessError(msg)
        with self._engine.begin() as conn:
            row = self._account_row(conn, email)
            if row.status != "ativa":
                msg = "conta suspensa não recebe chave nova"
                raise AccessError(msg)
            return _issue_key(conn, self._actor, row.account_id, label, days)

    def revoke_key(self, prefix: str, reason: str) -> None:
        """Revoga a chave pelo prefixo. Não há como desfazer: emita outra."""
        reason = _reason(reason)
        with self._engine.begin() as conn:
            row = conn.execute(
                text(
                    "SELECT key_id, account_id, revoked_at FROM api_key "
                    "WHERE prefix = :prefix FOR UPDATE"
                ),
                {"prefix": prefix.strip().lower()},
            ).one_or_none()
            if row is None:
                msg = f"chave não encontrada: {prefix}"
                raise AccessError(msg, code="chave_nao_encontrada")
            if row.revoked_at is not None:
                msg = "a chave já está revogada"
                raise AccessError(msg)
            _revoke_key(conn, self._actor, row.account_id, row.key_id, prefix, reason=reason)

    def accounts(self) -> list[Account]:
        """Contas, com o número de chaves válidas de cada uma."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT a.account_id, a.email, a.display_name, a.plan, a.status, "
                    "a.created_at, count(k.key_id) AS active_keys "
                    "FROM account a LEFT JOIN api_key k ON k.account_id = a.account_id "
                    "AND k.revoked_at IS NULL AND k.expires_at > now() "
                    "GROUP BY a.account_id ORDER BY a.email"
                )
            ).all()
        return [Account(**row._mapping) for row in rows]

    def keys(self, email: str | None = None) -> list[ApiKey]:
        """Chaves (sem segredo), de uma conta ou de todas."""
        query = (
            "SELECT k.key_id, a.email, k.prefix, k.label, k.created_at, k.expires_at, "
            "k.revoked_at, k.revoked_reason, k.last_used_at "
            "FROM api_key k JOIN account a ON a.account_id = k.account_id "
        )
        params: dict[str, Any] = {}
        if email is not None:
            query += "WHERE a.email = :email "
            params["email"] = normalize_email(email)
        query += "ORDER BY a.email, k.created_at"
        with self._engine.connect() as conn:
            rows = conn.execute(text(query), params).all()
        return [ApiKey(**row._mapping) for row in rows]

    def audit(self, limit: int = 50) -> list[AuditEvent]:
        """Últimos eventos da auditoria, do mais recente para o mais antigo."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT e.event_id, e.at, e.actor, e.action, a.email, k.prefix, e.detail "
                    "FROM audit_event e "
                    "LEFT JOIN account a ON a.account_id = e.account_id "
                    "LEFT JOIN api_key k ON k.key_id = e.key_id "
                    "ORDER BY e.event_id DESC LIMIT :limit"
                ),
                {"limit": max(1, min(limit, 1000))},
            ).all()
        return [AuditEvent(**row._mapping) for row in rows]

    def usage(self, days: int = 30) -> list[DailyUsage]:
        """Soma inclusive chaves revogadas, do dia atual até o início do intervalo."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT u.day, a.email, sum(u.requests)::bigint AS requests, "
                    "sum(u.rows)::bigint AS rows "
                    "FROM usage_daily u JOIN api_key k USING (key_id) "
                    "JOIN account a USING (account_id) "
                    "WHERE u.day BETWEEN (now() AT TIME ZONE 'America/Sao_Paulo')::date "
                    "- (:days - 1) AND (now() AT TIME ZONE 'America/Sao_Paulo')::date "
                    "GROUP BY u.day, a.email ORDER BY u.day DESC, a.email"
                ),
                {"days": days},
            ).all()
        return [DailyUsage(**row._mapping) for row in rows]


# --- Verificação (serviço api-externa) ---------------------------------------------------


@dataclass(frozen=True)
class KeyIdentity:
    """Quem está por trás de uma chave aceita."""

    key_id: UUID
    account_id: UUID
    prefix: str
    plan: str
    expires_at: datetime | None = None


class KeyVerifier:
    """Confere chaves do cabeçalho ``Authorization: Bearer`` (papel ``odb_access_api``)."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def verify(self, token: str) -> KeyIdentity | None:
        """A identidade da chave, ou ``None`` se inválida, revogada, vencida ou suspensa.

        A comparação do hash é em tempo constante. Todos os motivos de recusa dão o mesmo
        ``None``, para não revelar se o prefixo existe.
        """
        parsed = parse_key(token)
        if parsed is None:
            return None
        prefix, secret = parsed
        with self._engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT k.key_id, k.account_id, k.secret_sha256, k.revoked_at, "
                    "k.expires_at, a.status, a.plan "
                    "FROM api_key k JOIN account a ON a.account_id = k.account_id "
                    "WHERE k.prefix = :prefix"
                ),
                {"prefix": prefix},
            ).one_or_none()
        digest = secret_digest(secret)
        stored = bytes(row.secret_sha256) if row is not None else bytes(32)
        if not hmac.compare_digest(digest, stored) or row is None:
            return None
        if row.revoked_at is not None or row.status != "ativa":
            return None
        if row.expires_at <= datetime.now(UTC):
            return None
        return KeyIdentity(
            key_id=row.key_id,
            account_id=row.account_id,
            prefix=prefix,
            plan=row.plan,
            expires_at=row.expires_at,
        )


def _reason(reason: str) -> str:
    value = reason.strip()
    if not 1 <= len(value) <= 200:  # noqa: PLR2004
        msg = "motivo precisa ter de 1 a 200 caracteres"
        raise AccessError(msg)
    return value


def _json(data: Mapping[str, object]) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


class SelfServiceError(AccessError):
    """Recusa do autosserviço com código estável para a API."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message, code=code)


@dataclass(frozen=True)
class PersonalAccount:
    """Conta autenticada e bloqueada até o fim da transação do autosserviço."""

    conn: Connection
    account_id: UUID
    email: str
    display_name: str
    plan: str
    status: str
    terms_version: str | None

    @property
    def actor(self) -> str:
        return f"conta:{self.email}"

    def usage(self, day: date) -> dict[str, int]:
        """Consumo agregado da conta, inclusive de chaves já revogadas."""
        row = self.conn.execute(
            text(
                "SELECT coalesce(sum(requests), 0), coalesce(sum(rows), 0) "
                "FROM usage_daily JOIN api_key USING (key_id) "
                "WHERE account_id = :id AND day = :day"
            ),
            {"id": self.account_id, "day": day},
        ).one()
        return {"requests": int(row[0]), "rows": int(row[1])}

    def list_keys(self) -> list[dict[str, Any]]:
        """Chaves da conta sem o segredo nem o seu resumo."""
        result = self.conn.execute(
            text(
                "SELECT prefix, label, created_at, expires_at, revoked_at, last_used_at, "
                "CASE WHEN revoked_at IS NOT NULL THEN 'revoked' "
                "WHEN expires_at <= now() THEN 'expired' ELSE 'active' END AS state "
                "FROM api_key WHERE account_id = :id ORDER BY created_at"
            ),
            {"id": self.account_id},
        )
        return [dict(row) for row in result.mappings()]

    def accept_terms(self, version: str, required: str) -> None:
        if not required or version != required:
            raise SelfServiceError("termos_divergentes", "Versão dos termos divergente.")
        self.conn.execute(
            text(
                "UPDATE account SET terms_version = :version, terms_accepted_at = now(), "
                "updated_at = now() WHERE account_id = :id"
            ),
            {"id": self.account_id, "version": version},
        )
        _audit(
            self.actor,
            self.conn,
            "termos_aceitos",
            self.account_id,
            detail=_json({"versao": version}),
        )

    def issue_key(self, label: str, days: int, required: str, maximum: int) -> IssuedKey:
        if required and self.terms_version != required:
            raise SelfServiceError("termos_pendentes", "Aceite os termos antes de criar uma chave.")
        active = self.conn.execute(
            text(
                "SELECT count(*) FROM api_key WHERE account_id = :id "
                "AND revoked_at IS NULL AND expires_at > now()"
            ),
            {"id": self.account_id},
        ).scalar_one()
        if active >= maximum:
            raise SelfServiceError("limite_de_chaves", "Limite de chaves ativas atingido.")
        return _issue_key(self.conn, self.actor, self.account_id, label, days)

    def revoke_key(self, prefix: str, reason: str | None) -> None:
        row = self.conn.execute(
            text(
                "SELECT key_id, revoked_at FROM api_key "
                "WHERE account_id = :id AND prefix = :prefix FOR UPDATE"
            ),
            {"id": self.account_id, "prefix": prefix},
        ).one_or_none()
        if row is None:
            raise SelfServiceError("chave_nao_encontrada", "Chave não encontrada.")
        if row.revoked_at is None:
            _revoke_key(
                self.conn,
                self.actor,
                self.account_id,
                row.key_id,
                prefix,
                reason=(reason or "").strip() or "revogada pela pessoa",
            )


def _personal_row(conn: Connection, sub: UUID, email: str) -> Any:
    # Um e-mail já ligado a outro sub impede o acesso. Entre o vínculo da própria
    # pessoa e um convite ainda sem sub, prevalece o vínculo.
    return conn.execute(
        text(
            "SELECT account_id, email, display_name, plan, status, terms_version, keycloak_sub "
            "FROM account WHERE keycloak_sub = :sub OR email = :email "
            "ORDER BY (keycloak_sub <> :sub) DESC NULLS LAST LIMIT 1 FOR UPDATE"
        ),
        {"sub": sub, "email": email.strip().lower()},
    ).one_or_none()


@contextmanager
def personal_account(
    engine: Engine, sub: UUID, email: str, *, signup_plan: str = ""
) -> Iterator[PersonalAccount]:
    """Serializa as ações da pessoa. Só o GET com e-mail verificado informa signup_plan."""
    with engine.begin() as conn:
        row = _personal_row(conn, sub, email)
        if row is None and signup_plan:
            address = normalize_email(email)
            account_id = conn.execute(
                text(
                    "INSERT INTO account (email, display_name, keycloak_sub, plan) "
                    "VALUES (:email, :name, :sub, :plan) ON CONFLICT DO NOTHING "
                    "RETURNING account_id"
                ),
                {"email": address, "name": address[:120], "sub": sub, "plan": signup_plan},
            ).scalar_one_or_none()
            if account_id is not None:
                _audit(
                    f"conta:{sub}",
                    conn,
                    "conta_criada_autosservico",
                    account_id,
                    detail=_json({"plano": signup_plan}),
                )
            # Outro pedido pode ter criado o vínculo ou reservado o e-mail nesse intervalo.
            row = _personal_row(conn, sub, address)
        if row is None:
            raise SelfServiceError("sem_conta", "Não há conta cadastrada para este acesso.")
        if row.keycloak_sub is not None and row.keycloak_sub != sub:
            raise SelfServiceError("conta_vinculada_a_outro", "Conta vinculada a outro usuário.")
        if row.status != "ativa":
            raise SelfServiceError("conta_suspensa", "Conta suspensa.")
        account = PersonalAccount(
            conn,
            row.account_id,
            row.email,
            row.display_name,
            row.plan,
            row.status,
            row.terms_version,
        )
        if row.keycloak_sub is None:
            conn.execute(
                text(
                    "UPDATE account SET keycloak_sub = :sub, updated_at = now() "
                    "WHERE account_id = :id"
                ),
                {"sub": sub, "id": account.account_id},
            )
            _audit(account.actor, conn, "conta_vinculada", account.account_id)
        yield account


def record_usage(
    engine: Engine, key_id: UUID, day: date, rows: int, size: int, *, touch: bool
) -> None:
    """Acumula o consumo da resposta e, quando devido, marca o último uso."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO usage_daily (day, key_id, requests, rows, bytes) "
                "VALUES (:day, :key, 1, :rows, :size) ON CONFLICT (day, key_id) DO UPDATE SET "
                "requests = usage_daily.requests + 1, rows = usage_daily.rows + excluded.rows, "
                "bytes = usage_daily.bytes + excluded.bytes, updated_at = now()"
            ),
            {"key": key_id, "day": day, "rows": rows, "size": size},
        )
        if touch:
            conn.execute(
                text("UPDATE api_key SET last_used_at = now() WHERE key_id = :key"), {"key": key_id}
            )
