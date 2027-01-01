"""Registro das capturas em lote do inventário B0 da Bronze (ADR-0070, §2.2)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import Connection, Engine, text

from odb_ingestion.bronze_promocao import PromocaoParticao

type Linha = dict[str, Any]
type Mapeamentos = list[tuple[PurePosixPath, PurePosixPath]]
_SHA = re.compile(r"[0-9a-f]{64}")


class RegistroInvalidoError(ValueError):
    """O inventário não permite um registro consistente das capturas."""


def registrar_promocao(conexao_ou_engine: Connection | Engine, promocao: PromocaoParticao) -> None:
    """Atualiza apenas o blob existente. Com Engine, confirma uma transação por partição."""
    if isinstance(conexao_ou_engine, Engine):
        with conexao_ou_engine.begin() as conn:
            registrar_promocao(conn, promocao)
        return
    parametros = {
        "sha": promocao.sha256,
        "armazenado": promocao.stored_sha256,
        "tamanho": promocao.stored_bytes,
        "uri": (promocao.destino / "values.json.gz").as_uri(),
        "instante": promocao.verificado_em,
    }
    resultado = conexao_ou_engine.execute(
        text(
            "UPDATE operations.bronze_blob SET stored_as = 'gzip', "
            "stored_sha256 = :armazenado, stored_bytes = :tamanho, "
            "locator_primary = :uri, verified_at = :instante "
            "WHERE sha256 = :sha AND (stored_as = 'original' OR stored_sha256 = :armazenado) "
            "RETURNING sha256"
        ),
        parametros,
    )
    if resultado.scalar_one_or_none() is None:
        raise RegistroInvalidoError(
            f"Blob ausente ou SHA-256 do gzip divergente no catálogo para {promocao.sha256}"
        )


def _mapeamentos(localizadores: Iterable[str]) -> Mapeamentos:
    """Prioriza o prefixo mais específico sem consultar os caminhos da máquina de origem."""
    regras: dict[PurePosixPath, PurePosixPath] = {}
    for regra in localizadores:
        origem, _, destino = regra.partition("=")
        prefixo, substituto = PurePosixPath(origem), PurePosixPath(destino)
        if (
            not prefixo.is_absolute()
            or not destino
            or substituto.is_absolute()
            or ".." in prefixo.parts
            or ".." in substituto.parts
        ):
            raise RegistroInvalidoError(f"--localizador inválido: {regra} (use /logs=data/logs)")
        if regras.setdefault(prefixo, substituto) != substituto:
            raise RegistroInvalidoError(f"Substitutos divergentes para {prefixo}")
    return sorted(regras.items(), key=lambda par: len(par[0].parts), reverse=True)


def _mapear(caminho: str, regras: Mapeamentos) -> str:
    valor = PurePosixPath(caminho)
    for prefixo, substituto in regras:
        if valor.is_relative_to(prefixo) and ".." not in valor.parts:
            return str(substituto / valor.relative_to(prefixo))
    raise RegistroInvalidoError(f"Caminho sem mapeamento válido em --localizador: {caminho}")


def _gerado_em(inventario: Path) -> datetime:
    try:
        resumo = json.loads((inventario / "resumo.json").read_text(encoding="utf-8"))
        instante = datetime.fromisoformat(resumo["gerado_em"])
    except (KeyError, TypeError, ValueError) as exc:
        raise RegistroInvalidoError("gerado_em ausente ou inválido em resumo.json") from exc
    if instante.tzinfo is None:
        raise RegistroInvalidoError("gerado_em sem fuso em resumo.json")
    return instante


def _tamanho_valido(valor: object) -> bool:
    return isinstance(valor, int) and not isinstance(valor, bool) and valor >= 0


@dataclass
class _Registros:
    gerado_em: datetime
    blobs: dict[str, Linha] = field(default_factory=dict)
    capturas: dict[tuple[str, str], Linha] = field(default_factory=dict)

    def incluir(self, linha: Linha, regras: Mapeamentos) -> None:
        if linha["lote"] is None:
            return
        if linha.get("sha_conferido") is not True:
            raise RegistroInvalidoError("SHA não conferido. Refaça o inventário com --conferir-sha")
        sha = linha["sha256"]
        if not _SHA.fullmatch(sha):
            raise RegistroInvalidoError("SHA-256 inválido")
        lote = _mapear(linha["lote"], regras)
        chave = linha["capture_key"]
        if not isinstance(linha["origem"], dict) or not isinstance(linha["recibos"], list):
            raise RegistroInvalidoError("Origem ou recibos inválidos")
        recibos = sorted(_mapear(recibo, regras) for recibo in linha["recibos"])
        captura = self.capturas.setdefault(
            (lote, chave),
            {
                "lote": lote,
                "capture_key": chave,
                "sha256": sha,
                "source_id": linha["source_id"],
                "dataset_id": linha["dataset_id"],
                "origem": json.dumps(linha["origem"], ensure_ascii=False),
                "recibos": json.dumps(recibos, ensure_ascii=False),
            },
        )
        if captura["sha256"] != sha:
            raise RegistroInvalidoError(f"SHA divergente para a captura {lote}, {chave}")
        # A mesma partição copiada para outra pasta do lote soma os recibos da cópia:
        # recibo nunca sai do registro (ADR-0070 §2.1).
        anteriores = json.loads(captura["recibos"])
        if not set(recibos) <= set(anteriores):
            captura["recibos"] = json.dumps(sorted({*anteriores, *recibos}), ensure_ascii=False)
        self._agrupar_blob(linha, regras)

    def _agrupar_blob(self, linha: Linha, regras: Mapeamentos) -> None:
        sha, tamanho = linha["sha256"], linha["size_bytes"]
        formato = linha["stored_as"]
        if not _tamanho_valido(tamanho) or formato not in ("original", "gzip"):
            raise RegistroInvalidoError(f"Tamanho ou formato inválido para {sha}")
        if formato == "gzip" and (
            not _SHA.fullmatch(linha["stored_sha256"]) or not _tamanho_valido(linha["stored_bytes"])
        ):
            raise RegistroInvalidoError(f"Metadados de gzip inválidos para {sha}")
        primario = _mapear(linha["locator_primary"], regras)
        backup = linha.get("locator_backup")
        if backup is not None:
            backup = _mapear(backup, regras)
        anterior = self.blobs.get(sha)
        if anterior is not None:
            if anterior["size_bytes"] != tamanho:
                raise RegistroInvalidoError(f"Tamanho divergente para o SHA {sha}")
            if anterior["locator_primary"] <= primario:
                if anterior["locator_backup"] is None:
                    anterior["locator_backup"] = backup
                return
            backup = backup or anterior["locator_backup"]
        self.blobs[sha] = {
            "sha256": sha,
            "size_bytes": tamanho,
            "stored_as": formato,
            "stored_sha256": linha["stored_sha256"] if formato == "gzip" else None,
            "stored_bytes": linha["stored_bytes"] if formato == "gzip" else None,
            "locator_primary": primario,
            "locator_backup": backup,
            "verified_at": self.gerado_em,
        }


def _ler_inventario(inventario: Path, localizadores: Iterable[str]) -> _Registros:
    regras = _mapeamentos(localizadores)
    registros = _Registros(_gerado_em(inventario))
    with (inventario / "artefatos.jsonl").open(encoding="utf-8") as arquivo:
        for numero, linha in enumerate(arquivo, 1):
            try:
                registros.incluir(json.loads(linha), regras)
            except (KeyError, TypeError, ValueError) as exc:
                raise RegistroInvalidoError(f"artefatos.jsonl, linha {numero}: {exc}") from exc
    return registros


def _registrar_blobs(conn: Connection, blobs: dict[str, Linha]) -> int:
    consulta = text(
        "SELECT sha256, size_bytes FROM operations.bronze_blob "
        "WHERE sha256 = ANY(CAST(:shas AS char(64)[]))"
    )
    novos = blobs.copy()
    for sha, tamanho in conn.execute(consulta, {"shas": list(blobs)}):
        if novos.pop(sha)["size_bytes"] != tamanho:
            raise RegistroInvalidoError(f"Tamanho divergente no catálogo para o SHA {sha}")
    if novos:
        conn.execute(
            text(
                "INSERT INTO operations.bronze_blob "
                "(sha256, size_bytes, stored_as, stored_sha256, stored_bytes, "
                "locator_primary, locator_backup, verified_at) "
                "VALUES (:sha256, :size_bytes, :stored_as, :stored_sha256, :stored_bytes, "
                ":locator_primary, :locator_backup, :verified_at)"
            ),
            list(novos.values()),
        )
    return len(novos)


def _registrar_capturas(conn: Connection, capturas: dict[tuple[str, str], Linha]) -> int:
    consulta = text(
        "SELECT lote, capture_key, sha256 FROM operations.bronze_capture "
        "JOIN unnest(CAST(:lotes AS text[]), CAST(:chaves AS text[])) "
        "AS entrada(lote, capture_key) USING (lote, capture_key)"
    )
    pares = {"lotes": [p[0] for p in capturas], "chaves": [p[1] for p in capturas]}
    novas = capturas.copy()
    for lote, chave, sha in conn.execute(consulta, pares):
        if novas.pop((lote, chave))["sha256"] != sha:
            raise RegistroInvalidoError(f"SHA divergente no catálogo para {lote}, {chave}")
    if novas:
        conn.execute(
            text(
                "INSERT INTO operations.bronze_capture "
                "(source_id, dataset_id, capture_key, lote, sha256, origem, recibos) "
                "VALUES (:source_id, :dataset_id, :capture_key, :lote, :sha256, "
                "CAST(:origem AS jsonb), CAST(:recibos AS jsonb))"
            ),
            list(novas.values()),
        )
    return len(novas)


def registrar(
    engine: Engine, *, inventario: Path, localizadores: Iterable[str], executar: bool = False
) -> dict[str, int | bool]:
    """Ensaia ou grava o B0 numa transação. Conta os bytes originais uma vez por SHA."""
    registros = _ler_inventario(inventario, localizadores)
    with engine.begin() as conn:
        # Serializa registros concorrentes entre a consulta das chaves e as inserções.
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended('odb.bronze_registro', 0))")
        )
        novos = _registrar_blobs(conn, registros.blobs)
        novas = _registrar_capturas(conn, registros.capturas)
        if not executar:
            conn.rollback()
    return {
        "executado": executar,
        "blobs_novos": novos,
        "blobs_existentes": len(registros.blobs) - novos,
        "capturas_novas": novas,
        "capturas_existentes": len(registros.capturas) - novas,
        "bytes": sum(blob["size_bytes"] for blob in registros.blobs.values()),
        "lotes": len({lote for lote, _ in registros.capturas}),
    }
