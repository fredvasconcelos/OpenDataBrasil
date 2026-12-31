"""Monta na Fábrica os metadados de BI de um release, sem republicá-lo."""

from __future__ import annotations

import gzip
import hashlib
import json
from collections.abc import Mapping
from importlib import import_module
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import polars as pl

from odb_catalog.publication import Release, TableVersion
from odb_semantics.bi import (
    ARQUIVO_BI,
    BI_FILE,
    BI_SCHEMA,
    ArquivoBi,
    BiDimensao,
    BiKpiMetadata,
    ConferenciaIndicador,
    TipoValor,
    conferir_bi,
    regra_temporal,
)
from odb_semantics.portal import DimensionConfig, KpiConfig, PortalConfig, release_problems


def _ler(tabela: TableVersion) -> pl.LazyFrame:
    return pl.scan_delta(tabela.storage_uri, version=tabela.delta_version)


def _tipos(tabela: TableVersion) -> dict[str, TipoValor]:
    """A ida e volta pelo Int64 detecta frações e estouro sem converter Decimal em float."""
    observacoes = _ler(tabela)
    valor = pl.col("value")
    tipo = observacoes.collect_schema()["value"]
    inteiro = valor.cast(pl.Int64, strict=False).cast(tipo)
    resumo = (
        observacoes.filter(valor.is_not_null())
        .group_by("indicator_id")
        .agg((valor == inteiro).fill_null(False).all().alias("integral"))
        .collect(engine="streaming")
    )
    return {i: "Int64" if integral else "Float64" for i, integral in resumo.iter_rows()}


def _periodos(tabela: TableVersion) -> dict[str, dict[str, list[str]]]:
    """Completa índices antigos sem períodos por nível, sempre na versão do release."""
    linhas = (
        _ler(tabela)
        .select("indicator_id", "level_id", "period")
        .unique()
        .collect(engine="streaming")
        .sort("period")
    )
    periodos: dict[str, dict[str, list[str]]] = {}
    for indicador, nivel, periodo in linhas.iter_rows():
        periodos.setdefault(indicador, {}).setdefault(nivel, []).append(periodo)
    return periodos


def _registro(caminho: Path, release_id: str, esquema: str | None = None) -> dict[str, Any]:
    dados = caminho.read_bytes()
    soma = caminho.with_name(caminho.name + ".sha256")
    if soma.exists() and soma.read_text().split()[:1] != [hashlib.sha256(dados).hexdigest()]:
        raise ValueError(f"SHA-256 divergente em {caminho.name}")
    registro: dict[str, Any] = json.loads(
        gzip.decompress(dados) if caminho.suffix == ".gz" else dados
    )
    if registro.get("release_id" if esquema else "release") != release_id or (
        esquema and registro.get("schema") != esquema
    ):
        raise ValueError(f"{caminho.name} de outro release ou formato")
    return registro


def _series(pasta: Path, release_id: str) -> dict[str, str]:
    caminho = pasta / "series-unificadas.json"
    if not caminho.exists():
        return {}
    registro = _registro(caminho, release_id, "odb-series-release/1")
    return {
        f"{serie['id']}_{medida['id']}": serie["classificacao_id"]
        for serie in registro["series"]
        for medida in serie["medidas"]
    }


def _familias(pasta: Path, release_id: str, kpis: dict[str, BiKpiMetadata]) -> bool:
    caminho = pasta / "familias.json"
    if not caminho.exists():
        return False
    familias = _registro(caminho, release_id)["familias"]
    for familia in familias:
        for registro in [familia, *familia.get("legacy_families", [])]:
            membros = {m["kpi_id"] for m in registro["members"]}
            if registro["base"]["kpi_id"] not in membros or not membros <= kpis.keys():
                raise ValueError("Família com membro ausente no catálogo de BI")
    return bool(familias)


def _niveis(
    dim: DimensionConfig, niveis: tuple[str, ...], cobertura: dict[str, Any]
) -> tuple[str, ...]:
    """Mesma restrição da ficha do portal para detalhes ausentes em níveis gravados."""
    if dim.levels:
        return dim.levels
    gravados = {nivel for t in cobertura.values() for nivel in t["levels"]}
    cobertos = {
        nivel
        for t in cobertura.values()
        for nivel in t["classifications"].get(dim.classification, ())
    }
    faltam = gravados - cobertos
    return tuple(n for n in niveis if n not in faltam) if cobertos and faltam else ()


def _dimensao(
    dim: DimensionConfig,
    categorias: list[dict[str, Any]],
    niveis: tuple[str, ...],
    observadas: set[str],
) -> BiDimensao:
    total = None
    particao: dict[str, int] = {}
    extras: dict[str, int] = {}
    pais: dict[str, str] = {}
    for categoria in categorias:
        chave = categoria["category_key"]
        if categoria["is_total"]:
            total = chave
            continue
        if categoria["partition_id"] == dim.partition and (
            not dim.category_ids or categoria["category_id"] in dim.category_ids
        ):
            particao[chave] = categoria["sort_order"]
        elif dim.native_categories and chave in observadas:
            extras[chave] = categoria["sort_order"]
        if pai := categoria["parent_category_key"]:
            pais[chave] = pai

    # Conservar os ancestrais intermediários mesmo quando não são selecionáveis.
    hierarquia: dict[str, str] = {}
    for origem in particao.keys() | extras.keys():
        chave = origem
        while chave in pais and chave not in hierarquia:
            hierarquia[chave] = pais[chave]
            chave = pais[chave]
    return BiDimensao(
        classification_id=dim.classification,
        label=dim.label,
        partition_id=dim.partition,
        total_category_key=total,
        categories=particao,
        explorable_categories=extras,
        parent_category_key=hierarquia,
        levels=niveis,
        sum_categories=dim.sum_categories,
        total_published=dim.total_published,
    )


