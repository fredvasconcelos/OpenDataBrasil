"""Publicação transacional de releases (§10.9, §12.6, §17.2).

Ciclo de vida::

    draft ──validate()──▶ validated ──activate()──▶ active ──(novo ativo)──▶ superseded
      └──────────────▶ failed ◀───────────────┘

* ``validate`` confere qualidade e existência de cada versão Delta e congela o
  manifesto;
* ``activate`` roda numa única transação PostgreSQL: trava o release e o
  escopo, troca o ativo anterior para ``superseded``, ativa o novo e verifica
  de novo as versões no log Delta. Qualquer falha desfaz tudo, e o release
  anterior continua vigente. Depois, a falha é registrada em transação própria;
* o índice único parcial garante no máximo um release ativo por escopo.

Delta e PostgreSQL não compartilham transação. A escrita Delta precede o
release, e a "publicação" é só a ativação do ponteiro no PostgreSQL (publicação
em duas etapas).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

from sqlalchemy import Connection, Engine, text

QualityStatus = Literal["passed", "failed", "not_run"]
ReleaseStatus = Literal["draft", "validated", "active", "superseded", "failed"]
PapelRelease = Literal[
    "vitrine", "desenvolvimento", "insercao", "retorno", "contas_vigente", "protegido"
]
_PAPEIS_EXCLUSIVOS = ("vitrine", "desenvolvimento", "insercao")
Disponibilidade = Literal["disponivel", "arquivado", "retirado"]


class PublicationError(RuntimeError):
    """Transição de publicação rejeitada."""


class VersionVerifier(Protocol):
    """Confirma que uma versão Delta existe e pode ser lida (``DeltaReader`` atende)."""

    def has_version(self, table_uri: str, version: int) -> bool:
        """Retorna True se a versão estiver disponível."""
        ...


@dataclass(frozen=True, slots=True)
class TableVersion:
    """Versão de uma tabela lógica incluída em um release."""

    table_id: str
    storage_uri: str
    delta_version: int
    contract_version: str
    quality_status: QualityStatus = "passed"


@dataclass(frozen=True, slots=True)
class ArmazenamentoRelease:
    """Papéis atuais e última decisão sobre os arquivos, se houver (ADR-0069)."""

    release_id: str
    papeis: list[str]
    disponibilidade: Disponibilidade
    motivo: str | None
    decidido_por: str | None
    decidido_em: datetime | None
    arquivos_removidos: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Release:
    """Estado de um release lido do catálogo."""

    release_id: str
    scope: str
    status: ReleaseStatus
    code_version: str
    manifest: dict[str, Any]
    tables: dict[str, TableVersion] = field(default_factory=dict)
    activated_at: datetime | None = None
    failure_reason: str | None = None
    armazenamento: ArmazenamentoRelease | None = None


_SELECT_RELEASE = """
    SELECT release_id::text, scope, status, code_version, manifest, activated_at, failure_reason
    FROM publication.release
"""

_SELECT_STORAGE = """
    SELECT release_id::text, COALESCE(papeis, '{}'::text[]) AS papeis,
           COALESCE(disponibilidade, 'disponivel') AS disponibilidade,
           motivo, decidido_por, decidido_em,
           COALESCE(arquivos_removidos, '{}'::jsonb) AS arquivos_removidos
    FROM publication.release_storage
    FULL JOIN (
        SELECT release_id, array_agg(papel ORDER BY papel) AS papeis
        FROM publication.release_role GROUP BY release_id
    ) AS atribuicoes USING (release_id)
