"""Planejamento determinístico das tabelas e do contrato de colunas do modelo."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Final

from odb_api.flat_schema import FlatColumn, flat_columns
from odb_api.powerbi.modelo import PlanoModelo, TabelaModelo
from odb_semantics.bi import FlatRequest, Grao, RecorteBi, TipoValor
from odb_semantics.periods import GRAINS, PeriodError, ancestor

ResolverBi = Callable[[str, FlatRequest], RecorteBi]

HIERARQUIA_MUNICIPAL: Final[tuple[str, ...]] = ("regiao", "uf", "territorio")
NOME_DADOS: Final = "Dados"
NOME_OFICIAL_UF: Final = "OficialUF"
NOME_OFICIAL_BRASIL: Final = "OficialBrasil"


def colunas_do_recorte(recorte: RecorteBi) -> tuple[FlatColumn, ...]:
    """Deriva as colunas esperadas do arquivo plano na ordem de configuração do KPI."""
    meta = recorte.metadata
    pedido = recorte.nativo
    selecionadas = set(pedido.dimensions)
    dims = tuple(d for d in meta.dimensions if d.classification_id in selecionadas)
    tipo: TipoValor = "Float64" if pedido.correction is not None else meta.tipo_valor
    return flat_columns(
        level=pedido.level,
        dimensions=tuple((d.classification_id, d.label) for d in dims),
        totais=frozenset(d.classification_id for d in dims if d.total_category_key is not None),
        tipo_valor=tipo,
        serie_classification_id=meta.serie_classification_id,
    )


def _dimensoes_ordenadas(recorte: RecorteBi) -> tuple[str, ...]:
    """Preserva a ordem de dimensões definida no metadado do KPI."""
    selecionadas = set(recorte.nativo.dimensions)
    return tuple(
        d.classification_id
        for d in recorte.metadata.dimensions
        if d.classification_id in selecionadas
    )


def _grao_efetivo(recorte: RecorteBi) -> Grao | None:
    if recorte.publico.grain is not None:
        return recorte.publico.grain
    if recorte.nativo.grain is not None:
        return recorte.nativo.grain
    if recorte.metadata.time_grains:
        return recorte.metadata.time_grains[0]
    return None


def _grao_publicado(recorte: RecorteBi) -> Grao | None:
    if recorte.metadata.time_grains:
        return recorte.metadata.time_grains[0]
    return None


def _mais_amplo(grao: Grao, publicado: Grao) -> bool:
    return GRAINS.index(grao) > GRAINS.index(publicado)


def _consulta_para_tabela(recorte: RecorteBi, *, grao_modelo: Grao | None) -> FlatRequest:
    """Monta os parâmetros públicos da consulta M preservando a regra temporal.

    Para ``regra_temporal == "last"`` com grão solicitado mais amplo que o publicado,
    a consulta omite ``grain`` para baixar os períodos publicados e expande ``periods``
    (quando houver filtro explícito) usando ``ancestor``.
    """
    dims = _dimensoes_ordenadas(recorte)
    publico = recorte.publico
    grain_consulta = publico.grain
    periods_consulta = publico.periods
    publicado = _grao_publicado(recorte)

    if (
        recorte.metadata.regra_temporal == "last"
        and grao_modelo is not None
        and publicado is not None
        and _mais_amplo(grao_modelo, publicado)
    ):
        grain_consulta = None
        if publico.periods:
            disponiveis = recorte.metadata.periods_by_level.get(recorte.nativo.level, ())
            alvo = set(publico.periods)
            expandidos: list[str] = []
            for codigo in disponiveis:
                try:
                    if codigo in alvo or ancestor(codigo, grao_modelo) in alvo:
                        expandidos.append(codigo)
                except PeriodError:
                    continue
            periods_consulta = tuple(expandidos)

    return replace(
        publico,
        level=recorte.nativo.level,
        dimensions=dims,
        grain=grain_consulta,
        periods=periods_consulta,
    )


def _tabela(nome: str, recorte: RecorteBi, *, grao_modelo: Grao | None) -> TabelaModelo:
    return TabelaModelo(
        nome=nome,
        recorte=recorte,
        consulta=_consulta_para_tabela(recorte, grao_modelo=grao_modelo),
        colunas=colunas_do_recorte(recorte),
    )


def _periodos_disponiveis(recorte: RecorteBi, periodos: tuple[str, ...]) -> bool:
    if not periodos:
        return True
    nivel = recorte.nativo.level
    if nivel not in recorte.metadata.periods_by_level:
        return False
    disponiveis = set(recorte.metadata.periods_by_level[nivel])
    return all(p in disponiveis for p in periodos)


def _permite_cruzamento(recorte: RecorteBi) -> bool:
    meta = recorte.metadata
    dims = _dimensoes_ordenadas(recorte)
    if not meta.exclusive_dimensions or len(dims) <= 1:
        return True
    nivel = recorte.nativo.level
    if nivel not in meta.crossed_levels:
        return False
    conjunto = set(dims)
    return any(conjunto <= set(grupo) for grupo in meta.crossed)


def _preserva_recorte(
    base: RecorteBi, candidato: RecorteBi, *, consulta_base: FlatRequest
) -> str | None:
    """Devolve o motivo caso o recorte candidato não preserve o pedido original."""
    nivel = candidato.nativo.level
    regras: tuple[tuple[bool, str], ...] = (
        (
            candidato.release_id == base.release_id,
            "o nível sugerido pertence a outro release",
        ),
        (
            candidato.metadata.indicator_id == base.metadata.indicator_id,
            "o nível sugerido trocaria o indicador de origem",
        ),
        (
            candidato.metadata.regra_temporal == base.metadata.regra_temporal,
            "o nível sugerido alteraria a regra temporal",
        ),
        (
            candidato.metadata.serie_classification_id == base.metadata.serie_classification_id,
            "o nível sugerido alteraria a classificação da série unificada",
        ),
        (
            _dimensoes_ordenadas(candidato) == _dimensoes_ordenadas(base),
            "o nível sugerido não preserva as mesmas dimensões",
        ),
        (
            set(candidato.nativo.categories) == set(base.nativo.categories),
            "o nível sugerido não preserva as mesmas categorias",
        ),
        (
            candidato.nativo.correction == base.nativo.correction,
            "o nível sugerido não preserva a correção selecionada",
        ),
        (
            _permite_cruzamento(candidato),
            f"o cruzamento de dimensões não está disponível no nível {nivel}",
        ),
        (
            _periodos_disponiveis(candidato, consulta_base.periods),
            f"nem todos os períodos solicitados estão disponíveis no nível {nivel}",
        ),
    )
    for ok, motivo in regras:
        if not ok:
            return motivo
    return None


def _resolver_nivel(
    base: RecorteBi,
    nivel: str,
    *,
    resolver: ResolverBi,
    consulta_base: FlatRequest,
) -> tuple[RecorteBi | None, str | None]:
    if base.nativo.level == nivel:
        return base, None
    candidato_pedido = replace(base.publico, level=nivel)
    try:
        candidato = resolver(base.release_id, candidato_pedido)
    except (ValueError, LookupError) as erro:
        return None, f"nível {nivel} indisponível para o recorte ({erro})"
    motivo = _preserva_recorte(base, candidato, consulta_base=consulta_base)
    if motivo is not None:
        return None, motivo
    return candidato, None


def _planejar_fallback(
    recorte: RecorteBi,
    *,
    classe: str | None,
    grao: Grao | None,
    hierarquia: tuple[str, ...],
    motivo: str,
) -> PlanoModelo:
    tabela = _tabela(NOME_DADOS, recorte, grao_modelo=grao)
    return PlanoModelo(
        release_id=recorte.release_id,
        pedido=recorte.publico,
        classe=recorte.conferencia.classe if recorte.conferencia is not None else None,
        grao=grao,
        tabelas=(tabela,),
        hierarquia=hierarquia,
        comparar_oficiais=False,
        limitacoes=(motivo,),
    )


def _hierarquia_para(recorte: RecorteBi) -> tuple[str, ...]:
    return HIERARQUIA_MUNICIPAL if recorte.nativo.level == "municipio" else ()


def planejar_modelo(recorte: RecorteBi, *, resolver: ResolverBi) -> PlanoModelo:
    """Resolve tabelas, níveis e contrato de colunas sem ler a Gold."""
    classe = recorte.conferencia.classe if recorte.conferencia is not None else None
    grao = _grao_efetivo(recorte)
    tabela_pedida = _tabela(NOME_DADOS, recorte, grao_modelo=grao)
    consulta_base = tabela_pedida.consulta

    if classe == "soma_confere":
        municipal, motivo = _resolver_nivel(
            recorte, "municipio", resolver=resolver, consulta_base=consulta_base
        )
        if municipal is None:
            return _planejar_fallback(
                recorte,
                classe=classe,
                grao=grao,
                hierarquia=_hierarquia_para(recorte),
                motivo=(
                    "Comparação municipal sugerida, mas mantido o nível solicitado: "
                    f"{motivo or 'nível municipal indisponível'}."
                ),
            )
        return PlanoModelo(
            release_id=recorte.release_id,
            pedido=recorte.publico,
            classe=classe,
            grao=grao,
            tabelas=(_tabela(NOME_DADOS, municipal, grao_modelo=grao),),
            hierarquia=HIERARQUIA_MUNICIPAL,
            comparar_oficiais=False,
        )

    if classe == "soma_diverge":
        if recorte.publico.within is not None:
            return _planejar_fallback(
                recorte,
                classe=classe,
                grao=grao,
                hierarquia=_hierarquia_para(recorte),
                motivo=(
                    "Comparação oficial entre município, UF e Brasil desabilitada porque "
                    "o pedido está restrito por within."
                ),
            )
        resolvidos: list[tuple[str, RecorteBi]] = []
        for nome, nivel in (
            (NOME_DADOS, "municipio"),
            (NOME_OFICIAL_UF, "uf"),
            (NOME_OFICIAL_BRASIL, "brasil"),
        ):
            candidato, motivo = _resolver_nivel(
                recorte, nivel, resolver=resolver, consulta_base=consulta_base
            )
            if candidato is None:
                return _planejar_fallback(
                    recorte,
                    classe=classe,
                    grao=grao,
                    hierarquia=_hierarquia_para(recorte),
                    motivo=(
                        "Comparação oficial entre município, UF e Brasil desabilitada: "
                        f"{motivo or f'nível {nivel} indisponível'}."
                    ),
                )
            resolvidos.append((nome, candidato))
        return PlanoModelo(
            release_id=recorte.release_id,
            pedido=recorte.publico,
            classe=classe,
            grao=grao,
            tabelas=tuple(_tabela(nome, rec, grao_modelo=grao) for nome, rec in resolvidos),
            hierarquia=HIERARQUIA_MUNICIPAL,
            comparar_oficiais=True,
        )

    return PlanoModelo(
        release_id=recorte.release_id,
        pedido=recorte.publico,
        classe=classe,
        grao=grao,
        tabelas=(tabela_pedida,),
        hierarquia=(),
        comparar_oficiais=False,
    )
