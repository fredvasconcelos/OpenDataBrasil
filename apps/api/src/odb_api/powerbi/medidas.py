"""Geração das medidas DAX básicas segundo a semântica do indicador e da classe."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from odb_api.powerbi.consultas import ColunaOrdemM
from odb_api.powerbi.escapes import ref_coluna_dax
from odb_api.powerbi.modelo import PlanoModelo, TabelaModelo
from odb_api.powerbi.planejamento import NOME_OFICIAL_BRASIL, NOME_OFICIAL_UF
from odb_semantics.bi import BiDimensao

STATUS_QUANTITATIVOS_DAX: Final = '{"valid", "true_zero", "rounded_zero"}'


@dataclass(frozen=True, slots=True)
class MedidaDAX:
    """Medida DAX declarada na tabela principal do modelo."""

    nome: str
    descricao: str
    expressao: str
    formato: str | None = None


def _formato_valor(tabela: TabelaModelo) -> str:
    tipo = next((c.tipo for c in tabela.colunas if c.nome == "valor"), "Float64")
    return "#,0" if tipo == "Int64" else "#,0.00"


def _dimensoes_selecionadas(tabela: TabelaModelo) -> tuple[BiDimensao, ...]:
    selecionadas = set(tabela.consulta.dimensions)
    return tuple(
        d for d in tabela.recorte.metadata.dimensions if d.classification_id in selecionadas
    )


def _tem_total_publicado(dim: BiDimensao) -> bool:
    return dim.total_published and dim.total_category_key is not None


def _filtros_status(nome_tabela: str) -> str:
    return f"{ref_coluna_dax(nome_tabela, 'status')} IN {STATUS_QUANTITATIVOS_DAX}"


def _envolver_temporal(
    nome_tabela: str,
    regra_temporal: str,
    corpo_fn: str,
    filtros_extra: list[str],
) -> str:
    filtros = [_filtros_status(nome_tabela), *filtros_extra]
    if regra_temporal == "last":
        ultimo = ref_coluna_dax(nome_tabela, "periodo_inicio")
        filtros.insert(0, f"{ultimo} = _ultimo")
        return f"VAR _ultimo = MAX({ultimo}) RETURN CALCULATE({corpo_fn}, {', '.join(filtros)})"
    return f"CALCULATE({corpo_fn}, {', '.join(filtros)})"


def _medida_nao_aditiva(tabela: TabelaModelo, ordens: tuple[ColunaOrdemM, ...]) -> MedidaDAX:
    nome_t = tabela.nome
    dims = _dimensoes_selecionadas(tabela)
    ordem_por_dim = {o.dimensao.classification_id: o.nome for o in ordens}
    condicoes = [f"HASONEVALUE({ref_coluna_dax(nome_t, 'geography_key')})"]
    vars_dim: list[str] = []
    filtros_dim: list[str] = []

    for dim in dims:
        col_chave = ref_coluna_dax(nome_t, f"{dim.classification_id}_category_key")
        col_label = ref_coluna_dax(nome_t, dim.label)
        col_code = ref_coluna_dax(nome_t, f"{dim.classification_id}_code")
        refs_filtro = [col_label, col_chave, col_code]
        if dim.classification_id in ordem_por_dim:
            refs_filtro.append(ref_coluna_dax(nome_t, ordem_por_dim[dim.classification_id]))
        if _tem_total_publicado(dim):
            filtrada = " || ".join(f"ISFILTERED({ref})" for ref in refs_filtro)
            var_nome = f"_f{len(filtros_dim)}"
            condicoes.append(f"(NOT {var_nome} || HASONEVALUE({col_chave}))")
            col_total = ref_coluna_dax(nome_t, f"{dim.classification_id}_e_total")
            filtros_dim.append(
                f"KEEPFILTERS(FILTER(ALL({col_total}), "
                f"{col_total} = IF({var_nome}, {col_total}, TRUE())))"
            )
            vars_dim.append(f"VAR {var_nome} = {filtrada}")
        else:
            condicoes.append(f"HASONEVALUE({col_chave})")

    regra = tabela.recorte.metadata.regra_temporal
    valor_ref = ref_coluna_dax(nome_t, "valor")
    calculo = _envolver_temporal(nome_t, regra, f"SUM({valor_ref})", filtros_dim)
    condicao = " && ".join(condicoes)
    prefixo = " ".join(vars_dim)
    expressao = (
        f"{prefixo} RETURN IF({condicao}, {calculo}, BLANK())"
        if prefixo
        else f"IF({condicao}, {calculo}, BLANK())"
    )
    descricao = (
        "Indicador não somável entre territórios ou categorias; exibe o valor apenas quando "
        "o contexto aponta um único território e recorte"
        + (" no último período publicado." if regra == "last" else " nos períodos selecionados.")
    )
    return MedidaDAX(
        nome="Valor",
        descricao=descricao,
        expressao=expressao,
        formato=_formato_valor(tabela),
    )


def _medida_valor_sem_total(tabela: TabelaModelo) -> MedidaDAX:
    """Medida segura para indicador aditivo quando alguma dimensão não publica Total."""
    nome_t = tabela.nome
    dims = _dimensoes_selecionadas(tabela)
    condicoes: list[str] = []
    filtros_dim: list[str] = []
    for dim in dims:
        if _tem_total_publicado(dim):
            col_total = ref_coluna_dax(nome_t, f"{dim.classification_id}_e_total")
            filtros_dim.append(f"{col_total} = TRUE()")
        else:
            col_chave = ref_coluna_dax(nome_t, f"{dim.classification_id}_category_key")
            condicoes.append(f"HASONEVALUE({col_chave})")
    regra = tabela.recorte.metadata.regra_temporal
    calculo = _envolver_temporal(
        nome_t, regra, f"SUM({ref_coluna_dax(nome_t, 'valor')})", filtros_dim
    )
    expressao = f"IF({' && '.join(condicoes)}, {calculo}, BLANK())" if condicoes else calculo
    return MedidaDAX(
        nome="Valor",
        descricao=(
            "Valor publicado no recorte selecionado, sem fabricar Total para dimensões que "
            "não publicam Total oficial."
        ),
        expressao=expressao,
        formato=_formato_valor(tabela),
    )


def _medida_oficial(
    dados: TabelaModelo,
    oficial: TabelaModelo,
    *,
    nivel: str,
    ordens: tuple[ColunaOrdemM, ...],
) -> MedidaDAX:
    dims = _dimensoes_selecionadas(dados)
    ordem_por_dim = {o.dimensao.classification_id: o.nome for o in ordens}
    nome_d = dados.nome
    nome_o = oficial.nome
    regra = oficial.recorte.metadata.regra_temporal
    valor_o = ref_coluna_dax(nome_o, "valor")
    ultimo_o = ref_coluna_dax(nome_o, "periodo_inicio")

    # Propaga filtros de dimensão apenas pelas colunas de dimensão, sem remover o filtro
    # de Calendario, UF ou status no cálculo oficial.
    vars_linhas: list[str] = []
    filtros_dim: list[str] = []
    for idx, dim in enumerate(dims):
        dim_id = dim.classification_id
        col_label = ref_coluna_dax(nome_d, dim.label)
        col_chave = ref_coluna_dax(nome_d, f"{dim_id}_category_key")
        col_code = ref_coluna_dax(nome_d, f"{dim_id}_code")
        refs = [col_label, col_chave, col_code]
        if dim_id in ordem_por_dim:
            refs.append(ref_coluna_dax(nome_d, ordem_por_dim[dim_id]))
        filtrada = " || ".join(f"ISFILTERED({ref})" for ref in refs)
        var_nome = f"_f{idx}"
        vars_linhas.append(f"VAR {var_nome} = {filtrada}")
        col_chave_o = ref_coluna_dax(nome_o, f"{dim_id}_category_key")
        if _tem_total_publicado(dim):
            col_total_o = ref_coluna_dax(nome_o, f"{dim_id}_e_total")
            filtros_dim.append(
                f"KEEPFILTERS(FILTER(ALL({col_chave_o}, {col_total_o}), "
                f"IF({var_nome}, {col_chave_o} IN VALUES({col_chave}), {col_total_o} = TRUE())))"
            )
        else:
            filtros_dim.append(f"TREATAS(VALUES({col_chave}), {col_chave_o})")

    filtros_calc: list[str] = [_filtros_status(nome_o)]
    if nivel == "uf":
        col_uf_d = ref_coluna_dax(nome_d, "uf")
        col_uf_o = ref_coluna_dax(nome_o, "uf")
        filtros_calc.append(f"TREATAS(VALUES({col_uf_d}), {col_uf_o})")
    if regra == "last":
        vars_linhas.append(f"VAR _ultimo = MAX({ultimo_o})")
        filtros_calc.insert(0, f"{ultimo_o} = _ultimo")
    filtros_calc.extend(filtros_dim)

    if nivel == "uf":
        guarda = (
            f"HASONEVALUE({ref_coluna_dax(nome_d, 'uf')}) "
            f"&& NOT ISFILTERED({ref_coluna_dax(nome_d, 'territorio')}) "
            f"&& NOT ISFILTERED({ref_coluna_dax(nome_d, 'geography_key')})"
        )
        nome_medida = "Oficial UF"
        desc = (
            "Valor oficial publicado no nível estadual para a UF e recorte selecionados. "
            "Retorna vazio quando o oficial está indisponível ou em recortes municipais."
        )
    else:
        guarda = (
            f"NOT ISFILTERED({ref_coluna_dax(nome_d, 'uf')}) "
            f"&& NOT ISFILTERED({ref_coluna_dax(nome_d, 'regiao')}) "
            f"&& NOT ISFILTERED({ref_coluna_dax(nome_d, 'territorio')}) "
            f"&& NOT ISFILTERED({ref_coluna_dax(nome_d, 'geography_key')})"
        )
        nome_medida = "Oficial Brasil"
        desc = (
            "Valor oficial publicado no nível nacional para o recorte selecionado. "
            "Retorna vazio quando o oficial está indisponível ou em recortes subnacionais."
        )

    prefixo = " ".join(vars_linhas)
    calculo = f"CALCULATE(SUM({valor_o}), {', '.join(filtros_calc)})"
    expressao = (
        f"{prefixo} RETURN IF({guarda}, {calculo}, BLANK())"
        if prefixo
        else (f"IF({guarda}, {calculo}, BLANK())")
    )
    return MedidaDAX(
        nome=nome_medida,
        descricao=desc,
        expressao=expressao,
        formato=_formato_valor(oficial),
    )


def _medida_diferenca(dados: TabelaModelo, ordens: tuple[ColunaOrdemM, ...]) -> MedidaDAX:
    """Diferença entre a soma municipal e o valor oficial (UF ou Brasil) comparável."""
    nome_d = dados.nome
    dims = _dimensoes_selecionadas(dados)
    ordem_por_dim = {o.dimensao.classification_id: o.nome for o in ordens}
    regra = dados.recorte.metadata.regra_temporal
    filtros_mun: list[str] = []
    vars_dim: list[str] = []

    for idx, dim in enumerate(dims):
        if _tem_total_publicado(dim):
            dim_id = dim.classification_id
            refs = [
                ref_coluna_dax(nome_d, dim.label),
                ref_coluna_dax(nome_d, f"{dim_id}_category_key"),
                ref_coluna_dax(nome_d, f"{dim_id}_code"),
            ]
            if dim_id in ordem_por_dim:
                refs.append(ref_coluna_dax(nome_d, ordem_por_dim[dim_id]))
            filtrada = " || ".join(f"ISFILTERED({ref})" for ref in refs)
            var_nome = f"_f{idx}"
            vars_dim.append(f"VAR {var_nome} = {filtrada}")
            col_total = ref_coluna_dax(nome_d, f"{dim_id}_e_total")
            # Quando a dimensão não está filtrada, usa apenas o Total municipal publicado.
            filtros_mun.append(
                f"KEEPFILTERS(FILTER(ALL({col_total}), "
                f"{col_total} = IF({var_nome}, {col_total}, TRUE())))"
            )

    valor_d = ref_coluna_dax(nome_d, "valor")
    mun_calc = _envolver_temporal(nome_d, regra, f"SUM({valor_d})", filtros_mun)
    col_terr = ref_coluna_dax(nome_d, "territorio")
    col_geo = ref_coluna_dax(nome_d, "geography_key")
    col_reg = ref_coluna_dax(nome_d, "regiao")
    col_uf = ref_coluna_dax(nome_d, "uf")
    prefixo = " ".join(vars_dim)
    expressao = (
        f"{prefixo + ' ' if prefixo else ''}"
        f"VAR _sem_oficial = ISFILTERED({col_terr}) || ISFILTERED({col_geo}) "
        f"|| (ISFILTERED({col_reg}) && NOT HASONEVALUE({col_uf})) "
        f"VAR _oficial = IF(_sem_oficial, BLANK(), "
        f"IF(HASONEVALUE({col_uf}), [Oficial UF], "
        f"IF(NOT ISFILTERED({col_uf}), [Oficial Brasil], BLANK()))) "
        f"VAR _municipal = {mun_calc} "
        "RETURN IF(ISBLANK(_oficial) || ISBLANK(_municipal), BLANK(), _municipal - _oficial)"
    )
    return MedidaDAX(
        nome="Diferença para o oficial",
        descricao=(
            "Diferença entre a soma municipal e o valor oficial comparável (UF ou Brasil). "
            "Retorna vazio quando o oficial estiver indisponível ou em recortes sem referência "
            "oficial, como região ou município individual."
        ),
        expressao=expressao,
        formato=_formato_valor(dados),
    )


def medidas_da_tabela(
    plano: PlanoModelo,
    tabela: TabelaModelo,
    ordens: tuple[ColunaOrdemM, ...],
) -> tuple[MedidaDAX, ...]:
    """Gera as medidas DAX básicas da tabela principal do modelo."""
    if tabela.nome != "Dados":
        return ()

    meta = tabela.recorte.metadata
    if meta.additivity == "non_additive":
        return (_medida_nao_aditiva(tabela, ordens),)

    dims = _dimensoes_selecionadas(tabela)
    todos_com_total = all(_tem_total_publicado(d) for d in dims)
    pode_somar_categorias = bool(dims) and all(
        d.sum_categories and d.total_category_key is not None for d in dims
    )
    regra = meta.regra_temporal
    formato = _formato_valor(tabela)
    nome_t = tabela.nome
    valor_ref = ref_coluna_dax(nome_t, "valor")
    geo_ref = ref_coluna_dax(nome_t, "geography_key")

    if not todos_com_total:
        return (_medida_valor_sem_total(tabela),)

    filtros_total = [
        f"{ref_coluna_dax(nome_t, f'{d.classification_id}_e_total')} = TRUE()" for d in dims
    ]
    medidas: list[MedidaDAX] = [
        MedidaDAX(
            nome="Total oficial",
            descricao=(
                "Soma os valores apenas nas linhas de Total oficial publicado nos períodos "
                "selecionados (exclui estimativas derivadas ou parciais)."
                if regra == "sum"
                else "Valor do último período publicado do contexto apenas nas linhas de Total "
                "oficial publicado (nunca soma períodos)."
            ),
            expressao=_envolver_temporal(nome_t, regra, f"SUM({valor_ref})", filtros_total),
            formato=formato,
        )
    ]

    if pode_somar_categorias:
        filtros_cat = [
            f"{ref_coluna_dax(nome_t, f'{d.classification_id}_e_total')} = FALSE()" for d in dims
        ]
        medidas.append(
            MedidaDAX(
                nome="Soma das categorias",
                descricao=(
                    "Soma os valores por categoria, sem incluir o Total, nos períodos selecionados."
                    if regra == "sum"
                    else "Soma os valores por categoria, sem incluir o Total, no último período "
                    "publicado do contexto."
                ),
                expressao=_envolver_temporal(nome_t, regra, f"SUM({valor_ref})", filtros_cat),
                formato=formato,
            )
        )

    if tabela.recorte.nativo.level == "municipio":
        medidas.append(
            MedidaDAX(
                nome="Municípios com registro",
                descricao=(
                    "Conta cada município uma vez quando houver Total oficial publicado positivo "
                    + (
                        "no período selecionado."
                        if regra == "sum"
                        else "no último período publicado do contexto."
                    )
                ),
                expressao=_envolver_temporal(
                    nome_t,
                    regra,
                    f"DISTINCTCOUNT({geo_ref})",
                    [*filtros_total, f"{valor_ref} > 0"],
                ),
                formato="#,0",
            )
        )

    if plano.comparar_oficiais:
        por_nome = {t.nome: t for t in plano.tabelas}
        oficial_uf = por_nome.get(NOME_OFICIAL_UF)
        oficial_br = por_nome.get(NOME_OFICIAL_BRASIL)
        if oficial_uf is not None and oficial_br is not None:
            medidas.append(_medida_oficial(tabela, oficial_uf, nivel="uf", ordens=ordens))
            medidas.append(_medida_oficial(tabela, oficial_br, nivel="brasil", ordens=ordens))
            medidas.append(_medida_diferenca(tabela, ordens))

    return tuple(medidas)
