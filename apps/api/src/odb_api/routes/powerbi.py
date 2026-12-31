"""Download público de modelos Power BI a partir do catálogo do release.

``modelo.pbit`` entrega só o modelo; ``modelo.zip`` embala o mesmo modelo no pacote comum
das exportações (ADR-0068), com LEIA-ME em PDF e metadados. Nenhum dos dois lê observações.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Request, Response

from odb_api import exports
from odb_api.bi_catalog import BiCatalogUnavailableError
from odb_api.display_units import RULE_VERSION, UNCHANGED
from odb_api.export_package import (
    PACKAGE_CONTRACT,
    SITE,
    ArquivoPacote,
    Capa,
    MetadadosPacote,
    data_legivel,
    montar_pacote,
)
from odb_api.flat_schema import FlatColumn
from odb_api.gold import NotFoundError
from odb_api.powerbi import PlanoModelo, TabelaModelo, gerar_pbit, planejar_modelo
from odb_api.powerbi.consultas import colunas_ordem_m
from odb_api.powerbi.medidas import medidas_da_tabela
from odb_api.release import ReleaseContext, ReleaseUnavailableError
from odb_api.routes.common import (
    ERRORS,
    Cats,
    CorrectionQ,
    Ctx,
    Deps,
    Dims,
    GrainQ,
    KpiId,
    Level,
    Periods,
    Within,
    validar_nivel_unico,
)
from odb_api.schemas import ErrorOut
from odb_semantics.bi import BiKpiMetadata, ConferenciaIndicador, FlatRequest, RecorteBi
from odb_semantics.geography import LEVELS_BY_ID

router = APIRouter(prefix="/api/v1", tags=["dados"])
TIPO_PBIT = "application/octet-stream"
TIPO_ZIP = "application/zip"

_GRAOS = {"mes": "mês", "trimestre": "trimestre", "semestre": "semestre", "ano": "ano"}
_NIVEIS_CONFERENCIA = {"uf": "UF", "regiao": "Grande Região", "brasil": "Brasil"}
_TIPOS = {
    "UInt32": "inteiro",
    "Int32": "inteiro",
    "Int64": "inteiro",
    "Float64": "decimal",
    "String": "texto",
    "Boolean": "lógico",
    "Date": "data",
}
_CLASSES = {
    "soma_confere": "A soma dos municípios confere com o valor oficial.",
    "soma_diverge": "A soma dos municípios diverge do valor oficial.",
    "nao_somavel": "O indicador não é somável entre territórios.",
    "sem_municipio": "O indicador não tem dados por município.",
}


def _respostas(tipo: str, descricao: str) -> dict[int | str, dict[str, Any]]:
    """Respostas documentadas, iguais para o modelo solto e para o pacote."""
    return {
        200: {
            "description": descricao,
            "content": {tipo: {"schema": {"type": "string", "format": "binary"}}},
            "headers": {
                nome: {"schema": {"type": "string"}}
                for nome in (
                    "Content-Disposition",
                    "X-ODB-Release",
                    "X-ODB-KPI",
                    "X-ODB-Format",
                    "Cache-Control",
                )
            },
        },
        400: {"model": ErrorOut, "description": "Chave enviada no endereço"},
        404: ERRORS[404],
        422: ERRORS[422],
        429: ERRORS[429],
        503: {"model": ErrorOut, "description": "Release ou catálogo de BI indisponível"},
    }


@dataclass(frozen=True, slots=True)
class _Modelo:
    """Modelo pronto e o que o descreve."""

    recorte: RecorteBi
    plano: PlanoModelo
    nome: str  # sem extensão
    pbit: bytes


def _gerar(request: Request, d: Deps, ctx: ReleaseContext, pedido: FlatRequest) -> _Modelo:
    validar_nivel_unico(request)
    catalogo = d.bi_catalog
    if catalogo is None:
        raise ReleaseUnavailableError("Catálogo de BI indisponível.")
    try:
        recorte = catalogo.resolver(ctx.release_id, pedido)
        plano = planejar_modelo(recorte, resolver=catalogo.resolver)
    except BiCatalogUnavailableError as exc:
        raise ReleaseUnavailableError("Catálogo de BI indisponível.") from exc
    # O grão entra no nome: modelos de grãos diferentes não se sobrescrevem no download.
    nome = f"{pedido.kpi_id}_{pedido.level}"
    if pedido.grain:
        nome += f"_{pedido.grain}"
    return _Modelo(recorte, plano, nome, gerar_pbit(plano, servidor=d.settings.externa_url))


def _resposta(
    conteudo: bytes, tipo: str, arquivo: str, ctx: ReleaseContext, kpi_id: str
) -> Response:
    return Response(
        conteudo,
        media_type=tipo,
        headers={
            "Content-Disposition": f'attachment; filename="{arquivo}"',
            "X-ODB-Release": ctx.release_id,
            "X-ODB-KPI": kpi_id,
            "X-ODB-Format": "pbit",
        },
    )


@router.get(
    "/kpis/{kpi_id}/modelo.pbit",
    summary="Modelo Power BI de um KPI",
    response_class=Response,
    responses=_respostas(TIPO_PBIT, "Modelo Power BI sem dados nem credenciais"),
)
def modelo_pbit(
    request: Request,
    d: Deps,
    ctx: Ctx,
    kpi_id: KpiId,
    level: Level,
    dims: Dims,
    cats: Cats,
    periods: Periods,
    within: Within = None,
    grain: GrainQ = None,
    correction: CorrectionQ = None,
) -> Response:
    """O download é público. A atualização dos dados no Power BI exige chave da API."""
    pedido = FlatRequest(
        kpi_id=kpi_id,
        level=level,
        within=within,
        periods=tuple(periods),
        dimensions=tuple(dims),
        categories=tuple(cats),
        grain=grain,
        correction=correction,
    )
    modelo = _gerar(request, d, ctx, pedido)
    return _resposta(modelo.pbit, TIPO_PBIT, f"{modelo.nome}.pbit", ctx, kpi_id)


@router.get(
    "/kpis/{kpi_id}/modelo.zip",
    summary="Pacote do modelo Power BI de um KPI",
    response_class=Response,
    responses=_respostas(TIPO_ZIP, "ZIP com o modelo Power BI, LEIA-ME em PDF e metadados"),
)
def modelo_zip(
    request: Request,
    d: Deps,
    ctx: Ctx,
    kpi_id: KpiId,
    level: Level,
    dims: Dims,
    cats: Cats,
    periods: Periods,
    within: Within = None,
    grain: GrainQ = None,
    correction: CorrectionQ = None,
) -> Response:
    """O mesmo modelo de ``modelo.pbit``, com instruções e metadados. O download é público."""
    pedido = FlatRequest(
        kpi_id=kpi_id,
        level=level,
        within=within,
        periods=tuple(periods),
        dimensions=tuple(dims),
        categories=tuple(cats),
        grain=grain,
        correction=correction,
    )
    modelo = _gerar(request, d, ctx, pedido)
    pacote = _metadados(d, ctx, modelo)
    conteudo = montar_pacote(
        [ArquivoPacote(f"{modelo.nome}.pbit", modelo.pbit, "Modelo do Power BI, sem dados.")],
        pacote,
    )
    return _resposta(conteudo, TIPO_ZIP, f"{modelo.nome}_powerbi.zip", ctx, kpi_id)


# ------------------------------------------------------------------ metadados do pacote


@dataclass(frozen=True, slots=True)
class _Fonte:
    """Fonte oficial e licença do indicador, como estão no catálogo."""

    texto: str
    licenca: str
    licenca_url: str | None
    registro: dict[str, Any]


def _fonte(d: Deps, indicador: dict[str, Any]) -> _Fonte:
    dataset_id = indicador.get("dataset_id")
    achados = d.catalog.datasets(dataset_id) if dataset_id else []
    dataset = achados[0] if achados else {}
    origem = next(
        (s for s in d.catalog.sources() if s["source_id"] == dataset.get("source_id")), {}
    )
    produtor = " — ".join(
        str(parte)
        for parte in (
            origem.get("institution_acronym") or origem.get("institution_name"),
            origem.get("name"),
        )
        if parte
    )
    tabela = indicador.get("source_table_id")
    texto = ", ".join(p for p in (produtor, f"tabela {tabela}" if tabela else "") if p)
    nome = dataset.get("license_name") or dataset.get("license_id")
    licenca = ". ".join(
        str(parte).rstrip(".") for parte in (nome, dataset.get("conditions")) if parte
    )
    return _Fonte(
        texto=texto or "Fonte não informada no catálogo",
        licenca=f"{licenca}." if licenca else "Licença não informada no catálogo.",
        licenca_url=dataset.get("license_url"),
        registro={
            "source_id": dataset_id,
            "produtor": produtor or None,
            "url": dataset.get("reference_url") or indicador.get("reference_url"),
            "secao": f"tabela {tabela}" if tabela else None,
            "afirmacao": "Fonte do indicador do modelo",
            "licenca": nome,
        },
    )


def _numero(texto: str) -> str:
    """Decimal exato da conferência com vírgula, sem passar por float."""
    return texto.replace(".", ",")


def _conferencia(conferencia: ConferenciaIndicador | None) -> list[str]:
    """Uma frase por nível conferido, com os números do catálogo de BI."""
    if conferencia is None:
        return []
    frases = []
    for nivel, rotulo in _NIVEIS_CONFERENCIA.items():
        r = conferencia.niveis.get(nivel)  # type: ignore[call-overload]
        if r is None:
            continue
        frases.append(
            f"Conferência por {rotulo}: {r.linhas_iguais} de {r.linhas_comparadas} linhas "
            f"iguais; diferença líquida {_numero(r.diferenca_liquida)}; diferença absoluta "
            f"{_numero(r.diferenca_absoluta)}; {r.oficiais_indisponiveis_com_valor_municipal} "
            "sem valor oficial mas com valor municipal; "
            f"{r.linhas_municipais_incompletas} com municípios incompletos."
        )
    return frases


def _nivel(level: str) -> str:
    found = LEVELS_BY_ID.get(level)
    return found.name if found else level


def _consulta(tabela: TabelaModelo) -> str:
    """Endereço dos dados que a tabela baixa ao atualizar, sem chave."""
    pedido = tabela.consulta
    parametros = {
        "level": pedido.level,
        "within": pedido.within,
        "periods": ",".join(pedido.periods),
        "dimensions": ",".join(pedido.dimensions),
        "categories": ",".join(pedido.categories),
        "grain": pedido.grain,
        "correction": pedido.correction,
    }
    consulta = urlencode({k: v for k, v in parametros.items() if v}, safe=",:")
    return f"/api/v1/kpis/{pedido.kpi_id}/dados.parquet?{consulta}"


def _medidas(plano: PlanoModelo) -> list[str]:
    return [
        f"Medida {m.nome}: {m.descricao}"
        for tabela in plano.tabelas
        for m in medidas_da_tabela(plano, tabela, colunas_ordem_m(tabela))
    ]


def _como_usar(plano: PlanoModelo, servidor: str) -> list[str]:
    passos = [
        "Extraia o arquivo .pbit do ZIP e abra no Power BI Desktop.",
        f"Confirme o parâmetro Servidor: {servidor}",
        "Quando o Power BI pedir a credencial, escolha Básica. A senha é a sua chave da API; "
        "o usuário pode ser qualquer texto.",
        f"Crie a chave em Minhas chaves: {SITE}/conta/chaves",
        "A chave não está neste arquivo. O modelo também não traz dados: eles são baixados "
        "quando você atualiza.",
    ]
    if plano.comparar_oficiais:
        passos.append(
            "O modelo traz os municípios (tabela Dados) e, ao lado, o valor oficial por UF "
            "(OficialUF) e do Brasil (OficialBrasil). A medida Diferença para o oficial mostra "
            "quanto a soma dos municípios difere."
        )
    elif plano.classe == "soma_confere" and all(
        t.consulta.level == "municipio" for t in plano.tabelas
    ):
        passos.append(
            "Como a soma dos municípios confere com o oficial, o modelo traz o nível municipal, "
            "com a hierarquia Região, UF e Território."
        )
    passos += _medidas(plano)
    passos.append("Valor vazio nunca é zero. O motivo está na coluna status.")
    return passos


def _colunas(plano: PlanoModelo) -> list[FlatColumn]:
    """Colunas do arquivo plano usadas pelas tabelas do modelo, sem repetir."""
    vistas: dict[str, FlatColumn] = {}
    for tabela in plano.tabelas:
        for coluna in tabela.colunas:
            vistas.setdefault(coluna.nome, coluna)
    return list(vistas.values())


def _filtros(pedido: FlatRequest, ficha: BiKpiMetadata) -> list[tuple[str, str]]:
    rotulos = {d.classification_id: d.label for d in ficha.dimensions}
    filtros = [("Nível pedido", _nivel(pedido.level))]
    if pedido.within:
        filtros.append(("Recorte territorial", pedido.within))
    filtros.append(("Períodos", ", ".join(pedido.periods) or "Todos os publicados"))
    if pedido.grain:
        filtros.append(("Grão de tempo", _GRAOS[pedido.grain]))
    if pedido.dimensions:
        nomes = ", ".join(rotulos.get(c, c) for c in pedido.dimensions)
        filtros.append(("Detalhamentos", nomes))
    if pedido.categories:
        filtros.append(("Categorias", ", ".join(pedido.categories)))
    if pedido.correction:
        filtros.append(("Correção de preços", pedido.correction))
    return filtros


def _metadados(d: Deps, ctx: ReleaseContext, modelo: _Modelo) -> MetadadosPacote:
    recorte, plano = modelo.recorte, modelo.plano
    pedido = recorte.publico
    indicador = d.gold.indicators(ctx).get(recorte.metadata.indicator_id)
    if indicador is None:
        raise ReleaseUnavailableError("Catálogo de BI indisponível.")
    try:
        titulo = d.kpis.kpi(ctx, pedido.kpi_id).label
    except NotFoundError:
        titulo = str(indicador.get("name") or pedido.kpi_id)
    fonte = _fonte(d, indicador)
    gerado_em = datetime.now(UTC).isoformat()
    conferencia = recorte.conferencia
    frases = _conferencia(conferencia)
    classe = _CLASSES.get(plano.classe or "")
    avisos = [*plano.limitacoes]
    if classe:
        avisos.append(classe)
    if frases:
        avisos += ["Conferência do indicador inteiro no release, não só deste recorte.", *frases]
    if recorte.metadata.serie_classification_id:
        avisos.append(
            "Série unificada: a tabela de origem muda ao longo do tempo. A coluna fase diz "
            "de qual fase vem cada linha."
        )
    tabelas = ", ".join(f"{t.nome} ({_nivel(t.consulta.level)})" for t in plano.tabelas)
    capa = Capa(
        titulo=titulo,
        subtitulo=f"Modelo do Power BI · {_nivel(pedido.level)}",
        resumo=[
            "Modelo do Power BI sem dados e sem chave. Ele baixa os dados da API quando é "
            "atualizado.",
            f"Tabelas do modelo: {tabelas}.",
        ],
        fonte=fonte.texto,
        licenca=fonte.licenca,
        licenca_url=fonte.licenca_url,
        # Mesmo formato da citação das exportações (exports._citation, ADR-0068).
        citacao=f"{fonte.texto.rstrip('.')}. Dados obtidos via Open Data Brasil ({SITE}), "
        f"release {ctx.release_id[:8]}, em {data_legivel(gerado_em).split()[0]}.",
        release_id=ctx.release_id,
        gerado_em=gerado_em,
        filtros=_filtros(pedido, recorte.metadata),
        avisos=avisos,
        como_usar=_como_usar(plano, d.settings.externa_url),
    )
    dicionario = [
        {
            "campo": c.nome,
            "tipo": f"{_TIPOS[c.tipo]} ({c.tipo})",
            "definicao": exports._column_definition(c.nome),
            "fonte": "Open Data Brasil — contrato de exportação",
        }
        for c in _colunas(plano)
    ]
    metodos = []
    if conferencia is not None:
        metodos.append(
            {
                "method_id": "conferencia_municipios",
                "tipo": "conferencia_soma_municipal",
                "definicao": classe or "Indicador sem classificação na conferência.",
                "metodo": " ".join(frases) or "Sem níveis comparados neste release.",
                "universo": "Todas as linhas publicadas do indicador no release",
                "limites": "Não se refere só ao recorte deste modelo.",
            }
        )
    proveniencia = [
        ("release", ctx.release_id),
        *(
            (
                f"tabela {t.nome}",
                f"{_nivel(t.consulta.level)}; GET {_consulta(t)}",
            )
            for t in plano.tabelas
        ),
        ("servidor", d.settings.externa_url),
        ("contrato", PACKAGE_CONTRACT),
        ("gerado em", data_legivel(gerado_em)),
        ("regra de exibição", f"{RULE_VERSION} (ADR-0047). {UNCHANGED}"),
    ]
    return MetadadosPacote(
        capa=capa,
        dicionario=dicionario,
        fontes=[fonte.registro],
        metodos=metodos,
        proveniencia=proveniencia,
        extras={
            "release": {"release_id": ctx.release_id},
            "indicador": {k: indicador.get(k) for k in ("indicator_id", "unit", "source_table_id")},
            "conferencia": asdict(conferencia) if conferencia is not None else None,
            "modelo": {
                "classe": plano.classe,
                "tabelas": [t.nome for t in plano.tabelas],
                "limitacoes": list(plano.limitacoes),
            },
        },
    )
