"""Casca de demonstração do gerador genérico de modelos Power BI (.pbit).

Monta dois recortes de exemplo sintéticos a partir dos metadados do contrato
(seções 4.3 e 12.1) e delega o planejamento e a gravação do pacote a
``odb_api.powerbi``. Não busca dados nem guarda credenciais.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NoReturn

from odb_api.powerbi import PlanoModelo, gerar_pbit, planejar_modelo
from odb_semantics.bi import (
    BiDimensao,
    BiKpiMetadata,
    ConferenciaIndicador,
    FlatRequest,
    RecorteBi,
)

RELEASE_EXEMPLO = "release-exemplo-sintetico"
SERVIDOR_PADRAO = "http://127.0.0.1:8010"
_NIVEIS_PADRAO = ("brasil", "regiao", "uf", "municipio")

_SEXO_SINESP = BiDimensao(
    classification_id="sexosinesp",
    label="Sexo",
    partition_id="sexo",
    total_category_key="sexosinesp:T",
    categories={
        "sexosinesp:masculino": 1,
        "sexosinesp:feminino": 2,
        "sexosinesp:nao-informado": 3,
    },
    explorable_categories={},
    parent_category_key={
        "sexosinesp:masculino": "sexosinesp:T",
        "sexosinesp:feminino": "sexosinesp:T",
        "sexosinesp:nao-informado": "sexosinesp:T",
    },
    levels=(),
    sum_categories=True,
    total_published=True,
)

_ABRANGENCIA_SINESP = BiDimensao(
    classification_id="abrangsinesp",
    label="Abrangência",
    partition_id="categorias",
    total_category_key="abrangsinesp:T",
    categories={"abrangsinesp:estadual": 1},
    explorable_categories={},
    parent_category_key={"abrangsinesp:estadual": "abrangsinesp:T"},
    levels=(),
    sum_categories=True,
    total_published=True,
)

META_SINESP = BiKpiMetadata(
    indicator_id="sinesp_homicidio_doloso",
    additivity="additive",
    time_aggregation="sum",
    regra_temporal="sum",
    time_grains=("mes", "trimestre", "semestre", "ano"),
    levels=_NIVEIS_PADRAO,
    periods_by_level={nivel: ("2024M01", "2024M02") for nivel in _NIVEIS_PADRAO},
    dimensions=(_SEXO_SINESP, _ABRANGENCIA_SINESP),
    exclusive_dimensions=True,
    crossed=(("sexosinesp", "abrangsinesp"),),
    crossed_levels=_NIVEIS_PADRAO,
    corrections=(),
    tipo_valor="Int64",
    serie_classification_id=None,
)

_SEXO_CENSO = BiDimensao(
    classification_id="c2",
    label="Sexo",
    partition_id="sexo",
    total_category_key="c2:6794",
    categories={"c2:4": 1, "c2:5": 2},
    explorable_categories={},
    parent_category_key={"c2:4": "c2:6794", "c2:5": "c2:6794"},
    levels=(),
    sum_categories=True,
    total_published=True,
)

_IDADE_C287_CATEGORIAS = {
    "c287:93070": 1,
    "c287:93084": 19,
    "c287:93085": 25,
    "c287:93086": 31,
    "c287:93087": 37,
    "c287:93088": 43,
    "c287:93089": 49,
    "c287:93090": 55,
    "c287:93091": 61,
    "c287:93092": 67,
    "c287:93093": 73,
    "c287:93094": 79,
    "c287:93095": 85,
    "c287:93096": 91,
    "c287:93097": 97,
    "c287:93098": 103,
    "c287:49108": 109,
    "c287:49109": 115,
    "c287:60040": 121,
    "c287:60041": 127,
    "c287:6653": 133,
}

_IDADE_CENSO = BiDimensao(
    classification_id="c287",
    label="Idade",
    partition_id="grupos_quinquenais",
    total_category_key="c287:100362",
    categories=_IDADE_C287_CATEGORIAS,
    explorable_categories={},
    parent_category_key=dict.fromkeys(_IDADE_C287_CATEGORIAS, "c287:100362"),
    levels=(),
    sum_categories=True,
    total_published=True,
)

META_POPULACAO = BiKpiMetadata(
    indicator_id="censo_populacao_cor_raca_sexo",
    additivity="additive",
    time_aggregation=None,
    regra_temporal="last",
    time_grains=("ano",),
    levels=_NIVEIS_PADRAO,
    periods_by_level={nivel: ("2010", "2022") for nivel in _NIVEIS_PADRAO},
    dimensions=(_SEXO_CENSO, _IDADE_CENSO),
    exclusive_dimensions=False,
    crossed=(),
    crossed_levels=(),
    corrections=(),
    tipo_valor="Int64",
    serie_classification_id=None,
)

_PEDIDO_SINESP = FlatRequest(
    kpi_id="sinesp_homicidio_doloso",
    level="municipio",
    dimensions=("sexosinesp",),
)

_PEDIDO_POPULACAO = FlatRequest(
    kpi_id="populacao_sexo_idade",
    level="municipio",
    dimensions=("c2", "c287"),
)

# Classes sintéticas de demonstração; os contadores reais vêm da conferência na Fábrica.
SINESP = RecorteBi(
    release_id=RELEASE_EXEMPLO,
    publico=_PEDIDO_SINESP,
    nativo=_PEDIDO_SINESP,
    metadata=META_SINESP,
    conferencia=ConferenciaIndicador(classe="soma_diverge", niveis={}),
)

POPULACAO = RecorteBi(
    release_id=RELEASE_EXEMPLO,
    publico=_PEDIDO_POPULACAO,
    nativo=_PEDIDO_POPULACAO,
    metadata=META_POPULACAO,
    conferencia=ConferenciaIndicador(classe="soma_confere", niveis={}),
)

RECORTES: dict[str, RecorteBi] = {"sinesp": SINESP, "populacao": POPULACAO}


def _resolver_exemplo(base: RecorteBi, release_id: str, pedido: FlatRequest) -> RecorteBi:
    if release_id != base.release_id:
        raise ValueError("Release desconhecido no exemplo.")
    if pedido.kpi_id != base.publico.kpi_id:
        raise ValueError("KPI desconhecido no exemplo.")
    if pedido.level not in base.metadata.levels:
        raise ValueError(f"Nível indisponível no exemplo: {pedido.level}")
    return replace(base, publico=pedido, nativo=pedido)


def planejar_exemplo(nome: str) -> PlanoModelo:
    """Planeja um dos recortes de demonstração usando ``odb_api.powerbi``."""
    base = RECORTES[nome]
    return planejar_modelo(
        base,
        resolver=lambda release_id, pedido: _resolver_exemplo(base, release_id, pedido),
    )


def gerar_exemplo(nome: str, *, servidor: str = SERVIDOR_PADRAO) -> bytes:
    """Gera o conteúdo binário de um ``.pbit`` de demonstração."""
    return gerar_pbit(planejar_exemplo(nome), servidor=servidor)


class _Argumentos(argparse.ArgumentParser):
    """Mantém as mensagens em português mesmo sem tradução local do argparse."""

    def error(self, message: str) -> NoReturn:
        self.exit(2, f"Argumentos inválidos. Use {self.prog} --saida ARQUIVO.\n")


def main() -> None:
    """Grava o recorte de exemplo escolhido somente no caminho indicado."""
    parser = _Argumentos(
        description=(
            "Gera um modelo do Power BI de demonstração via odb_api.powerbi.\n"
            "Uso: %(prog)s [--recorte sinesp|populacao] [--servidor URL] --saida ARQUIVO"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False,
        allow_abbrev=False,
        usage=argparse.SUPPRESS,
    )
    grupo = parser.add_argument_group("Opções")
    grupo.add_argument("-h", "--ajuda", "--help", action="help", help="Mostra esta ajuda.")
    grupo.add_argument(
        "--saida", type=Path, required=True, metavar="ARQUIVO", help="Destino .pbit."
    )
    grupo.add_argument(
        "--recorte",
        choices=sorted(RECORTES),
        default="sinesp",
        help=(
            "sinesp: homicídio doloso por município e sexo (classe soma_diverge); "
            "populacao: população por município, sexo e idade (classe soma_confere)."
        ),
    )
    grupo.add_argument(
        "--servidor",
        default=SERVIDOR_PADRAO,
        metavar="URL",
        help="Origem pública da API externa, sem caminho, query ou credenciais.",
    )
    argumentos = parser.parse_args()
    saida: Path = argumentos.saida
    try:
        conteudo = gerar_exemplo(argumentos.recorte, servidor=argumentos.servidor)
    except ValueError as erro:
        parser.exit(2, f"{erro}\n")
    try:
        saida.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=saida.parent) as pasta:
            temporario = Path(pasta) / saida.name
            temporario.write_bytes(conteudo)
            temporario.replace(saida)
    except OSError as erro:
        parser.exit(1, f"Não foi possível gravar {saida} (erro {erro.errno}).\n")
    print(f"Modelo gerado em {saida} ({len(conteudo)} bytes).")


if __name__ == "__main__":
    main()
