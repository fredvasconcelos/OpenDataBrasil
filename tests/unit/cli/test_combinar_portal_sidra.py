"""Confere a lista de tabelas cobertas pela sucessora (D-12a do plano de merge SIDRA)."""

from __future__ import annotations

import importlib.util
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[3]
SCRIPT = ROOT / "infrastructure/scripts/combinar_portal_sidra.py"
SPEC = importlib.util.spec_from_file_location("combinar_portal_sidra", SCRIPT)
assert SPEC is not None
assert SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

APROVADAS = ROOT / "configs/catalog/tabelas-substituidas.toml"


def escreve(tmp_path: Path, corpo: str) -> str:
    arquivo = tmp_path / "substituidas.toml"
    arquivo.write_text(corpo, encoding="utf-8")
    return str(arquivo)


def entrada(tabela: str, sucessora: str, **extra: str) -> str:
    campos = {
        "tabela": tabela,
        "sucessora": sucessora,
        "link_oficial": f"https://sidra.ibge.gov.br/tabela/{tabela}",
        "aprovada_em": "2026-12-07",
        **extra,
    }
    linhas = "\n".join(f'{k} = "{v}"' for k, v in campos.items() if v)
    return f"[[tabelas]]\n{linhas}\n"


def test_lista_aprovada_em_07_12() -> None:
    lista = MODULE.load_superseded(str(APROVADAS))
    # 4 aprovadas na M2, 44 da revisão das cobertas (revisao-cobertas/revisao.csv) e 7
    # antigas da PIM-PF e da PMS cujo conteúdo exclusivo entra como descontinuado pela
    # versão mais longa da mesma série (ADR-0053, D-R4).
    assert len(lista) == 55
    assert {"3650", "3653", "6663", "3839", "3840", "3841", "3842"} <= set(lista)
    assert {"9395": "1094", "915": "7524", "3652": "8886", "7980": "8886"}.items() <= (
        lista.items()
    )
    assert lista["5800"] == "6904"
    # 73 e 1762 não são cobertas (conteúdo exclusivo) e não podem estar na lista; as
    # versões descontinuadas que levam o conteúdo exclusivo também não.
    assert not {"73", "1762", "3323", "2720", "7511", "8159", "6442", "1264"} & set(lista)
    dados = tomllib.loads(APROVADAS.read_text(encoding="utf-8"))
    for linha in dados["tabelas"]:
        assert linha["evidencia"]
        assert linha["motivo"]
        assert linha["link_oficial"].endswith(f"/tabela/{linha['tabela']}")


def test_sem_arquivo_nada_sai() -> None:
    assert MODULE.load_superseded(None) == {}


@pytest.mark.parametrize(
    "corpo",
    [
        entrada("9395", "9395"),
        entrada("t9395", "1094"),
        entrada("9395", "1094") + entrada("9395", "1095"),
        entrada("9395", "1094", aprovada_em=""),
        entrada("9395", "1094", link_oficial=""),
        entrada("9395", "1094") + entrada("1094", "2000"),
    ],
    ids=["mesma", "nao_numerica", "repetida", "sem_aprovacao", "sem_link", "cadeia"],
)
def test_recusa_lista_invalida(tmp_path: Path, corpo: str) -> None:
    with pytest.raises(SystemExit):
        MODULE.load_superseded(escreve(tmp_path, corpo))


def test_tabela_do_kpi_nativo() -> None:
    assert MODULE.native_table("sidra_t9395_v151") == "9395"
    assert MODULE.native_table("populacao_estimada") is None
    assert MODULE.native_table("sidra_t9395_v151_x") is None
    assert MODULE.native_table("sidra_t8688_v11623_m56726") == "8688"  # medida por categoria


def test_percentual_oficial_tem_objetivo_explicito_sem_reescrever_origem() -> None:
    kpi = {"label": "População residente"}
    indicator = {
        "unit": "%",
        "name": "População residente",
        "caveats": ["Percentual oficial publicado pelo SIDRA (D-5); valor e denominador da fonte."],
    }
    assert MODULE.native_measure_label(kpi, indicator) == "Percentual oficial: População residente"
    assert indicator["name"] == "População residente"
    assert kpi["label"] == "População residente"
    assert MODULE.native_measure_label(kpi, {"unit": "%"}) == "População residente"
    assert (
        MODULE.native_measure_label({"label": "Percentual de pessoas"}, indicator)
        == "Percentual de pessoas"
    )



def test_nome_oficial_que_ja_identifica_percentual_nao_recebe_prefixo_redundante() -> None:
    label = "População residente - percentual do total geral"
    indicator = {"unit": "%", "caveats": ["Percentual oficial publicado pelo SIDRA (D-5);"]}
    assert MODULE.native_measure_label({"label": label}, indicator) == label