"""


def _tem_armazenamento(conn: Connection) -> bool:
    """Catálogos anteriores à 0007 ainda podem servir releases."""
    return (
        conn.execute(text("SELECT to_regclass('publication.release_storage')")).scalar() is not None
    )


def _armazenamento(conn: Connection, release_id: str) -> ArmazenamentoRelease | None:
    if not _tem_armazenamento(conn):
        return None
    row = (
        conn.execute(text(_SELECT_STORAGE + "WHERE release_id = :id"), {"id": release_id})
        .mappings()
        .one_or_none()
    )
    return ArmazenamentoRelease(**row) if row is not None else None


def _travar_release(conn: Connection, release_id: str) -> str:
    """Estabiliza o status do evento e serializa as decisões do mesmo release."""
    status = conn.execute(
        text("SELECT status FROM publication.release WHERE release_id = :id FOR NO KEY UPDATE"),
        {"id": release_id},
    ).scalar_one_or_none()
    if status is None:
        msg = f"release inexistente: {release_id}"
        raise PublicationError(msg)
    return str(status)


class PublicationService:
    """Operações de publicação sobre o schema ``publication``."""

    def __init__(self, engine: Engine, verifier: VersionVerifier, actor: str) -> None:
        """``actor`` identifica o processo ou responsável registrado nos eventos."""
        self._engine = engine
        self._verifier = verifier
        self._actor = actor

    # ------------------------------------------------------------- leitura

    @staticmethod
    def _load(conn: Connection, where: str, params: dict[str, Any]) -> Release | None:
        row = conn.execute(text(_SELECT_RELEASE + where), params).mappings().first()
        if row is None:
            return None
        tables = {
            t["table_id"]: TableVersion(
                table_id=t["table_id"],
                storage_uri=t["storage_uri"],
                delta_version=int(t["delta_version"]),
                contract_version=t["contract_version"],
                quality_status=t["quality_status"],
            )
            for t in conn.execute(
                text(
                    "SELECT table_id, storage_uri, delta_version, contract_version, quality_status "
                    "FROM publication.release_table WHERE release_id = :id ORDER BY table_id"
                ),
                {"id": row["release_id"]},
            ).mappings()
        }
        return Release(
            release_id=row["release_id"],
            scope=row["scope"],
            status=row["status"],
            code_version=row["code_version"],
            manifest=dict(row["manifest"]),
            tables=tables,
            activated_at=row["activated_at"],
            failure_reason=row["failure_reason"],
            armazenamento=_armazenamento(conn, row["release_id"]),
        )

    def get(self, release_id: str) -> Release:
        """Release por identificador (inclusive os substituídos, para reprodutibilidade)."""
        with self._engine.connect() as conn:
            release = self._load(conn, "WHERE release_id = :id", {"id": release_id})
        if release is None:
            msg = f"release inexistente: {release_id}"
            raise PublicationError(msg)
        return release

    def active(self, scope: str) -> Release | None:
        """Release vigente do escopo, se houver."""
        with self._engine.connect() as conn:
            return self._load(conn, "WHERE scope = :s AND status = 'active'", {"s": scope})

    def list_releases(self, scope: str | None = None, limit: int = 20) -> list[Release]:
        """Releases mais recentes (de um escopo ou de todos)."""
        where = "WHERE scope = :s " if scope else ""
        with self._engine.connect() as conn:
            ids = (
                conn.execute(
                    text(
                        f"SELECT release_id::text FROM publication.release {where}"  # noqa: S608
                        "ORDER BY created_at DESC LIMIT :n"
                    ),
                    {"s": scope, "n": limit},
                )
                .scalars()
                .all()
            )
            releases = [self._load(conn, "WHERE release_id = :id", {"id": i}) for i in ids]
        return [r for r in releases if r is not None]

    def resolve(self, scope: str, table_id: str) -> TableVersion:
        """Versão autorizada de uma tabela lógica no release vigente."""
        release = self.active(scope)
        if release is None:
            msg = f"nenhum release ativo para o escopo {scope!r}"
            raise PublicationError(msg)
        try:
            return release.tables[table_id]
        except KeyError as exc:
            msg = f"tabela {table_id!r} não publicada no escopo {scope!r}"
            raise PublicationError(msg) from exc

    # ------------------------------------------------------------- retenção

    def armazenamento(self, release_id: str) -> ArmazenamentoRelease | None:
        """Sem decisão registrada, o release continua disponível."""
        with self._engine.connect() as conn:
            return _armazenamento(conn, release_id)

    def papeis(self) -> list[ArmazenamentoRelease]:
        """Lista os titulares atuais, com todos os papéis de cada release."""
        with self._engine.connect() as conn:
            if not _tem_armazenamento(conn):
                return []
            rows = conn.execute(
                text(_SELECT_STORAGE + "WHERE papeis IS NOT NULL ORDER BY release_id")
            ).mappings()
            return [ArmazenamentoRelease(**row) for row in rows]

    def papeis_do_release(self, release_id: str) -> list[str]:
        """Um release sem papéis está aposentado."""
        registro = self.armazenamento(release_id)
        return registro.papeis if registro else []

    def definir_papel(
        self, release_id: str, papel: PapelRelease, motivo: str, decidido_por: str
    ) -> None:
        """Acrescenta um papel ou transfere sua titularidade em uma transação."""
        with self._engine.begin() as conn:
            if papel in _PAPEIS_EXCLUSIVOS:
                # Inclui a primeira atribuição, sem titular anterior para travar.
                conn.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended('odb.retencao', 0))")
                )
            status = _travar_release(conn, release_id)
            registro = _armazenamento(conn, release_id)
            if registro and registro.disponibilidade == "retirado":
                msg = f"release {release_id} retirado do disco, restaure antes de atribuir papel"
                raise PublicationError(msg)
            if papel in _PAPEIS_EXCLUSIVOS:
                anterior = conn.execute(
                    text(
                        "SELECT release_id::text FROM publication.release_role "
                        "WHERE papel = :papel AND release_id <> :id"
                    ),
                    {"papel": papel, "id": release_id},
                ).scalar_one_or_none()
                if anterior is not None:
                    self._remover_papel(conn, anterior, papel, motivo, decidido_por)
            result = conn.execute(
                text(
                    """
                    INSERT INTO publication.release_role
                        (release_id, papel, motivo, decidido_por)
                    VALUES (:id, :papel, :motivo, :por)
                    ON CONFLICT (release_id, papel) DO NOTHING
                    """
                ),
                {"id": release_id, "papel": papel, "motivo": motivo, "por": decidido_por},
            )
            if result.rowcount:
                self._event(
                    conn,
                    release_id,
                    status,
                    status,
                    {"papel": papel, "acao": "atribuir", "motivo": motivo},
                    actor=decidido_por,
                )

    def remover_papel(
        self, release_id: str, papel: PapelRelease, motivo: str, decidido_por: str
    ) -> None:
        """Remove apenas o papel informado, mantendo a disponibilidade física."""
        with self._engine.begin() as conn:
            self._remover_papel(conn, release_id, papel, motivo, decidido_por)

    def _remover_papel(
        self, conn: Connection, release_id: str, papel: PapelRelease, motivo: str, decidido_por: str
    ) -> None:
        status = _travar_release(conn, release_id)
        result = conn.execute(
            text("DELETE FROM publication.release_role WHERE release_id = :id AND papel = :papel"),
            {"id": release_id, "papel": papel},
        )
        if result.rowcount:
            self._event(
                conn,
                release_id,
                status,
                status,
                {"papel": papel, "acao": "remover", "motivo": motivo},
                actor=decidido_por,
            )

    def marcar_disponibilidade(
        self,
        release_id: str,
        disponibilidade: Disponibilidade,
        motivo: str,
        decidido_por: str,
        arquivos_removidos: dict[str, Any],
    ) -> None:
        """Grava a decisão e o evento juntos, mantendo o estado de publicação."""
        with self._engine.begin() as conn:
            status = _travar_release(conn, release_id)
            registro = _armazenamento(conn, release_id)
            papeis = registro.papeis if registro else []
            anterior = registro.disponibilidade if registro else "disponivel"
            if disponibilidade == "retirado" and papeis:
                msg = f"release {release_id} ainda tem papéis: {', '.join(papeis)}"
                raise PublicationError(msg)
            conn.execute(
                text(
                    """
                    INSERT INTO publication.release_storage
                        (release_id, disponibilidade, motivo, decidido_por, arquivos_removidos)
                    VALUES (:id, :disponibilidade, :motivo, :por, CAST(:arquivos AS jsonb))
                    ON CONFLICT (release_id) DO UPDATE SET
                        disponibilidade = EXCLUDED.disponibilidade, motivo = EXCLUDED.motivo,
                        decidido_por = EXCLUDED.decidido_por, decidido_em = EXCLUDED.decidido_em,
                        arquivos_removidos = EXCLUDED.arquivos_removidos
                    """
                ),
                {
                    "id": release_id,
                    "disponibilidade": disponibilidade,
                    "motivo": motivo,
                    "por": decidido_por,
                    "arquivos": json.dumps(arquivos_removidos),
                },
            )
            self._event(
                conn,
                release_id,
                status,
                status,
                {
                    "papeis": papeis,
                    "disponibilidade_anterior": anterior,
                    "disponibilidade": disponibilidade,
                    "motivo": motivo,
                    "arquivos_removidos": arquivos_removidos,
                },
                actor=decidido_por,
            )

    # ------------------------------------------------------------- escrita

    def _event(
        self,
        conn: Connection,
        release_id: str,
        from_status: str | None,
        to_status: str,
        detail: dict[str, Any] | None = None,
        *,
        actor: str | None = None,
    ) -> None:
        conn.execute(
            text(
                "INSERT INTO publication.release_event "
                "(release_id, from_status, to_status, actor, detail) "
                "VALUES (:id, :f, :t, :a, CAST(:d AS jsonb))"
            ),
            {
                "id": release_id,
                "f": from_status,
                "t": to_status,
                "a": self._actor if actor is None else actor,
                "d": json.dumps(detail or {}),
            },
        )

    def create_draft(self, scope: str, code_version: str, tables: Sequence[TableVersion]) -> str:
        """Cria um release em ``draft`` com as versões informadas."""
        if not tables:
            msg = "release exige ao menos uma tabela"
            raise PublicationError(msg)
        ids = [t.table_id for t in tables]
        if len(set(ids)) != len(ids):
            msg = f"table_id repetido no release: {ids}"
            raise PublicationError(msg)
        release_id = str(uuid.uuid4())
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO publication.release (release_id, scope, code_version, created_by) "
                    "VALUES (:id, :scope, :cv, :by)"
                ),
                {"id": release_id, "scope": scope, "cv": code_version, "by": self._actor},
            )
            conn.execute(
                text(
                    "INSERT INTO publication.release_table (release_id, table_id, storage_uri, "
                    "delta_version, contract_version, quality_status) "
                    "VALUES (:id, :tid, :uri, :v, :cv, :q)"
                ),
                [
                    {
                        "id": release_id,
                        "tid": t.table_id,
                        "uri": t.storage_uri,
                        "v": t.delta_version,
                        "cv": t.contract_version,
                        "q": t.quality_status,
                    }
                    for t in tables
                ],
            )
            self._event(conn, release_id, None, "draft")
        return release_id

    def _problems(self, release: Release) -> list[str]:
        problems = [
            f"{t.table_id}: qualidade {t.quality_status}"
            for t in release.tables.values()
            if t.quality_status != "passed"
        ]
        problems.extend(
            f"{t.table_id}: versão {t.delta_version} indisponível em {t.storage_uri}"
            for t in release.tables.values()
            if not self._verifier.has_version(t.storage_uri, t.delta_version)
        )
        return problems

    def _fail(self, release_id: str, from_status: str, reason: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE publication.release SET status = 'failed', failure_reason = :r "
                    "WHERE release_id = :id AND status = :f"
                ),
                {"id": release_id, "r": reason[:4000], "f": from_status},
            )
            self._event(conn, release_id, from_status, "failed", {"reason": reason[:4000]})

    def validate(self, release_id: str) -> Release:
        """``draft`` → ``validated`` (manifesto congelado) ou ``failed``."""
        release = self.get(release_id)
        if release.status != "draft":
            msg = f"apenas releases em draft podem ser validados (atual: {release.status})"
            raise PublicationError(msg)
        problems = self._problems(release)
        if problems:
            reason = "; ".join(problems)
            self._fail(release_id, "draft", reason)
            msg = f"validação falhou: {reason}"
            raise PublicationError(msg)
        manifest = {
            "release_id": release.release_id,
            "scope": release.scope,
            "code_version": release.code_version,
            "tables": [
                {
                    "table_id": t.table_id,
                    "storage_uri": t.storage_uri,
                    "delta_version": t.delta_version,
                    "contract_version": t.contract_version,
                    "quality_status": t.quality_status,
                }
                for t in release.tables.values()
            ],
        }
        with self._engine.begin() as conn:
            updated = conn.execute(
                text(
                    "UPDATE publication.release SET status = 'validated', validated_at = now(), "
                    "manifest = CAST(:m AS jsonb) WHERE release_id = :id AND status = 'draft'"
                ),
                {"id": release_id, "m": json.dumps(manifest)},
            ).rowcount
            if updated != 1:  # pragma: no cover - corrida entre validadores
                msg = "release alterado concorrentemente durante a validação"
                raise PublicationError(msg)
            self._event(conn, release_id, "draft", "validated")
        return self.get(release_id)

    def activate(self, release_id: str) -> Release:
        """``validated`` → ``active`` atomicamente. O anterior vira ``superseded``."""
        try:
            with self._engine.begin() as conn:
                row = conn.execute(
                    text(
                        "SELECT scope, status FROM publication.release "
                        "WHERE release_id = :id FOR UPDATE"
                    ),
                    {"id": release_id},
                ).first()
                if row is None:
                    msg = f"release inexistente: {release_id}"
                    raise PublicationError(msg)
                scope, status = row
                if status != "validated":
                    msg = f"apenas releases validados podem ser ativados (atual: {status})"
                    raise PublicationError(msg)
                # Serializa ativações concorrentes do mesmo escopo.
                conn.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                    {"k": f"odb.publication:{scope}"},
                )
                previous = conn.execute(
                    text(
                        "UPDATE publication.release SET status = 'superseded', "
                        "superseded_at = now() WHERE scope = :s AND status = 'active' "
                        "RETURNING release_id::text"
                    ),
                    {"s": scope},
                ).scalar()
                conn.execute(
                    text(
                        "UPDATE publication.release SET status = 'active', activated_at = now() "
                        "WHERE release_id = :id"
                    ),
                    {"id": release_id},
                )
                # Confirmação final dentro da transação: as versões ainda existem no log Delta?
                release = self._load(conn, "WHERE release_id = :id", {"id": release_id})
                assert release is not None  # noqa: S101 - travado acima
                problems = self._problems(release)
                if problems:
                    msg = "ativação abortada: " + "; ".join(problems)
                    raise PublicationError(msg)
                if previous is not None:
                    self._event(conn, previous, "active", "superseded", {"by": release_id})
                self._event(conn, release_id, "validated", "active", {"previous": previous})
        except PublicationError as exc:
            if "ativação abortada" in str(exc):
                self._fail(release_id, "validated", str(exc))
            raise
        except Exception as exc:
            self._fail(release_id, "validated", f"{type(exc).__name__}: {exc}")
            raise
        return self.get(release_id)

    def rollback(self, release_id: str, reason: str) -> Release:
        """Volta um release ``superseded`` a ``active``; o ativo vira ``superseded``.

        Mesma transação, trava de escopo e conferência das versões da ativação. Se as
        versões fixadas já não existirem na Gold, nada muda e o release segue
        ``superseded`` (não vira ``failed``: ele foi válido e pode voltar a ser lido
        depois de restaurar os arquivos).
        """
        if not reason.strip():
            msg = "informe o motivo do rollback"
            raise PublicationError(msg)
        with self._engine.begin() as conn:
            row = conn.execute(
                text(
                    "SELECT scope, status FROM publication.release "
                    "WHERE release_id = :id FOR UPDATE"
                ),
                {"id": release_id},
            ).first()
            if row is None:
                msg = f"release inexistente: {release_id}"
                raise PublicationError(msg)
            scope, status = row
            if status != "superseded":
                msg = f"rollback só volta a releases substituídos (atual: {status})"
                raise PublicationError(msg)
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                {"k": f"odb.publication:{scope}"},
            )
            release = self._load(conn, "WHERE release_id = :id", {"id": release_id})
            assert release is not None  # noqa: S101 - travado acima
            problems = self._problems(release)
            if problems:
                msg = "rollback abortado: " + "; ".join(problems)
                raise PublicationError(msg)
            previous = conn.execute(
                text(
                    "UPDATE publication.release SET status = 'superseded', "
                    "superseded_at = now() WHERE scope = :s AND status = 'active' "
                    "RETURNING release_id::text"
                ),
                {"s": scope},
            ).scalar()
            conn.execute(
                text(
                    "UPDATE publication.release SET status = 'active', activated_at = now(), "
                    "superseded_at = NULL WHERE release_id = :id"
                ),
                {"id": release_id},
            )
            if previous is not None:
                self._event(
                    conn, previous, "active", "superseded", {"by": release_id, "rollback": reason}
                )
            self._event(
                conn, release_id, "superseded", "active", {"previous": previous, "rollback": reason}
            )
        return self.get(release_id)
