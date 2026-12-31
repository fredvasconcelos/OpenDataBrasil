"""Conferência da soma dos municípios contra os valores oficiais da Gold (ADR-0067).

Executa na Fábrica usando Polars em modo preguiçoso (``pl.scan_delta`` com versões
fixadas), projeção e filtros antecipados e aritmética exata com ``Decimal``.

A memória é limitada por blocos: os indicadores são lidos em lotes pequenos e, dentro
de cada lote, os períodos são agrupados até ``LINHAS_POR_BLOCO`` observações. O período
faz parte da chave da comparação e da chave primária da observação, então nenhum grupo
nem duplicata atravessa dois blocos e os contadores dos blocos somam exatamente.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, fields
from decimal import Decimal
from typing import Final

import polars as pl

from odb_catalog.publication import TableVersion
from odb_semantics.bi import Classe, ConferenciaIndicador, ConferenciaNivel, Nivel

STATUS_QUANTITATIVOS: Final[frozenset[str]] = frozenset({"valid", "true_zero", "rounded_zero"})
STATUS_DERIVADOS: Final[frozenset[str]] = frozenset({"derived_sum", "partial_sum"})
NIVEIS_CONFERENCIA: Final[tuple[Nivel, ...]] = ("uf", "regiao", "brasil")
TABELAS_NECESSARIAS: Final[tuple[str, ...]] = (
    "dim_indicator",
    "indicator_observation",
    "bridge_geography_ancestor",
    "dim_geography",
)
LOTE_PADRAO: Final = 1
LINHAS_POR_BLOCO: Final = 4_000_000
_COLUNAS_OBSERVACAO: Final[tuple[str, ...]] = (
    "indicator_id",
    "geography_key",
    "level_id",
    "period",
    "breakdown_key",
    "value",
    "value_status",
)
_CHAVE_OBSERVACAO: Final[tuple[str, ...]] = (
    "indicator_id",
    "geography_key",
    "period",
    "breakdown_key",
)
_FATIA_SOMA_DECIMAL: Final = 50_000
_ZERO: Final = Decimal(0)
_MSG_CHAVE_NULA: Final = "falha de integridade: coluna de chave nula em indicator_observation"


@dataclass(frozen=True, slots=True)
class ReconciliacaoNivel:
    """Contadores adicionais de diagnóstico para um nível territorial."""

    linhas_totais_candidatas: int
    linhas_municipais_totais: int
    comparadas_com_rounded_zero: int
    oficiais_derived_sum: int
    oficiais_partial_sum: int
    oficiais_derived_ou_partial_incompletas: int
    linhas_municipais_incompletas: int
    oficiais_indisponiveis_com_valor_municipal: int
    linhas_comparadas: int
    linhas_iguais: int
    diferenca_liquida: str
    diferenca_absoluta: str


@dataclass(frozen=True, slots=True)
class ResultadoDetalhadoIndicador:
    """Resumo público e diagnósticos detalhados de um indicador conferido."""

    conferencia: ConferenciaIndicador
    reconciliacao: dict[Nivel, ReconciliacaoNivel]
    breakdowns_distintos: int


@dataclass(frozen=True, slots=True)
class ProgressoIndicador:
    """Andamento informado quando a conferência de um indicador termina."""

    indicator_id: str
    posicao: int
    total: int
    linhas_lidas: int
    classe: Classe | None


@dataclass(frozen=True, slots=True)
class _InfoIndicador:
    indicator_id: str
    additivity: str
    available_levels: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _HierarquiaNivel:
    nivel: Nivel
    ponte: pl.LazyFrame
    esperados: pl.LazyFrame


@dataclass(frozen=True, slots=True)
class _AcumuladoNivel:
    linhas_comparadas: int = 0
    linhas_iguais: int = 0
    diferenca_liquida: Decimal = _ZERO
    diferenca_absoluta: Decimal = _ZERO
    oficiais_indisponiveis_com_valor_municipal: int = 0
    linhas_municipais_incompletas: int = 0
    linhas_totais_candidatas: int = 0
    linhas_municipais_totais: int = 0
    comparadas_com_rounded_zero: int = 0
    oficiais_derived_sum: int = 0
    oficiais_partial_sum: int = 0
    oficiais_derived_ou_partial_incompletas: int = 0

    def somar(self, outro: _AcumuladoNivel) -> _AcumuladoNivel:
        """Soma os contadores de dois blocos disjuntos."""
        return _AcumuladoNivel(
            **{
                campo.name: getattr(self, campo.name) + getattr(outro, campo.name)
                for campo in fields(self)
            }
        )


def decimal_exato(valor: Decimal) -> str:
    """Serializa ``Decimal`` sem notação científica, zeros supérfluos ou zero negativo."""
    if valor == _ZERO:
        return "0"
    texto = format(valor, "f")
    if "." in texto:
        return texto.rstrip("0").rstrip(".")
    return texto


def _ler_versao(tabela: TableVersion) -> pl.LazyFrame:
    return pl.scan_delta(tabela.storage_uri, version=tabela.delta_version)


def _exigir_tabelas(
    tabelas: Mapping[str, TableVersion],
    exigidas: Sequence[str],
) -> None:
    faltando = [nome for nome in exigidas if nome not in tabelas]
    if faltando:
        lista = ", ".join(faltando)
        msg = f"tabelas obrigatórias ausentes para conferência municipal: {lista}"
        raise ValueError(msg)


def _validar_tipo_valor(schema: pl.Schema) -> pl.DataType:
    if "value" not in schema:
        msg = "coluna obrigatória 'value' ausente em indicator_observation"
        raise ValueError(msg)
    dtype = schema["value"]
    if dtype.is_float():
        msg = f"tipo de ponto flutuante não permitido para conferência exata: {dtype}"
        raise ValueError(msg)
    if not (isinstance(dtype, pl.Decimal) or dtype.is_integer()):
        msg = f"tipo incompatível para a coluna 'value' na conferência municipal: {dtype}"
        raise ValueError(msg)
    return dtype


def _expr_valor_decimal(dtype: pl.DataType) -> pl.Expr:
    if isinstance(dtype, pl.Decimal):
        return pl.col("value")
    return pl.col("value").cast(pl.Decimal(38, 13))


def _carregar_indicadores(
    tabela: TableVersion,
    indicadores: Sequence[str] | None,
) -> list[_InfoIndicador]:
    lf = _ler_versao(tabela).select("indicator_id", "additivity", "available_levels")
    filtro_unico: list[str] | None = None
    if indicadores is not None:
        filtro_unico = list(dict.fromkeys(indicadores))
        if not filtro_unico:
            return []
        lf = lf.filter(pl.col("indicator_id").is_in(filtro_unico))

    df = lf.collect(engine="streaming")
    if df.get_column("indicator_id").null_count() > 0:
        msg = "falha de integridade: indicator_id nulo em dim_indicator"
        raise ValueError(msg)

    duplicados = df.filter(pl.col("indicator_id").is_duplicated())
    if duplicados.height > 0:
        exemplo = str(duplicados.get_column("indicator_id")[0])
        msg = f"falha de integridade: indicator_id duplicado em dim_indicator: {exemplo}"
        raise ValueError(msg)

    infos: list[_InfoIndicador] = []
    encontrados: set[str] = set()
    for ind_id, additivity, levels in df.select(
        "indicator_id", "additivity", "available_levels"
    ).iter_rows():
        ind_str = str(ind_id)
        if additivity not in {"additive", "non_additive"}:
            msg = f"falha de integridade: additivity inválido para {ind_str!r}: {additivity!r}"
            raise ValueError(msg)
        niveis = tuple(str(lv) for lv in levels) if levels is not None else ()
        infos.append(
            _InfoIndicador(
                indicator_id=ind_str,
                additivity=str(additivity),
                available_levels=niveis,
            )
        )
        encontrados.add(ind_str)

    if filtro_unico is not None:
        ausentes = [ind for ind in filtro_unico if ind not in encontrados]
        if ausentes:
            lista = ", ".join(ausentes)
            msg = f"indicadores não encontrados em dim_indicator: {lista}"
            raise ValueError(msg)

    infos.sort(key=lambda info: info.indicator_id)
    return infos


def _carregar_hierarquia(
    dim_geography: TableVersion,
    bridge_ancestor: TableVersion,
) -> tuple[pl.LazyFrame, dict[Nivel, _HierarquiaNivel]]:
    geo = (
        _ler_versao(dim_geography)
        .select("geography_key", "level_id", "in_reference")
        .collect(engine="streaming")
    )
    if geo.get_column("geography_key").null_count() > 0:
        msg = "falha de integridade: geography_key nulo em dim_geography"
        raise ValueError(msg)
    if geo.filter(pl.col("geography_key").is_duplicated()).height > 0:
        msg = "falha de integridade: geography_key duplicado em dim_geography"
        raise ValueError(msg)

    municipios = geo.filter(pl.col("level_id") == "municipio").select(
        "geography_key", "in_reference"
    )
    if municipios.get_column("in_reference").null_count() > 0:
        msg = "falha de integridade: in_reference nulo para município em dim_geography"
        raise ValueError(msg)

    ponte_bruta = (
        _ler_versao(bridge_ancestor)
        .filter(pl.col("ancestor_level").is_in(list(NIVEIS_CONFERENCIA)))
        .select("geography_key", "ancestor_key", "ancestor_level")
        .collect(engine="streaming")
    )
    if (
        ponte_bruta.get_column("geography_key").null_count() > 0
        or ponte_bruta.get_column("ancestor_key").null_count() > 0
        or ponte_bruta.get_column("ancestor_level").null_count() > 0
    ):
        msg = "falha de integridade: chave nula em bridge_geography_ancestor"
        raise ValueError(msg)

    duplicadas_ponte = (
        ponte_bruta.group_by("geography_key", "ancestor_key")
        .agg(pl.len().alias("_n"))
        .filter(pl.col("_n") > 1)
    )
    if duplicadas_ponte.height > 0:
        msg = "falha de integridade: chave duplicada em bridge_geography_ancestor"
        raise ValueError(msg)

    ponte_municipios = municipios.join(ponte_bruta, on="geography_key", how="inner")
    ambiguas = (
        ponte_municipios.group_by("geography_key", "ancestor_level")
        .agg(pl.col("ancestor_key").n_unique().alias("_n"))
        .filter(pl.col("_n") > 1)
    )
    if ambiguas.height > 0:
        exemplo = ambiguas.select("geography_key", "ancestor_level").row(0)
        msg = (
            "falha de integridade: associação territorial ambígua para "
            f"geography_key={exemplo[0]!r}, ancestor_level={exemplo[1]!r}"
        )
        raise ValueError(msg)

    hierarquias: dict[Nivel, _HierarquiaNivel] = {}
    for nivel in NIVEIS_CONFERENCIA:
        ponte_nivel = ponte_municipios.filter(pl.col("ancestor_level") == nivel).select(
            "geography_key", "ancestor_key", "in_reference"
        )
        esperados = (
            ponte_nivel.filter(pl.col("in_reference"))
            .group_by("ancestor_key")
            .agg(pl.len().cast(pl.Int64).alias("n_expected_ref"))
        )
        hierarquias[nivel] = _HierarquiaNivel(
            nivel=nivel,
            ponte=ponte_nivel.lazy(),
            esperados=esperados.lazy(),
        )

    return municipios.select("geography_key").lazy(), hierarquias


def _verificar_integridade_observacoes(
    obs: pl.DataFrame,
    municipios_validos: pl.LazyFrame,
) -> None:
    """Valida um bloco já em memória, que contém todos os níveis dos seus períodos."""
    if any(obs.get_column(coluna).null_count() > 0 for coluna in (*_CHAVE_OBSERVACAO, "level_id")):
        raise ValueError(_MSG_CHAVE_NULA)

    duplicados = (
        obs.lazy()
        .group_by(_CHAVE_OBSERVACAO)
        .agg(pl.len().alias("_n"))
        .filter(pl.col("_n") > 1)
        .limit(1)
        .collect(engine="streaming")
    )
    if duplicados.height > 0:
        exemplo = duplicados.select(_CHAVE_OBSERVACAO).row(0)
        msg = (
            "falha de integridade: chave duplicada em indicator_observation: "
            f"indicator_id={exemplo[0]!r}, geography_key={exemplo[1]!r}, "
            f"period={exemplo[2]!r}, breakdown_key={exemplo[3]!r}"
        )
        raise ValueError(msg)

    orfaos = (
        obs.lazy()
        .filter(pl.col("level_id") == "municipio")
        .select("geography_key")
        .unique()
        .join(municipios_validos, on="geography_key", how="anti")
        .limit(1)
        .collect(engine="streaming")
    )
    if orfaos.height > 0:
        geo = str(orfaos.get_column("geography_key")[0])
        msg = (
            "falha de integridade: município em indicator_observation ausente de "
            f"dim_geography: {geo!r}"
        )
        raise ValueError(msg)


def _somar_diferencas_decimais(
    comparado: pl.DataFrame,
) -> tuple[int, int, Decimal, Decimal]:
    """Calcula contagens e diferenças exatas em ``Decimal`` sem passar por ``float``.

    Linhas iguais têm diferença zero, então só as diferentes passam pela soma em Python.
    """
    diferentes = comparado.filter(pl.col("soma_municipal") != pl.col("oficial_value"))
    dif_liquida = _ZERO
    dif_absoluta = _ZERO

    for fatia in diferentes.select("soma_municipal", "oficial_value").iter_slices(
        n_rows=_FATIA_SOMA_DECIMAL
    ):
        for soma_mun, val_ofi in fatia.iter_rows():
            diff = Decimal(soma_mun) - Decimal(val_ofi)
            dif_liquida += diff
            dif_absoluta += abs(diff)

    return comparado.height, comparado.height - diferentes.height, dif_liquida, dif_absoluta


def _agregar_nivel(
    obs_recorte: pl.LazyFrame,
    hierarquia: _HierarquiaNivel,
    valor_expr: pl.Expr,
    *,
    exigir_completude: bool,
) -> dict[str, _AcumuladoNivel]:
    """Agrega um nível territorial devolvendo os contadores por ``indicator_id``."""
    is_quant = pl.col("value_status").is_in(list(STATUS_QUANTITATIVOS)) & valor_expr.is_not_null()
    is_rounded = (pl.col("value_status") == "rounded_zero") & valor_expr.is_not_null()

    municipais = (
        obs_recorte.filter(pl.col("level_id") == "municipio")
        .join(hierarquia.ponte, on="geography_key", how="inner")
        .group_by("indicator_id", "period", "breakdown_key", "ancestor_key")
        .agg(
            pl.len().cast(pl.Int64).alias("n_rows"),
            pl.col("in_reference").cast(pl.Int64).sum().alias("n_ref_observed"),
            is_quant.cast(pl.Int64).sum().alias("n_quant"),
            is_rounded.cast(pl.Int64).sum().alias("n_rounded_zero"),
            pl.when(is_quant).then(valor_expr).otherwise(None).sum().alias("soma_municipal"),
        )
    )

    oficiais = obs_recorte.filter(pl.col("level_id") == hierarquia.nivel).select(
        "indicator_id",
        "period",
        "breakdown_key",
        pl.col("geography_key").alias("ancestor_key"),
        pl.lit(value=True).alias("tem_oficial"),
        pl.col("value_status").alias("oficial_status"),
        valor_expr.alias("oficial_value"),
    )

    junto = (
        municipais.join(
            oficiais,
            on=["indicator_id", "period", "breakdown_key", "ancestor_key"],
            how="full",
            coalesce=True,
        )
        .join(hierarquia.esperados, on="ancestor_key", how="left")
        .with_columns(
            pl.col("n_expected_ref").fill_null(0),
            pl.col("n_rows").fill_null(0),
            pl.col("n_ref_observed").fill_null(0),
            pl.col("n_quant").fill_null(0),
            pl.col("n_rounded_zero").fill_null(0),
            pl.col("tem_oficial").fill_null(value=False),
        )
        .collect(engine="streaming")
    )

    if junto.height == 0:
        return {}

    mun_completo = (
        (pl.col("n_expected_ref") > 0)
        & (pl.col("n_ref_observed") == pl.col("n_expected_ref"))
        & (pl.col("n_rows") > 0)
        & (pl.col("n_quant") == pl.col("n_rows"))
        & pl.col("soma_municipal").is_not_null()
    )
    mun_utilizavel = (
        mun_completo
        if exigir_completude
        else ((pl.col("n_quant") > 0) & pl.col("soma_municipal").is_not_null())
    )
    oficial_derivado_ou_parcial = pl.col("tem_oficial") & pl.col("oficial_status").is_in(
        list(STATUS_DERIVADOS)
    )
    oficial_derived = pl.col("tem_oficial") & (pl.col("oficial_status") == "derived_sum")
    oficial_partial = pl.col("tem_oficial") & (pl.col("oficial_status") == "partial_sum")
    oficial_quant = (
        pl.col("tem_oficial")
        & pl.col("oficial_status").is_in(list(STATUS_QUANTITATIVOS))
        & pl.col("oficial_value").is_not_null()
    )
    oficial_rounded = pl.col("tem_oficial") & (pl.col("oficial_status") == "rounded_zero")

    classificado = junto.with_columns(
        (~mun_utilizavel).alias("_incompleta"),
        (mun_utilizavel & oficial_derivado_ou_parcial).alias("_derivada_ou_parcial"),
        (mun_utilizavel & oficial_derived).alias("_derived_sum"),
        (mun_utilizavel & oficial_partial).alias("_partial_sum"),
        ((~mun_utilizavel) & oficial_derivado_ou_parcial).alias("_deriv_incompleta"),
        (mun_utilizavel & (~oficial_derivado_ou_parcial) & (~oficial_quant)).alias(
            "_oficial_indisp"
        ),
        (mun_utilizavel & (~oficial_derivado_ou_parcial) & oficial_quant).alias("_comparavel"),
        (
            mun_utilizavel
            & (~oficial_derivado_ou_parcial)
            & oficial_quant
            & ((pl.col("n_rounded_zero") > 0) | oficial_rounded)
        ).alias("_comp_rounded_zero"),
    )

    resumo = classificado.group_by("indicator_id").agg(
        pl.len().cast(pl.Int64).alias("linhas_totais_candidatas"),
        pl.col("n_rows").sum().cast(pl.Int64).alias("linhas_municipais_totais"),
        pl.col("_incompleta").cast(pl.Int64).sum().alias("linhas_municipais_incompletas"),
        pl.col("_oficial_indisp")
        .cast(pl.Int64)
        .sum()
        .alias("oficiais_indisponiveis_com_valor_municipal"),
        pl.col("_derived_sum").cast(pl.Int64).sum().alias("oficiais_derived_sum"),
        pl.col("_partial_sum").cast(pl.Int64).sum().alias("oficiais_partial_sum"),
        pl.col("_deriv_incompleta")
        .cast(pl.Int64)
        .sum()
        .alias("oficiais_derived_ou_partial_incompletas"),
        pl.col("_comp_rounded_zero").cast(pl.Int64).sum().alias("comparadas_com_rounded_zero"),
    )

    saida: dict[str, _AcumuladoNivel] = {}
    for row in resumo.iter_rows(named=True):
        ind_id = str(row["indicator_id"])
        comparado = classificado.filter((pl.col("indicator_id") == ind_id) & pl.col("_comparavel"))
        linhas_comp, linhas_ig, dif_liq, dif_abs = _somar_diferencas_decimais(comparado)
        saida[ind_id] = _AcumuladoNivel(
            linhas_comparadas=linhas_comp,
            linhas_iguais=linhas_ig,
            diferenca_liquida=dif_liq,
            diferenca_absoluta=dif_abs,
            oficiais_indisponiveis_com_valor_municipal=int(
                row["oficiais_indisponiveis_com_valor_municipal"]
            ),
            linhas_municipais_incompletas=int(row["linhas_municipais_incompletas"]),
            linhas_totais_candidatas=int(row["linhas_totais_candidatas"]),
            linhas_municipais_totais=int(row["linhas_municipais_totais"]),
            comparadas_com_rounded_zero=int(row["comparadas_com_rounded_zero"]),
            oficiais_derived_sum=int(row["oficiais_derived_sum"]),
            oficiais_partial_sum=int(row["oficiais_partial_sum"]),
            oficiais_derived_ou_partial_incompletas=int(
                row["oficiais_derived_ou_partial_incompletas"]
            ),
        )
    return saida


def _classificar_conferencia(niveis: Mapping[Nivel, ConferenciaNivel]) -> Classe | None:
    total_comparadas = sum(n.linhas_comparadas for n in niveis.values())
    if total_comparadas == 0:
        return None
    if any(n.linhas_iguais < n.linhas_comparadas for n in niveis.values()):
        return "soma_diverge"
    return "soma_confere"


def _montar_conferencia_nivel(acc: _AcumuladoNivel) -> ConferenciaNivel:
    return ConferenciaNivel(
        linhas_comparadas=acc.linhas_comparadas,
        linhas_iguais=acc.linhas_iguais,
        diferenca_liquida=decimal_exato(acc.diferenca_liquida),
        diferenca_absoluta=decimal_exato(acc.diferenca_absoluta),
        oficiais_indisponiveis_com_valor_municipal=acc.oficiais_indisponiveis_com_valor_municipal,
        linhas_municipais_incompletas=acc.linhas_municipais_incompletas,
    )


def _montar_reconciliacao_nivel(acc: _AcumuladoNivel) -> ReconciliacaoNivel:
    return ReconciliacaoNivel(
        linhas_totais_candidatas=acc.linhas_totais_candidatas,
        linhas_municipais_totais=acc.linhas_municipais_totais,
        comparadas_com_rounded_zero=acc.comparadas_com_rounded_zero,
        oficiais_derived_sum=acc.oficiais_derived_sum,
        oficiais_partial_sum=acc.oficiais_partial_sum,
        oficiais_derived_ou_partial_incompletas=acc.oficiais_derived_ou_partial_incompletas,
        linhas_municipais_incompletas=acc.linhas_municipais_incompletas,
        oficiais_indisponiveis_com_valor_municipal=acc.oficiais_indisponiveis_com_valor_municipal,
        linhas_comparadas=acc.linhas_comparadas,
        linhas_iguais=acc.linhas_iguais,
        diferenca_liquida=decimal_exato(acc.diferenca_liquida),
        diferenca_absoluta=decimal_exato(acc.diferenca_absoluta),
    )


def _exigir_breakdown_sem_nulos(dim_breakdown: pl.LazyFrame) -> None:
    nulos = dim_breakdown.select(pl.col("breakdown_key").null_count()).collect(engine="streaming")
    if nulos.item() > 0:
        msg = "falha de integridade: breakdown_key nulo em dim_breakdown"
        raise ValueError(msg)


def _breakdowns_do_recorte(
    dim_breakdown: pl.LazyFrame,
    chaves: pl.Series,
    classificacoes_permitidas: Sequence[str],
) -> pl.DataFrame:
    """Devolve ``breakdown_key`` onde classificações não pedidas ficam no Total.

    Segue exatamente a regra de ``query.py`` (``non_total_classifications ⊆ dims``). Lê
    só as ``chaves`` observadas, porque a dimensão inteira tem dezenas de milhões de
    linhas e não cabe na memória da conferência.
    """
    dims = sorted(set(classificacoes_permitidas))
    df = (
        dim_breakdown.filter(pl.col("breakdown_key").is_in(chaves.to_list()))
        .select("breakdown_key", "non_total_classifications")
        .collect(engine="streaming")
    )
    if df.filter(pl.col("breakdown_key").is_duplicated()).height > 0:
        msg = "falha de integridade: breakdown_key duplicado em dim_breakdown"
        raise ValueError(msg)

    return df.filter(
        pl.col("non_total_classifications")
        .fill_null(pl.lit([], dtype=pl.List(pl.String)))
        .list.eval(pl.element().is_in(dims))
        .list.all()
    ).select("breakdown_key")


@dataclass(frozen=True, slots=True)
class _Recortes:
    """Classificações permitidas por indicador, com a dimensão que as resolve."""

    dim_breakdown: pl.LazyFrame
    classificacoes: Mapping[str, Sequence[str]]

    def aplicar(self, obs: pl.DataFrame) -> pl.DataFrame:
        """Restringe cada indicador com recorte às ``breakdown_key`` permitidas."""
        partes: list[pl.DataFrame] = []
        for (ind_id,), obs_ind in obs.group_by(["indicator_id"], maintain_order=True):
            if ind_id in self.classificacoes:
                permitidas = _breakdowns_do_recorte(
                    self.dim_breakdown,
                    obs_ind.get_column("breakdown_key").unique(),
                    self.classificacoes[str(ind_id)],
                )
                partes.append(obs_ind.join(permitidas, on="breakdown_key", how="semi"))
            else:
                partes.append(obs_ind)
        return pl.concat(partes) if partes else obs


def _planejar_blocos(obs_lote: pl.LazyFrame, linhas_por_bloco: int) -> list[list[str]]:
    """Agrupa os períodos do lote em blocos de até ``linhas_por_bloco`` observações.

    Um período maior que o limite forma um bloco sozinho, porque dividi-lo separaria
    municípios do mesmo grupo de comparação.
    """
    contagem = (
        obs_lote.group_by("period").agg(pl.len().alias("n")).collect(engine="streaming")
    ).sort("period")
    if contagem.get_column("period").null_count() > 0:
        raise ValueError(_MSG_CHAVE_NULA)

    blocos: list[list[str]] = []
    acumuladas = 0
    for periodo, linhas in contagem.iter_rows():
        if not blocos or acumuladas + linhas > linhas_por_bloco:
            blocos.append([])
            acumuladas = 0
        blocos[-1].append(periodo)
        acumuladas += linhas
    return blocos


def _ler_blocos(
    obs_base: pl.LazyFrame,
    lote: Sequence[str],
    linhas_por_bloco: int,
) -> Iterator[pl.DataFrame]:
    """Lê as observações do lote, um bloco de períodos por vez."""
    obs_lote = obs_base.filter(pl.col("indicator_id").is_in(list(lote)))
    for periodos in _planejar_blocos(obs_lote, linhas_por_bloco):
        # Os limites deixam o leitor descartar arquivos pelas estatísticas de período.
        yield (
            obs_lote.filter(
                pl.col("period").is_between(pl.lit(periodos[0]), pl.lit(periodos[-1]))
                & pl.col("period").is_in(periodos)
            )
            .select(_COLUNAS_OBSERVACAO)
            .collect(engine="streaming")
        )


@dataclass(slots=True)
class _ParcialIndicador:
    acumulados: dict[Nivel, _AcumuladoNivel]
    breakdowns: set[str]
    linhas_lidas: int = 0


def _conferir_lote(
    obs_base: pl.LazyFrame,
    lote: Sequence[str],
    *,
    municipios_validos: pl.LazyFrame,
    hierarquias: Mapping[Nivel, _HierarquiaNivel],
    valor_expr: pl.Expr,
    recortes: _Recortes | None,
    exigir_completude: bool,
    linhas_por_bloco: int,
) -> dict[str, _ParcialIndicador]:
    """Confere um lote acumulando só contadores entre um bloco e outro."""
    parciais = {
        ind_id: _ParcialIndicador(
            acumulados={nivel: _AcumuladoNivel() for nivel in NIVEIS_CONFERENCIA},
            breakdowns=set(),
        )
        for ind_id in lote
    }
    for bloco in _ler_blocos(obs_base, lote, linhas_por_bloco):
        # A integridade cobre todos os níveis e o indicador inteiro, antes do recorte.
        _verificar_integridade_observacoes(bloco, municipios_validos)
        for ind_id, linhas in bloco.group_by("indicator_id").len().iter_rows():
            parciais[ind_id].linhas_lidas += linhas

        recorte = bloco if recortes is None else recortes.aplicar(bloco)
        for ind_id, breakdown in (
            recorte.select("indicator_id", "breakdown_key").unique().iter_rows()
        ):
            parciais[ind_id].breakdowns.add(breakdown)

        obs_niveis = recorte.lazy().filter(
            pl.col("level_id").is_in(["municipio", *NIVEIS_CONFERENCIA])
        )
        for nivel in NIVEIS_CONFERENCIA:
            por_ind = _agregar_nivel(
                obs_niveis,
                hierarquias[nivel],
                valor_expr,
                exigir_completude=exigir_completude,
            )
            for ind_id, acumulado in por_ind.items():
                acumulados = parciais[ind_id].acumulados
                acumulados[nivel] = acumulados[nivel].somar(acumulado)
    return parciais


def _montar_resultado(parcial: _ParcialIndicador) -> ResultadoDetalhadoIndicador:
    niveis = {
        nivel: _montar_conferencia_nivel(parcial.acumulados[nivel]) for nivel in NIVEIS_CONFERENCIA
    }
    return ResultadoDetalhadoIndicador(
        conferencia=ConferenciaIndicador(classe=_classificar_conferencia(niveis), niveis=niveis),
        reconciliacao={
            nivel: _montar_reconciliacao_nivel(parcial.acumulados[nivel])
            for nivel in NIVEIS_CONFERENCIA
        },
        breakdowns_distintos=len(parcial.breakdowns),
    )


def _conferir_com_detalhes(
    tabelas: Mapping[str, TableVersion],
    *,
    indicadores: Sequence[str] | None = None,
    filtro_breakdowns: Mapping[str, Sequence[str]] | None = None,
    exigir_completude: bool = True,
    lote: int = LOTE_PADRAO,
    linhas_por_bloco: int = LINHAS_POR_BLOCO,
    progresso: Callable[[ProgressoIndicador], None] | None = None,
) -> dict[str, ResultadoDetalhadoIndicador]:
    if lote < 1 or linhas_por_bloco < 1:
        msg = "lote e linhas_por_bloco devem ser maiores que zero"
        raise ValueError(msg)
    exigidas = (*TABELAS_NECESSARIAS, "dim_breakdown") if filtro_breakdowns else TABELAS_NECESSARIAS
    _exigir_tabelas(tabelas, exigidas)

    infos = _carregar_indicadores(tabelas["dim_indicator"], indicadores)
    if not infos:
        return {}

    resultados: dict[str, ResultadoDetalhadoIndicador] = {}
    conferiveis: list[str] = []
    for info in infos:
        if "municipio" not in info.available_levels:
            resultados[info.indicator_id] = ResultadoDetalhadoIndicador(
                conferencia=ConferenciaIndicador(classe="sem_municipio", niveis={}),
                reconciliacao={},
                breakdowns_distintos=0,
            )
        elif info.additivity == "non_additive":
            resultados[info.indicator_id] = ResultadoDetalhadoIndicador(
                conferencia=ConferenciaIndicador(classe="nao_somavel", niveis={}),
                reconciliacao={},
                breakdowns_distintos=0,
            )
        else:
            conferiveis.append(info.indicator_id)

    if not conferiveis:
        return resultados

    municipios_validos, hierarquias = _carregar_hierarquia(
        tabelas["dim_geography"],
        tabelas["bridge_geography_ancestor"],
    )

    obs_base = _ler_versao(tabelas["indicator_observation"])
    dtype_valor = _validar_tipo_valor(obs_base.collect_schema())
    valor_expr = _expr_valor_decimal(dtype_valor)

    recortes: _Recortes | None = None
    if filtro_breakdowns:
        dim_breakdown = _ler_versao(tabelas["dim_breakdown"])
        _exigir_breakdown_sem_nulos(dim_breakdown)
        recortes = _Recortes(dim_breakdown=dim_breakdown, classificacoes=filtro_breakdowns)

    total = len(conferiveis)
    for inicio in range(0, total, lote):
        ids_lote = conferiveis[inicio : inicio + lote]
        parciais = _conferir_lote(
            obs_base,
            ids_lote,
            municipios_validos=municipios_validos,
            hierarquias=hierarquias,
            valor_expr=valor_expr,
            recortes=recortes,
            exigir_completude=exigir_completude,
            linhas_por_bloco=linhas_por_bloco,
        )
        for posicao, ind_id in enumerate(ids_lote, start=inicio + 1):
            resultado = _montar_resultado(parciais[ind_id])
            resultados[ind_id] = resultado
            if progresso is not None:
                progresso(
                    ProgressoIndicador(
                        indicator_id=ind_id,
                        posicao=posicao,
                        total=total,
                        linhas_lidas=parciais[ind_id].linhas_lidas,
                        classe=resultado.conferencia.classe,
                    )
                )

    return dict(sorted(resultados.items()))


def conferir_soma_municipios(
    tabelas: Mapping[str, TableVersion],
    *,
    indicadores: Sequence[str] | None = None,
) -> dict[str, ConferenciaIndicador]:
    """Confere a Gold nas versões informadas e devolve o resumo por indicador."""
    detalhes = _conferir_com_detalhes(
        tabelas,
        indicadores=indicadores,
        filtro_breakdowns=None,
        exigir_completude=True,
    )
    return {ind_id: item.conferencia for ind_id, item in detalhes.items()}


def conferir_soma_municipios_diagnostico(
    tabelas: Mapping[str, TableVersion],
    *,
    indicadores: Sequence[str] | None = None,
    filtro_breakdowns: Mapping[str, Sequence[str]] | None = None,
    exigir_completude: bool = True,
    lote: int = LOTE_PADRAO,
    linhas_por_bloco: int = LINHAS_POR_BLOCO,
    progresso: Callable[[ProgressoIndicador], None] | None = None,
) -> dict[str, ResultadoDetalhadoIndicador]:
    """Variante de diagnóstico que expõe contadores de reconciliação por nível.

    ``lote`` (indicadores por vez) e ``linhas_por_bloco`` (observações em memória por
    vez) só mudam o consumo de memória e o tempo, nunca o resultado. ``progresso`` é
    chamado ao fim de cada indicador efetivamente conferido.
    """
    return _conferir_com_detalhes(
        tabelas,
        indicadores=indicadores,
        filtro_breakdowns=filtro_breakdowns,
        exigir_completude=exigir_completude,
        lote=lote,
        linhas_por_bloco=linhas_por_bloco,
        progresso=progresso,
    )
