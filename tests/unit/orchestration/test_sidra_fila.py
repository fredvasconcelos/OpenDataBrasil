"""Regras e lotes da fila SIDRA (E1 a E3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from odb_orchestration.sidra_fila import Regras, lotes

CONFIG = Path(__file__).resolve().parents[3] / "configs/orchestration/sidra.toml"


def test_regras_do_repositorio_sao_as_da_tranche_23() -> None:
    r = Regras.carregar(CONFIG)
    assert (r.max_tabelas, r.max_celulas, r.max_celulas_tabela) == (5, 400_000, 2_000_000)
    assert (r.ano_inicial, r.max_periodos) == (1991, 2000)
    # 20 notas no arquivo; duas coincidem depois da normalização de espaços.
    assert len(r.notas_seguras) == 19
    assert set(r.retidas) == {"10440", "557", "1144", "1168"}
    assert r.presentes_extras == {"6749", "7459"}
    assert r.niveis["8502"] == {"1", "2"}


def test_tabela_em_duas_retencoes_e_erro(tmp_path: Path) -> None:
    texto = CONFIG.read_text(encoding="utf-8") + (
        '\n[[retidas]]\ntabelas = ["557"]\nmotivo = "outra"\n'
    )
    caminho = tmp_path / "sidra.toml"
    caminho.write_text(texto, encoding="utf-8")
    with pytest.raises(ValueError, match="557"):
        Regras.carregar(caminho)


def test_lotes_respeitam_orcamento_e_lote_proprio() -> None:
    r = Regras.carregar(CONFIG)
    elegiveis = [
        {"table": "1", "cells": 150_000},
        {"table": "2", "cells": 150_000},
        {"table": "3", "cells": 150_000},
        {"table": "4", "cells": 10},
        {"table": "9", "cells": 2_100_000, "own_batch": True},
        {"table": "8", "cells": 2_200_000, "own_batch": True},
    ]
    saida = [[e["table"] for e in lote] for lote in lotes(elegiveis, r)]
    assert saida == [["4", "1", "2"], ["3"], ["9"], ["8"]]
