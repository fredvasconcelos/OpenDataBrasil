"""E8: conferência do pacote, preservação das famílias e comparação com a referência."""

from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from odb_orchestration.checks import AvisosConhecidos
from odb_orchestration.model import ContratoError
from odb_orchestration.profiles import pacote
from odb_orchestration.runner import Contexto
from odb_orchestration.store import EstadoExecucao

NOSSO = "11111111-1111-4111-8111-111111111111"
DELES = "22222222-2222-4222-8222-222222222222"


def _ctx(tmp_path: Path, etapa: str, **parametros: Any) -> Contexto:
    pasta = tmp_path / "exec"
    ctx = Contexto(
        pasta,
        "exec-1",
        parametros,
        EstadoExecucao(pasta, "exec-1", "teste"),
        AvisosConhecidos({}),
        saidas={
            "registrar_release": {"release_id": NOSSO},
            "verificar_integral": {"polars_indicadores": 2},
        },
    )
    ctx.etapa_atual = etapa
    return ctx


def _resultados(ctx: Contexto) -> dict[str, str]:
    return {c["id"]: c["resultado"] for c in ctx.estado.dados["checagens"]}


def _camadas(pasta: Path, release: str, instante: str) -> None:
    """Pacote mínimo: duas camadas, os três registros e o manifesto."""
    pasta.mkdir(parents=True)
    arquivos = {
        "shell.json": json.dumps(
            {"release_id": release, "generated_at": instante, "temas": ["a"]}
        ).encode(),
        "themes/a.json": b'{"kpis":[1,2]}',
    }
    for nome, dados in arquivos.items():
        (pasta / nome).parent.mkdir(parents=True, exist_ok=True)
        (pasta / nome).write_bytes(dados)
    indice = gzip.compress(json.dumps({"coverage": {"x": 1, "y": 2}}).encode(), mtime=0)
    registros = {
        "indice-metadados.json.gz": indice,
        "familias.json": json.dumps({"release": release}).encode(),
        "series-unificadas.json": json.dumps({"release_id": release}).encode(),
    }
    for nome, dados in registros.items():
        (pasta / nome).write_bytes(dados)
        (pasta / (nome + ".sha256")).write_text(hashlib.sha256(dados).hexdigest() + "\n")
    manifesto = {
        "schema": "odb-catalogo/1",
        "release_id": release,
        "generated_at": instante,
        "files": {
            n: {"sha256": hashlib.sha256(d).hexdigest(), "bytes": len(d)}
            for n, d in arquivos.items()
        },
    }
    (pasta / "manifest.json").write_text(json.dumps(manifesto))


def test_conferencia_aprova_pacote_integro_e_reprova_arquivo_alterado(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, "conferir_pacote")
    pasta = ctx.pasta / "catalogo" / NOSSO
    _camadas(pasta, NOSSO, "2026-12-20T10:00:00+00:00")
    out = pacote.conferir_pacote(ctx)
    assert out == {"arquivos_no_manifesto": 2, "indicadores": 2}
    assert set(_resultados(ctx).values()) == {"pass"}

    (pasta / "themes/a.json").write_bytes(b'{"kpis":[1,3]}')
    (pasta / "familias.json").write_text("{}")
    ctx.estado.limpar_checagens("conferir_pacote")
    pacote.conferir_pacote(ctx)
    r = _resultados(ctx)
    assert r["pacote.manifesto.arquivos"] == "fail"
    assert r["pacote.registro.familias.json"] == "fail"
    assert r["pacote.registro.series-unificadas.json"] == "pass"