def _ficha(
    kpi: KpiConfig,
    meta: dict[str, Any],
    indice: dict[str, Any],
    categorias: dict[str, list[dict[str, Any]]],
    *,
    tipo: TipoValor,
    serie: str | None,
) -> BiKpiMetadata:
    indicador = kpi.indicator
    niveis = tuple(meta["available_levels"])
    graos = tuple(meta["time_grains"] or ())
    observadas = indice["observed_categories"].get(indicador, {})
    cobertura = indice["coverage"][indicador]
    periodos = indice["periods_by_level"][indicador]
    return BiKpiMetadata(
        indicator_id=indicador,
        additivity=meta["additivity"],
        time_aggregation=meta["time_aggregation"],
        regra_temporal=regra_temporal(meta["time_aggregation"]),
        time_grains=graos[:1] if kpi.map_share is not None else graos,
        levels=niveis,
        periods_by_level={nivel: tuple(codigos) for nivel, codigos in periodos.items()},
        dimensions=tuple(
            _dimensao(
                dim,
                categorias[dim.classification],
                _niveis(dim, niveis, cobertura),
                set(observadas.get(dim.classification, ())),
            )
            for dim in kpi.dimensions
        ),
        exclusive_dimensions=kpi.exclusive_dimensions,
        crossed=kpi.crossed,
        crossed_levels=kpi.crossed_levels,
        corrections=tuple(c.id for c in kpi.corrections),
        tipo_valor=tipo,
        serie_classification_id=serie,
    )


def _montar(release: Release, portal: Path, pasta: Path) -> dict[str, BiKpiMetadata]:
    config = PortalConfig.model_validate_json(portal.read_bytes())
    if config.scope != release.scope:
        raise ValueError("O escopo do portal não corresponde ao release")
    indice = _registro(
        pasta / "indice-metadados.json.gz", release.release_id, "odb-indice-metadados/1"
    )
    series = _series(pasta, release.release_id)
    observacoes = release.tables["indicator_observation"]
    if indice.get("periods_by_level") is None:
        indice["periods_by_level"] = _periodos(observacoes)
    indicadores = {
        linha["indicator_id"]: linha
        for linha in _ler(release.tables["dim_indicator"]).collect().iter_rows(named=True)
    }
    categorias: dict[str, list[dict[str, Any]]] = {}
    particoes: dict[str, list[str]] = {}
    for linha in _ler(release.tables["dim_category"]).collect().iter_rows(named=True):
        cid = linha["classification_id"]
        categorias.setdefault(cid, []).append(linha)
        if (particao := linha["partition_id"]) and particao not in particoes.setdefault(cid, []):
            particoes[cid].append(particao)
    indisponiveis = release_problems(config, indicadores, particoes)
    tipos = _tipos(observacoes)
    return {
        kpi.id: _ficha(
            kpi,
            indicadores[kpi.indicator],
            indice,
            categorias,
            tipo=tipos.get(kpi.indicator, "Float64"),
            serie=series.get(kpi.indicator),
        )
        for kpi in config.kpis()
        if kpi.id not in indisponiveis
    }


def _gravar(caminho: Path, dados: bytes) -> None:
    with NamedTemporaryFile(dir=caminho.parent, delete_on_close=False) as temporario:
        temporario.write(dados)
        temporario.close()
        Path(temporario.name).replace(caminho)


def _publicar(arquivo: ArquivoBi, pasta: Path) -> ArquivoBi:
    texto = json.dumps(
        ARQUIVO_BI.dump_python(arquivo, mode="json"),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    dados = gzip.compress(texto.encode("utf-8"), mtime=0)
    soma = hashlib.sha256(dados).hexdigest() + "\n"
    if conferir_bi(dados, soma, arquivo.release_id) != arquivo:
        raise ValueError("Catálogo de BI diverge após serialização")
    pasta.mkdir(parents=True, exist_ok=True)
    caminho, hash_arquivo = pasta / BI_FILE, pasta / (BI_FILE + ".sha256")
    _gravar(caminho, dados)
    _gravar(hash_arquivo, soma.encode("ascii"))
    relido = conferir_bi(caminho.read_bytes(), hash_arquivo.read_text(), arquivo.release_id)
    if relido != arquivo:
        raise ValueError("Catálogo de BI relido diverge do calculado")
    return relido


def gerar_catalogo_bi(
    release: Release,
    *,
    portal: Path,
    catalogo: Path,
    destino: Path,
    conferencia: Mapping[str, ConferenciaIndicador] | None = None,
) -> ArquivoBi:
    """Produz, grava e relê o catálogo de BI de um release fixado."""
    pasta = catalogo / release.release_id
    kpis = _montar(release, portal, pasta)
    familias = _familias(pasta, release.release_id, kpis)
    if conferencia is None:
        modulo = import_module("odb_orchestration.conferencia_municipios")
        conferencia = modulo.conferir_soma_municipios(release.tables, indicadores=None)
    if not {kpi.indicator_id for kpi in kpis.values()} <= conferencia.keys():
        raise ValueError("Conferência municipal incompleta para os indicadores do catálogo")
    arquivo = ArquivoBi(BI_SCHEMA, release.release_id, kpis, familias, dict(conferencia))
    return _publicar(arquivo, destino / release.release_id)
