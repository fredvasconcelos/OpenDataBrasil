from __future__ import annotations

from odb_orchestration.profiles.reproducao import diferencas_de_schema


def test_campo_novo_com_valor_padrao_e_compativel() -> None:
    ref = {"itens": [{"id": "a", "n": 1}]}
    nosso = {"itens": [{"id": "a", "n": 1, "novo": None, "lista": []}]}
    dif = diferencas_de_schema(ref, nosso)
    assert dif["faltantes"] == dif["diferentes"] == []
    assert dif["novos"] == {
        ".itens[].novo": {"ocorrencias": 1, "nao_padrao": 0},
        ".itens[].lista": {"ocorrencias": 1, "nao_padrao": 0},
    }


def test_valor_diferente_falta_e_campo_novo_preenchido_sao_acusados() -> None:
    ref = {"a": 1, "b": [1, 2], "c": "x"}
    nosso = {"a": 2, "b": [1], "d": "preenchido"}
    dif = diferencas_de_schema(ref, nosso)
    assert dif["faltantes"] == [".c"]
    assert set(dif["diferentes"]) == {".a", ".b (tamanho)"}
    assert dif["novos"][".d"]["nao_padrao"] == 1
