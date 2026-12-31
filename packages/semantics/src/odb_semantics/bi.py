"""Contratos de BI preparados pela Fábrica e consumidos pela Vitrine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from pydantic import TypeAdapter

Grao = Literal["mes", "trimestre", "semestre", "ano"]

Agregacao = Literal["sum", "mean", "last", "compound"]

Regra = Literal["sum", "last"]

TipoValor = Literal["Int64", "Float64"]

Classe = Literal[
    "soma_confere",
    "soma_diverge",
    "nao_somavel",
    "sem_municipio",
]

Nivel = Literal["uf", "regiao", "brasil"]

BI_SCHEMA: Final = "odb-bi/1"
BI_FILE: Final = "bi.json.gz"


def regra_temporal(time_aggregation: Agregacao | None) -> Regra:
    """Somente fluxos declarados permitem somar períodos."""
    return "sum" if time_aggregation == "sum" else "last"


@dataclass(frozen=True, slots=True)
class ConferenciaNivel:
    """Resumo da conferência de um indicador em um nível territorial."""

    linhas_comparadas: int
    linhas_iguais: int
    diferenca_liquida: str
    diferenca_absoluta: str
    oficiais_indisponiveis_com_valor_municipal: int
    linhas_municipais_incompletas: int


@dataclass(frozen=True, slots=True)
class ConferenciaIndicador:
    """Classificação do indicador no release."""

    classe: Classe | None
    niveis: dict[Nivel, ConferenciaNivel]


@dataclass(frozen=True, slots=True)
class BiDimensao:
    """Classificação exposta no arquivo plano."""

    classification_id: str
    label: str
    partition_id: str
    total_category_key: str | None
    categories: dict[str, int]
    explorable_categories: dict[str, int]
    parent_category_key: dict[str, str]
    levels: tuple[str, ...]
    sum_categories: bool
    total_published: bool


@dataclass(frozen=True, slots=True)
class BiKpiMetadata:
    """Metadados de um KPI nativo, sem observações individuais."""

    indicator_id: str
    additivity: Literal["additive", "non_additive"]
    time_aggregation: Agregacao | None
    regra_temporal: Regra
    time_grains: tuple[Grao, ...]
    levels: tuple[str, ...]
    periods_by_level: dict[str, tuple[str, ...]]
    dimensions: tuple[BiDimensao, ...]
    exclusive_dimensions: bool
    crossed: tuple[tuple[str, ...], ...]
    crossed_levels: tuple[str, ...]
    corrections: tuple[str, ...]
    tipo_valor: TipoValor
    serie_classification_id: str | None


@dataclass(frozen=True, slots=True)
class ArquivoBi:
    """Documento JSON armazenado em bi.json.gz."""

    schema: Literal["odb-bi/1"]
    release_id: str
    kpis: dict[str, BiKpiMetadata]
    familias: bool
    conferencia_municipios: dict[str, ConferenciaIndicador]


ARQUIVO_BI = TypeAdapter(ArquivoBi)


@dataclass(frozen=True, slots=True)
class FlatRequest:
    """Pedido público de um arquivo plano, sem credenciais."""

    kpi_id: str
    level: str
    within: str | None = None
    periods: tuple[str, ...] = ()
    dimensions: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    grain: Grao | None = None
    correction: str | None = None


@dataclass(frozen=True, slots=True)
class RecorteBi:
    """Pedido público e sua resolução no indicador efetivo do release."""

    release_id: str
    publico: FlatRequest
    nativo: FlatRequest
    metadata: BiKpiMetadata
    conferencia: ConferenciaIndicador | None


def _validar_dimensao(dim: BiDimensao) -> None:
    """Confere a seleção e os elos da hierarquia usados nos filtros."""
    chaves = dim.categories.keys() | dim.explorable_categories.keys()
    if dim.total_category_key in chaves or dim.categories.keys() & dim.explorable_categories.keys():
        raise ValueError("Total ou categoria repetida na seleção de BI")
    prefixo = dim.classification_id + ":"
    if dim.total_category_key is not None:
        chaves.add(dim.total_category_key)
    chaves.update(dim.parent_category_key)
    chaves.update(dim.parent_category_key.values())
    if any(not chave.startswith(prefixo) for chave in chaves):
        raise ValueError("Categoria de outra classificação no catálogo de BI")
    visitadas: set[str] = set()
    for origem in dim.parent_category_key:
        chave = origem
        caminho: set[str] = set()
        while chave in dim.parent_category_key and chave not in visitadas:
            if chave in caminho:
                raise ValueError("Ciclo na hierarquia de categorias de BI")
            caminho.add(chave)
            chave = dim.parent_category_key[chave]
        visitadas.update(caminho)


def _validar_cobertura(kpi: BiKpiMetadata) -> None:
    """Evita que recortes válidos dependam de níveis ou períodos malformados."""
    from odb_semantics.geography import LEVELS_BY_ID  # noqa: PLC0415
    from odb_semantics.periods import GRAINS, parse_period  # noqa: PLC0415

    niveis = set(kpi.levels)
    if (
        not niveis
        or not niveis <= LEVELS_BY_ID.keys()
        or len(niveis) != len(kpi.levels)
        or niveis != kpi.periods_by_level.keys()
    ):
        raise ValueError("Níveis e períodos divergentes no catálogo de BI")
    if not kpi.time_grains or tuple(g for g in GRAINS if g in kpi.time_grains) != kpi.time_grains:
        raise ValueError("Grãos temporais inválidos no catálogo de BI")
    periodos = {p for codigos in kpi.periods_by_level.values() for p in codigos}
    if any(parse_period(p).grain != kpi.time_grains[0] for p in periodos):
        raise ValueError("Período incompatível com o grão publicado no catálogo de BI")


def _validar_kpi(kpi: BiKpiMetadata) -> None:
    """Confere as relações entre os campos que o esquema isolado não expressa."""
    if not kpi.indicator_id or kpi.regra_temporal != regra_temporal(kpi.time_aggregation):
        raise ValueError("Indicador ou regra temporal inválida no catálogo de BI")
    _validar_cobertura(kpi)
    dimensoes = {dim.classification_id for dim in kpi.dimensions}
    if len(dimensoes) != len(kpi.dimensions) or any(
        not dimensoes.issuperset(grupo) for grupo in kpi.crossed
    ):
        raise ValueError("Dimensões ou cruzamentos inválidos no catálogo de BI")
    for dim in kpi.dimensions:
        _validar_dimensao(dim)


def decodificar_bi(dados: bytes) -> ArquivoBi:
    """Valida o gzip, o esquema versionado e os invariantes do documento."""
    import gzip  # noqa: PLC0415

    arquivo = ARQUIVO_BI.validate_json(gzip.decompress(dados), strict=True, extra="forbid")
    if not arquivo.release_id:
        raise ValueError("Release ausente no catálogo de BI")
    for kpi in arquivo.kpis.values():
        _validar_kpi(kpi)
    for resultado in arquivo.conferencia_municipios.values():
        for nivel in resultado.niveis.values():
            if (
                not 0 <= nivel.linhas_iguais <= nivel.linhas_comparadas
                or nivel.linhas_municipais_incompletas < 0
                or nivel.oficiais_indisponiveis_com_valor_municipal < 0
            ):
                raise ValueError("Contadores inválidos na conferência municipal de BI")
    return arquivo


def conferir_bi(dados: bytes, sha256: str, release_id: str) -> ArquivoBi:
    """Confere os bytes compactados antes de abrir o catálogo do release solicitado."""
    import hashlib  # noqa: PLC0415

    if hashlib.sha256(dados).hexdigest() != sha256.strip():
        raise ValueError("SHA-256 divergente no catálogo de BI")
    arquivo = decodificar_bi(dados)
    if arquivo.release_id != release_id:
        raise ValueError("Catálogo de BI de outro release")
    return arquivo