def test_comparacao_ignora_so_release_e_instante(tmp_path: Path) -> None:
    referencia = tmp_path / "ref" / DELES
    _camadas(referencia, DELES, "2026-12-13T09:07:32+00:00")
    integ = tmp_path / "integ"
    ctx = _ctx(
        tmp_path,
        "comparar_pacote",
        referencia_pacote=str(referencia),
        referencia_integracao=str(integ),
    )
    _camadas(ctx.pasta / "catalogo" / NOSSO, NOSSO, "2026-12-20T16:00:00+00:00")
    # Artefatos intermediários: iguais aos da referência, com o release trocado.
    pares = {
        "portal/portal-combinado.json": "portal/portal-combinado.json",
        "portal/panorama-combinado.json": "portal/panorama-combinado.json",
        "portal/relatorio.json": "portal/relatorio.json",
        "navegacao-com-familias.json": "navegacao/navegacao-com-familias.json",
        "familias/registro.json": "familias/registro.json",
        "rotulos-relatorio.json": "evidencias/camadas/rotulos-relatorio.json",
        "prova-identidades.json": "evidencias/familias/prova-identidades.json",
    }
    for ref_nome, nosso_nome in pares.items():
        for raiz, rid in ((integ, DELES), (ctx.pasta, NOSSO)):
            (raiz / (ref_nome if raiz == integ else nosso_nome)).parent.mkdir(
                parents=True, exist_ok=True
            )
            (raiz / (ref_nome if raiz == integ else nosso_nome)).write_text(
                json.dumps({"release": rid})
            )
    out = pacote.comparar_pacote(ctx)
    assert out["diferentes"] == []
    assert out["release_referencia"] == DELES
    assert set(_resultados(ctx).values()) == {"pass"}

    (ctx.pasta / "catalogo" / NOSSO / "themes/a.json").write_bytes(b'{"kpis":[9]}')
    ctx.estado.limpar_checagens("comparar_pacote")
    out = pacote.comparar_pacote(ctx)
    assert out["diferentes"] == ["manifest.json", "themes/a.json"]
    assert _resultados(ctx)["reproducao.pacote.conteudo"] == "fail"


def test_normalizar_troca_release_e_instante_sem_mudar_tamanho() -> None:
    antes = f'{{"release_id":"{NOSSO}","generated_at":"2026-12-20T16:00:00+00:00"}}'.encode()
    gerado = b'"generated_at":"2026-12-13T09:07:32+00:00"'
    depois = pacote._normalizar(antes, NOSSO, DELES, gerado)
    assert depois == f'{{"release_id":"{DELES}",{gerado.decode()}}}'.encode()
    assert len(depois) == len(antes)


def test_familias_exigem_identidades_opcoes_e_universos_anteriores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    antigo = {
        "familias": [
            {"kpi_id": "f1", "options": [{"id": "a"}, {"id": "b"}]},
            {"kpi_id": "f2", "options": [{"id": "c"}]},
            {"kpi_id": "f3", "options": [{"id": "d"}]},
        ],
        "universos": [{"options": [{"kpi_id": "k1"}, {"kpi_id": "k3"}]}],
    }
    novo = {
        "release": NOSSO,
        "familias": [
            # f2 sobrevive como família antiga de f1; f1 perdeu a opção b; f3 sumiu.
            {
                "kpi_id": "f1",
                "options": [{"id": "a"}],
                "legacy_families": [{"kpi_id": "f2", "options": [{"id": "c"}]}],
            }
        ],
        "universos": [{"options": [{"kpi_id": "k1"}, {"kpi_id": "k2"}]}],
    }
    anterior = tmp_path / "anterior.json"
    anterior.write_text(json.dumps(antigo))
    ctx = _ctx(
        tmp_path,
        "familias",
        familias_anteriores=str(anterior),
        descritores="/d",
        raiz_descritores="/r",
    )
    ctx.saidas["montar_manifesto"] = {"manifesto": "/m.json"}
    (ctx.pasta / "catalogo" / NOSSO).mkdir(parents=True)

    def rodar(_ctx: Contexto, _nome: str, argv: list[str]) -> dict[str, Any]:
        destino = Path(argv[argv.index("--saida") + 1])
        destino.mkdir(parents=True)
        (destino / "registro.json").write_text(json.dumps(novo))
        return {"log": "x", "resumo": None}

    monkeypatch.setattr(pacote, "_rodar", rodar)
    out = pacote.familias(ctx)
    r = _resultados(ctx)
    assert r["pacote.familias.release"] == "pass"
    assert r["pacote.familias.identidades_preservadas"] == "fail"  # f3
    assert r["pacote.familias.opcoes_preservadas"] == "fail"  # f1 sem b
    assert r["pacote.familias.universos_preservados"] == "fail"  # k3
    gravado = (ctx.pasta / "catalogo" / NOSSO / "familias.json").read_bytes()
    assert out["sha256"] == hashlib.sha256(gravado).hexdigest()
    assert (ctx.pasta / "catalogo" / NOSSO / "familias.json.sha256").read_text().strip() == out[
        "sha256"
    ]


def test_pacote_sem_release_registrado_e_recusado(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, "series")
    ctx.saidas.pop("registrar_release")
    with pytest.raises(ContratoError, match="registrar_release"):
        pacote.series(ctx)


def test_parametro_ausente_e_recusado(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, "series")
    with pytest.raises(ContratoError, match="--series-unificadas"):
        pacote.series(ctx)
