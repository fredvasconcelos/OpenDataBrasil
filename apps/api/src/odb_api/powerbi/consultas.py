"""Geração das consultas Power Query M e colunas de ordenação para o .pbit."""

from __future__ import annotations

from dataclasses import dataclass

from odb_api.powerbi.escapes import (
    escapar_identificador_m,
    escapar_texto_m,
    validar_chave_api,
    validar_identificador_api,
    validar_periodo_api,
    validar_servidor,
)
from odb_api.powerbi.modelo import TabelaModelo
from odb_semantics.bi import BiDimensao

NOME_PARAMETRO_SERVIDOR = "Servidor"


@dataclass(frozen=True, slots=True)
class ColunaOrdemM:
    """Coluna auxiliar de ordenação criada na consulta M antes da carga."""

    nome: str
    dimensao: BiDimensao
    coluna_label: str
    coluna_chave: str
    mapa_ordem: tuple[tuple[str, int], ...]
    ordem_nula: int


@dataclass(frozen=True, slots=True)
class ConsultaM:
    """Expressão Power Query M compartilhada entre DataModelSchema e UnappliedChanges."""

    nome: str
    linhas: tuple[str, ...]
    tipo: str
    navegacao: str = "Navigation"

    def anotacoes(self) -> list[dict[str, str]]:
        return [
            {"name": "PBI_NavigationStepName", "value": self.navegacao},
            {"name": "PBI_ResultType", "value": self.tipo},
        ]

    def alteracao(self, lineage_tag: str) -> dict[str, object]:
        base: dict[str, object] = {
            "name": self.nome,
            "lineageTag": lineage_tag,
            "navigationStepName": self.navegacao,
            "text": list(self.linhas),
            "resultType": self.tipo,
        }
        if self.tipo == "Table":
            base["isDirectQuery"] = False
        else:
            base["loadAsTableDisabled"] = True
        return base


def _nome_coluna_ordem(dim_id: str, nomes_existentes: set[str]) -> str:
    candidato = f"_ordem_{dim_id}"
    if candidato not in nomes_existentes:
        return candidato
    sufixo = 1
    while f"{candidato}_{sufixo}" in nomes_existentes:
        sufixo += 1
    return f"{candidato}_{sufixo}"


def colunas_ordem_m(tabela: TabelaModelo) -> tuple[ColunaOrdemM, ...]:
    """Cria colunas M de ordenação a partir de ``categories`` e ``sort_order`` do metadado.

    A posição do Total vem sempre depois de todas as categorias reais e nunca é deduzida
    do texto do rótulo.
    """
    meta = tabela.recorte.metadata
    selecionadas = set(tabela.consulta.dimensions)
    nomes_existentes = {c.nome for c in tabela.colunas}
    resultado: list[ColunaOrdemM] = []

    for dim in meta.dimensions:
        if dim.classification_id not in selecionadas:
            continue
        mapa: dict[str, int] = dict(dim.explorable_categories)
        mapa.update(dim.categories)
        if dim.total_category_key is not None:
            mapa.pop(dim.total_category_key, None)
        if not mapa and dim.total_category_key is None:
            continue
        ordenados = sorted(mapa.items(), key=lambda item: (item[1], item[0]))
        max_ordem = max((ordem for _, ordem in ordenados), default=0)
        if dim.total_category_key is not None:
            ordenados.append((dim.total_category_key, max_ordem + 1))
            ordem_nula = max_ordem + 2
        else:
            ordem_nula = max_ordem + 1
        nome = _nome_coluna_ordem(dim.classification_id, nomes_existentes)
        nomes_existentes.add(nome)
        resultado.append(
            ColunaOrdemM(
                nome=nome,
                dimensao=dim,
                coluna_label=dim.label,
                coluna_chave=f"{dim.classification_id}_category_key",
                mapa_ordem=tuple(ordenados),
                ordem_nula=ordem_nula,
            )
        )
    return tuple(resultado)


def consulta_servidor(servidor: str) -> ConsultaM:
    """Parâmetro M obrigatório com o endereço público do servidor, sem credenciais."""
    url = validar_servidor(servidor)
    expressao = (
        f"{escapar_texto_m(url)} meta "
        '[IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]'
    )
    return ConsultaM(NOME_PARAMETRO_SERVIDOR, (expressao,), "Text")


def _parametros_query(tabela: TabelaModelo) -> str:
    pedido = tabela.consulta
    nivel = validar_identificador_api(pedido.level, "level")
    partes = [f"level = {escapar_texto_m(nivel)}"]

    if pedido.within is not None:
        partes.append(f"within = {escapar_texto_m(validar_chave_api(pedido.within, 'within'))}")
    if pedido.periods:
        periodos = ",".join(validar_periodo_api(p) for p in pedido.periods)
        partes.append(f"periods = {escapar_texto_m(periodos)}")
    if pedido.dimensions:
        dims = ",".join(validar_identificador_api(d, "dimensions") for d in pedido.dimensions)
        partes.append(f"dimensions = {escapar_texto_m(dims)}")
    if pedido.categories:
        cats = ",".join(validar_chave_api(c, "categories") for c in pedido.categories)
        partes.append(f"categories = {escapar_texto_m(cats)}")
    if pedido.grain is not None:
        grao = validar_identificador_api(pedido.grain, "grain")
        partes.append(f"grain = {escapar_texto_m(grao)}")
    if pedido.correction is not None:
        correcao = validar_identificador_api(pedido.correction, "correction")
        partes.append(f"correction = {escapar_texto_m(correcao)}")
    return ", ".join(partes)


def consulta_tabela(tabela: TabelaModelo, ordens: tuple[ColunaOrdemM, ...]) -> ConsultaM:
    """Monta a consulta M Parquet da tabela, incluindo passos de ordenação em M."""
    kpi_id = validar_identificador_api(tabela.consulta.kpi_id, "kpi_id")
    caminho = f"api/v1/kpis/{kpi_id}/dados.parquet"
    parametros = _parametros_query(tabela)

    linhas = [
        "let",
        f"    Fonte = Parquet.Document(Binary.Buffer(Web.Contents({NOME_PARAMETRO_SERVIDOR}, [",
        f"        RelativePath = {escapar_texto_m(caminho)},",
        f"        Query = [{parametros}]",
        "    ])))",
    ]
    anterior = "Fonte"
    for ordem in ordens:
        nome_mapa = escapar_identificador_m(f"_mapa_{ordem.nome}")
        entradas = ", ".join(
            f"{escapar_identificador_m(chave)} = {pos}" for chave, pos in ordem.mapa_ordem
        )
        passo = escapar_identificador_m(ordem.nome)
        ref_chave = (
            f"[{ordem.coluna_chave}]"
            if ordem.coluna_chave.isidentifier()
            else f"[{escapar_identificador_m(ordem.coluna_chave)}]"
        )
        linhas[-1] += ","
        linhas.append(f"    {nome_mapa} = [{entradas}],")
        linhas.append(
            f"    {passo} = Table.AddColumn({anterior}, {escapar_texto_m(ordem.nome)}, "
            f"each if {ref_chave} = null then {ordem.ordem_nula} "
            f"else Record.FieldOrDefault({nome_mapa}, {ref_chave}, {ordem.ordem_nula}), "
            "Int64.Type)"
        )
        anterior = passo
    linhas.extend(["in", f"    {anterior}"])
    return ConsultaM(tabela.nome, tuple(linhas), "Table")
