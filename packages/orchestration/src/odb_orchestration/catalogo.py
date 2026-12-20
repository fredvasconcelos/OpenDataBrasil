"""Importação dos metadados de uma remessa no catálogo da integração (E7, ADR-0061).

O catálogo da remessa exporta só metadados autorizados (datasets, indicadores, linhagem
e releases) como ``INSERT ... ON CONFLICT DO NOTHING``, sem sequências; as checagens de
qualidade vão por CSV, sem os ids locais, e ganham ids novos no destino. Tudo entra numa
única transação, e os releases ativos de todos os escopos têm de ficar iguais.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import psycopg
from sqlalchemy import text
from sqlalchemy.engine import Engine

from odb_orchestration.model import ContratoError

PROIBIDOS_NO_SQL = (b"SEQUENCE SET", b"pg_catalog.setval")
# O pg_dump 17 recente cerca o script com \restrict/\unrestrict, que só o psql entende.
RESTRICAO = re.compile(rb"^\\(?:un)?restrict [A-Za-z0-9]+\n", re.MULTILINE)
META_PSQL = re.compile(rb"^\\", re.MULTILINE)
SQL_ATIVOS = (
    "SELECT coalesce(json_agg(json_build_object('scope', scope, 'release_id', release_id, "
    "'status', status) ORDER BY scope), '[]'::json) FROM publication.release "
    "WHERE status = 'active'"
)


@dataclass(frozen=True)
class CargaChecagens:
    """CSV de checagens de qualidade (com cabeçalho) e a tabela de destino."""

    tabela: str
    chave: str
    colunas: str
    csv: Path


# Mesmas tabelas, chaves e colunas da importação das remessas desde a 002.
CHECAGENS_PADRAO = (
    (
        "gold_check_result",
        "build_id,check_id",
        "build_id,scope,check_id,status,message,observed,expected,details,created_at",
        "gold-checks-sem-id.csv",
    ),
    (
        "check_result",
        "run_id,check_id",
        "run_id,dataset_id,check_id,status,message,observed,expected,details,created_at",
        "silver-checks-sem-id.csv",
    ),
)


def checagens_padrao(pasta: Path) -> list[CargaChecagens]:
    """As duas cargas de checagens a partir da pasta de metadados da remessa."""
    return [CargaChecagens(t, k, c, pasta / arquivo) for t, k, c, arquivo in CHECAGENS_PADRAO]


def ativos(engine: Engine) -> list[dict[str, Any]]:
    """Releases ativos por escopo."""
    with engine.connect() as conn:
        valor = conn.execute(text(SQL_ATIVOS)).scalar_one()
    return list(valor if isinstance(valor, list) else json.loads(valor))


def importar_metadados(
    engine: Engine, sql_dados: Path, checagens: Sequence[CargaChecagens]
) -> dict[str, Any]:
    """Carrega metadados e checagens numa transação; recusa se um ativo mudar."""
    sql = sql_dados.read_bytes()
    for proibido in PROIBIDOS_NO_SQL:
        if proibido in sql:
            msg = f"{sql_dados.name} contém {proibido.decode()}; identidades não se transportam"
            raise ContratoError(msg)
    sql = RESTRICAO.sub(b"", sql)
    if META_PSQL.search(sql):
        msg = f"{sql_dados.name} tem metacomando do psql além de \\restrict; não executar"
        raise ContratoError(msg)
    antes = ativos(engine)
    inseridas: dict[str, int] = {}
    bruto = engine.raw_connection()
    conexao = cast("psycopg.Connection[Any]", bruto.driver_connection)
    try:
        with conexao.cursor() as cur:
            # Sem parâmetros: o driver aceita o script inteiro do pg_dump de uma vez.
            cur.execute(sql.decode("utf-8"))
            for carga in checagens:
                estagio = f"estagio_{carga.tabela}"
                cur.execute(
                    f"CREATE TEMP TABLE {estagio} AS SELECT {carga.colunas} "  # noqa: S608
                    f"FROM quality.{carga.tabela} WITH NO DATA"
                )
                with cur.copy(f"COPY {estagio} FROM STDIN WITH (FORMAT CSV, HEADER true)") as copia:
                    copia.write(carga.csv.read_bytes())
                cur.execute(
                    f"INSERT INTO quality.{carga.tabela} ({carga.colunas}) "  # noqa: S608
                    f"SELECT {carga.colunas} FROM {estagio} ON CONFLICT ({carga.chave}) DO NOTHING"
                )
                inseridas[carga.tabela] = cur.rowcount
        with conexao.cursor() as cur:
            cur.execute(SQL_ATIVOS)
            linha = cur.fetchone()
            depois = linha[0] if linha else []
        if depois != antes:
            conexao.rollback()
            msg = f"releases ativos mudariam na importação: {antes} → {depois}"
            raise ContratoError(msg)
        conexao.commit()
    except BaseException:
        conexao.rollback()
        raise
    finally:
        # O script do pg_dump zera o search_path da sessão: a conexão não volta ao pool.
        bruto.invalidate()
    return {"ativos_antes": antes, "ativos_depois": depois, "checagens_inseridas": inseridas}
