"""E8: pacote do catálogo de um release validated (séries, portal, índice, famílias, BI, camadas).

Substitui ``empacotar_candidata*.py`` da pasta da remessa. Cada etapa chama um script do
produto como subprocesso, como a remessa fazia (``python -I``, com os pacotes da imagem),
e grava a saída na pasta da execução: nada vai para ``data/logs/catalogo-camadas``, que a
API local lê. O SHA-256 de cada script entra na impressão da etapa, e um script alterado
refaz a etapa numa retomada.

As guardas são as do empacotamento da remessa: famílias e universos anteriores
preservados, manifesto das camadas conferido arquivo por arquivo, quatro registros com
``.sha256`` válidos e um indicador do índice de metadados por indicador da Gold.

O contador de linhas (ADR-0048) lê o lakehouse inteiro e não se reproduz; o perfil
recebe o ``contador-publico.json`` já calculado (``--contador-publico``).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zlib
from collections.abc import Callable
from importlib.util import find_spec
from pathlib import Path
from typing import Any

import odb_orchestration
from odb_orchestration.checks import afirmar, comparar
from odb_orchestration.model import ContratoError, DadoError
from odb_orchestration.runner import Contexto, Etapa
from odb_semantics.bi import BI_FILE, conferir_bi

SCRIPTS = Path("infrastructure/scripts")
GERADO_EM = re.compile(rb'"generated_at":\s*"[^"]*"')
REGISTROS = ("indice-metadados.json.gz", "familias.json", "series-unificadas.json", BI_FILE)


# ---------------------------------------------------------------- utilitários


def _par(ctx: Contexto, nome: str) -> Path:
    valor = ctx.parametros.get(nome)
    if not valor:
        msg = f"parâmetro --{nome.replace('_', '-')} ausente para o pacote (E8)"
        raise ContratoError(msg)
    return Path(valor)


def _json(caminho: Path) -> Any:
    return json.loads(caminho.read_text(encoding="utf-8"))


def _sha(caminho: Path) -> str:
    return hashlib.sha256(caminho.read_bytes()).hexdigest()


def _release(ctx: Contexto) -> str:
    rid = ctx.saidas.get("registrar_release", {}).get("release_id")
    if not rid:
        msg = "pacote sem release registrado (a E8 depende de registrar_release)"
        raise ContratoError(msg)
    return str(rid)


def _codigo(ctx: Contexto) -> Path:
    """Árvore de código do release: a própria imagem (/app), salvo ``--codigo-pacote``."""
    return Path(ctx.parametros.get("codigo_pacote") or "/app")


def _script(ctx: Contexto, nome: str) -> Path:
    return _codigo(ctx) / SCRIPTS / f"{nome}.py"


def _servidor(ctx: Contexto) -> Path:
    return Path(ctx.parametros.get("servidor_revisao") or _script(ctx, "serve_combinado"))


def _catalogo(ctx: Contexto) -> Path:
    return ctx.pasta / "catalogo"


def _pasta_release(ctx: Contexto) -> Path:
    return _catalogo(ctx) / _release(ctx)


def _ambiente(ctx: Contexto) -> dict[str, str]:
    """Variáveis do worker da remessa; o ``PYTHONPATH`` só expõe o orquestrador."""
    rid = _release(ctx)
    portal = ctx.pasta / "portal"
    extra = {
        "ODB_LAKEHOUSE_ROOT_URI": "file:///lakehouse",
        "ODB_DUCKDB_MEMORY_LIMIT": os.environ.get("ODB_DUCKDB_MEMORY_LIMIT", "2GB"),
        "ODB_DUCKDB_TEMP_DIRECTORY": os.environ.get("ODB_DUCKDB_TEMP_DIRECTORY", "/tmp/duckdb"),  # noqa: S108 - dentro do contêiner
        "ODB_REVIEW_RELEASE_ID": rid,
        "ODB_REVIEW_PORTAL_JSON": str(portal / "portal-combinado.json"),
        "ODB_REVIEW_PANORAMA_JSON": str(portal / "panorama-combinado.json"),
        "ODB_API_PORTAL_CONFIG_DIR": str(_par(ctx, "portal_curado")),
        "ODB_API_PANORAMA_PATH": str(_par(ctx, "panorama_curado")),
        "ODB_API_DISPLAY_UNITS_PATH": str(_codigo(ctx) / "configs/catalog/unidades.toml"),
        "ODB_API_METADATA_INDEX_DIR": str(_catalogo(ctx)),
        "PYTHONPATH": str(Path(odb_orchestration.__file__).resolve().parents[1]),
    }
    if ctx.parametros.get("contas_release"):
        extra["ODB_API_CONTAS_RELEASE_ID"] = str(ctx.parametros["contas_release"])
    return {**os.environ, **extra}


def _rodar(
    ctx: Contexto, nome: str, argv: list[str], ambiente: dict[str, str] | None = None
) -> dict[str, Any]:
    """Executa um passo como subprocesso, com o log nas evidências da etapa."""
    log = ctx.evidencias() / f"{nome}.log"
    env = _ambiente(ctx) if ambiente is None else ambiente
    # Os scripts e a API leem configurações relativas ao diretório da aplicação
    # (configs/sources), como no worker da remessa.
    trabalho = Path(ctx.parametros.get("diretorio_trabalho") or "/app")
    with log.open("wb") as saida:
        r = subprocess.run(  # noqa: S603 - argv montado pelo perfil, sem shell
            argv,
            stdout=saida,
            stderr=subprocess.STDOUT,
            env=env,
            cwd=trabalho if trabalho.is_dir() else None,
            check=False,
        )
    linhas = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
    if r.returncode != 0:
        fim = " | ".join(linhas[-3:])
        msg = f"{nome}: saiu com {r.returncode}; {fim}"
        raise DadoError(msg)
    resumo: Any = None
    if linhas:
        try:
            resumo = json.loads(linhas[-1])
        except json.JSONDecodeError:
            resumo = linhas[-1]
    return {"log": str(log), "resumo": resumo}


def _python_script(ctx: Contexto, nome: str, *argumentos: str) -> list[str]:
    return [sys.executable, "-I", str(_script(ctx, nome)), *argumentos]


def rodar_script(ctx: Contexto, nome: str, *argumentos: str) -> dict[str, Any]:
    """Executa um script da árvore de código do release (``--codigo-pacote``).

    Sem o ``PYTHONPATH`` do orquestrador: o script usa os pacotes do ambiente, como na
    remessa. Assim cada artefato do release sai de uma só versão de código.
    """
    ambiente = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    return _rodar(ctx, nome, _python_script(ctx, nome, *argumentos), ambiente)


def entradas_script(*nomes: str) -> Callable[[Contexto], dict[str, Any]]:
    """Impressão: o SHA-256 dos scripts que a etapa executa."""
    return _entradas_script(*nomes)


def _entradas_script(*nomes: str) -> Callable[[Contexto], dict[str, Any]]:
    """Impressão: o SHA-256 dos scripts que a etapa executa."""

    def entradas(ctx: Contexto) -> dict[str, Any]:
        caminhos = {n: _script(ctx, n) for n in nomes}
        return {n: _sha(c) if c.exists() else None for n, c in caminhos.items()}

    return entradas


def _entradas_navegacao(ctx: Contexto) -> dict[str, Any]:
    servidor = _servidor(ctx)
    modulo = Path(__file__).resolve().parents[1] / "navegacao.py"
    return {
        "servidor": _sha(servidor) if servidor.exists() else None,
        "navegacao": _sha(modulo),
    }


# ---------------------------------------------------------------- etapas


def series(ctx: Contexto) -> dict[str, Any]:
    """Séries unificadas do release (ADR-0052), na pasta do catálogo da execução."""
    rid = _release(ctx)
    _catalogo(ctx).mkdir(parents=True, exist_ok=True)
    out = _rodar(
        ctx,
        "series",
        _python_script(
            ctx,
            "empacotar_series_release",
            "--series",
            str(_par(ctx, "series_unificadas")),
            "--acrescimo",
            str(_par(ctx, "acrescimo_series")),
            "--destino",
            str(_catalogo(ctx)),
            "--release-id",
            rid,
        ),
    )
    arquivo = _pasta_release(ctx) / "series-unificadas.json"
    ctx.checar(afirmar("pacote.series.arquivo", arquivo.exists(), "séries gravadas no release"))
    return {**out, "sha256": _sha(arquivo)}


def portal(ctx: Contexto) -> dict[str, Any]:
    """Portal e panorama combinados: curado + nativo, com pares D-3 e substituídas fora."""
    destino = ctx.pasta / "portal"
    destino.mkdir(parents=True, exist_ok=True)
    nativo = ctx.pasta / "catalogo-nativo"
    pares = ctx.pasta / "evidencias" / "pares_d3" / "pares-d3.csv"
    out = _rodar(
        ctx,
        "portal",
        _python_script(
            ctx,
            "combinar_portal_sidra",
            "--curado",
            str(_par(ctx, "portal_curado")),
            "--onda",
            str(nativo / "portal.json"),
            "--pares",
            str(pares),
            "--saida",
            str(destino / "portal-combinado.json"),
            "--relatorio",
            str(destino / "relatorio.json"),
            "--panorama",
            str(_par(ctx, "panorama_curado")),
            "--semantica",
            str(nativo / "semantic.json"),
            "--panorama-saida",
            str(destino / "panorama-combinado.json"),
            "--substituidas",
            str(_codigo(ctx) / "configs/catalog/tabelas-substituidas.toml"),
            "--series",
            str(_par(ctx, "series_unificadas")),
        ),
    )
    return {
        **out,
        "portal_sha256": _sha(destino / "portal-combinado.json"),
        "panorama_sha256": _sha(destino / "panorama-combinado.json"),
    }


def indice(ctx: Contexto) -> dict[str, Any]:
    """Índice de metadados da Fábrica, lido da Gold pelas versões fixadas do release."""
    out = _rodar(
        ctx,
        "indice",
        _python_script(
            ctx,
            "gerar_indice_metadados",
            "--release",
            _release(ctx),
            "--destino",
            str(_catalogo(ctx)),
        ),
    )
    return {**out, "sha256": _sha(_pasta_release(ctx) / "indice-metadados.json.gz")}


def _navegar(ctx: Contexto, nome: str, *, sem_familias: bool) -> dict[str, Any]:
    saida = ctx.pasta / "navegacao" / nome
    if saida.exists():
        saida.unlink()  # saída de uma tentativa anterior desta mesma etapa
    argv = [
        sys.executable,
        "-P",
        "-m",
        "odb_orchestration.navegacao",
        "--servidor",
        str(_servidor(ctx)),
        "--saida",
        str(saida),
    ]
    out = _rodar(ctx, nome.removesuffix(".json"), [*argv, *(["--sem-familias"] * sem_familias)])
    resumo = out.get("resumo") or {}
    ctx.checar(
        comparar(
            f"pacote.{nome.removesuffix('.json')}.release",
            _release(ctx),
            resumo.get("release") if isinstance(resumo, dict) else None,
            "navegação serializada do release registrado",
        )
    )
    return {**out, "arquivo": str(saida), "sha256": _sha(saida)}


def navegacao_bruta(ctx: Contexto) -> dict[str, Any]:
    """Navegação nativa sem famílias, entrada das famílias."""
    return _navegar(ctx, "navegacao-sem-familias.json", sem_familias=True)


def _achatar(registros: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {f["kpi_id"]: f for r in registros for f in [r, *r.get("legacy_families", [])]}


def familias(ctx: Contexto) -> dict[str, Any]:
    """Famílias de tabelas irmãs (ADR-0046) com identidades anteriores preservadas."""
    destino = ctx.pasta / "familias"
    if destino.exists():
        shutil.rmtree(destino)  # saída de uma tentativa anterior desta mesma etapa
    anterior = _par(ctx, "familias_anteriores")
    out = _rodar(
        ctx,
        "familias",
        _python_script(
            ctx,
            "gerar_familias_sidra",
            "--manifesto",
            str(ctx.saidas["montar_manifesto"]["manifesto"]),
            "--descritores",
            str(_par(ctx, "descritores")),
            "--raiz",
            str(_par(ctx, "raiz_descritores")),
            "--saida",
            str(destino),
            "--navegacao",
            str(ctx.pasta / "navegacao" / "navegacao-sem-familias.json"),
            "--registro-anterior",
            str(anterior),
            "--aliases-de-fusao",
        ),
    )
    atual = _json(destino / "registro.json")
    antigo = _json(anterior)
    ctx.checar(
        comparar("pacote.familias.release", _release(ctx), atual["release"], "registro do release")
    )
    a, b = _achatar(antigo["familias"]), _achatar(atual["familias"])
    faltam = sorted(set(a) - set(b))
    ctx.checar(
        afirmar(
            "pacote.familias.identidades_preservadas",
            not faltam,
            f"{len(a)} famílias anteriores presentes ({len(faltam)} ausentes)",
        )
    )
    opcoes = sorted(
        k
        for k, r in a.items()
        if k in b and not {x["id"] for x in r["options"]} <= {x["id"] for x in b[k]["options"]}
    )
    ctx.checar(
        afirmar(
            "pacote.familias.opcoes_preservadas",
            not opcoes,
            f"opções anteriores presentes nas famílias ({len(opcoes)} com opção ausente)",
        )
    )

    def universo(registro: dict[str, Any]) -> set[str]:
        return {o["kpi_id"] for u in registro["universos"] for o in u["options"]}

    antigas, novas = universo(antigo), universo(atual)
    ctx.checar(
        afirmar(
            "pacote.familias.universos_preservados",
            antigas <= novas,
            f"{len(antigas)} opções de universo anteriores presentes "
            f"({len(antigas - novas)} ausentes)",
        )
    )
    corpo = (destino / "registro.json").read_bytes()
    pasta = _pasta_release(ctx)
    (pasta / "familias.json").write_bytes(corpo)
    (pasta / "familias.json.sha256").write_text(hashlib.sha256(corpo).hexdigest() + "\n")
    prova = {
        "old_family_ids_preserved": len(a),
        "family_ids_with_legacy": len(b),
        "canonical_families": len(atual["familias"]),
        "old_universe_options_preserved": len(antigas),
        "concepts": len(atual["universos"]),
        "universe_options": sum(len(u["options"]) for u in atual["universos"]),
    }
    (ctx.evidencias() / "prova-identidades.json").write_text(
        json.dumps(prova, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {**out, "sha256": hashlib.sha256(corpo).hexdigest(), "prova": prova}


def navegacao_familias(ctx: Contexto) -> dict[str, Any]:
    """Navegação com as famílias do release, entrada das camadas."""
    return _navegar(ctx, "navegacao-com-familias.json", sem_familias=False)


def _script_bi(ctx: Contexto) -> Path:
    # Árvores de reprodução anteriores ao BI dependem do script da imagem atual.
    caminho = _script(ctx, "gerar_catalogo_bi")
    instalado = Path("/app") / SCRIPTS / caminho.name
    return instalado if not caminho.exists() and instalado.exists() else caminho


def _entradas_bi(ctx: Contexto) -> dict[str, Any]:
    script = _script_bi(ctx)
    entradas = {"gerar_catalogo_bi": _sha(script) if script.exists() else None}
    for nome in (
        "odb_orchestration.catalogo_bi",
        "odb_orchestration.conferencia_municipios",
        "odb_semantics.bi",
        "odb_semantics.portal",
    ):
        modulo = find_spec(nome)
        entradas[nome] = _sha(Path(modulo.origin)) if modulo and modulo.origin else None
    return entradas


def bi(ctx: Contexto) -> dict[str, Any]:
    """Gera o catálogo de BI com a conferência municipal de todo o release."""
    catalogo = str(_catalogo(ctx))
    argv = [
        sys.executable,
        "-I",
        str(_script_bi(ctx)),
        "--release",
        _release(ctx),
        "--portal",
        str(ctx.pasta / "portal" / "portal-combinado.json"),
        "--catalogo",
        catalogo,
        "--destino",
        catalogo,
    ]
    out = _rodar(ctx, "bi", argv)
    return {**out, "sha256": _sha(_pasta_release(ctx) / BI_FILE)}


def camadas(ctx: Contexto) -> dict[str, Any]:
    """Catálogo em camadas L0 a L3 (ADR-0046) com macrotemas, rótulos v3 e unidades."""
    codigo = _codigo(ctx)
    # Pesquisa de origem (ADR-0058): só nas árvores de código que já têm a configuração;
    # a reprodução da 024d usa uma árvore anterior a ela.
    pesquisas = codigo / "configs/catalog/pesquisas.toml"
    extra = ["--pesquisas", str(pesquisas)] if pesquisas.exists() else []
    out = _rodar(
        ctx,
        "camadas",
        _python_script(
            ctx,
            "gerar_catalogo_camadas",
            *extra,
            "--navegacao",
            str(ctx.pasta / "navegacao" / "navegacao-com-familias.json"),
            "--destino",
            str(_catalogo(ctx)),
            "--contador",
            str(_par(ctx, "contador_publico")),
            "--macrotemas",
            str(codigo / "configs/catalog/assunto-macrotema.toml"),
            "--descritores",
            str(_par(ctx, "descritores")),
            "--raiz",
            str(_par(ctx, "raiz_descritores")),
            "--unidades",
            str(_par(ctx, "unidades_display")),
            "--temas-curados",
            str(codigo / "configs/catalog/temas-curados-macrotema.toml"),
            "--rotulos",
            str(ctx.evidencias() / "rotulos-relatorio.json"),
        ),
    )
    return {**out, "pesquisas": bool(extra)}


def conferir_pacote(ctx: Contexto) -> dict[str, Any]:
    """Manifesto das camadas, registros ``.sha256`` e cobertura do índice de metadados."""
    pasta = _pasta_release(ctx)
    manifesto = _json(pasta / "manifest.json")
    ctx.checar(
        comparar("pacote.manifesto.release", _release(ctx), manifesto["release_id"], "release")
    )
    errados = []
    for nome, ref in manifesto["files"].items():
        caminho = Path(nome)
        if caminho.is_absolute() or ".." in caminho.parts:
            errados.append(nome)
            continue
        dados = (pasta / caminho).read_bytes()
        if len(dados) != ref["bytes"] or hashlib.sha256(dados).hexdigest() != ref["sha256"]:
            errados.append(nome)
    ctx.checar(
        afirmar(
            "pacote.manifesto.arquivos",
            not errados,
            f"{len(manifesto['files'])} arquivos com tamanho e SHA-256 do manifesto "
            f"({len(errados)} divergentes)",
        )
    )
    for nome in REGISTROS:
        registrado = (pasta / (nome + ".sha256")).read_text().split()[0]
        ctx.checar(
            comparar(
                f"pacote.registro.{nome}",
                registrado,
                _sha(pasta / nome),
                "SHA-256 do registro confere com o arquivo",
            )
        )
    metadados = json.loads(gzip.decompress((pasta / "indice-metadados.json.gz").read_bytes()))
    esperado = ctx.saidas.get("verificar_integral", {}).get("polars_indicadores")
    ctx.checar(
        comparar(
            "pacote.indice.cobertura",
            esperado,
            len(metadados["coverage"]),
            "um indicador do índice de metadados por indicador da Gold integrada",
        )
    )
    return {
        "arquivos_no_manifesto": len(manifesto["files"]),
        "indicadores": len(metadados["coverage"]),
    }


# ---------------------------------------------------------------- reprodução


def _normalizar(dados: bytes, nosso: str, deles: str, gerado_em: bytes | None) -> bytes:
    """Troca o release e o instante de geração pelos da referência (mesmo tamanho)."""
    dados = dados.replace(nosso.encode(), deles.encode())
    if gerado_em is not None:
        dados = GERADO_EM.sub(gerado_em, dados)
    return dados


def _conteudo(caminho: Path) -> bytes:
    dados = caminho.read_bytes()
    return gzip.decompress(dados) if caminho.suffix == ".gz" else dados


def _manifesto_normalizado(pasta: Path, nosso: str, deles: str, gerado_em: bytes | None) -> Any:
    """Manifesto com o release, o instante e os SHA-256 dos arquivos normalizados."""
    bruto = _normalizar((pasta / "manifest.json").read_bytes(), nosso, deles, gerado_em)
    manifesto = json.loads(bruto)
    for nome, ref in manifesto["files"].items():
        dados = _normalizar((pasta / nome).read_bytes(), nosso, deles, gerado_em)
        ref["sha256"] = hashlib.sha256(dados).hexdigest()
    return manifesto


def _conferir_bi_novo(ctx: Contexto, pasta: Path) -> None:
    """Sem par na referência histórica, o BI precisa satisfazer o próprio contrato."""
    try:
        dados = (pasta / BI_FILE).read_bytes()
        soma = (pasta / (BI_FILE + ".sha256")).read_text()
        conferir_bi(dados, soma, _release(ctx))
    except (OSError, EOFError, ValueError, zlib.error):
        valido = False
    else:
        valido = True
    ctx.checar(afirmar("reproducao.pacote.bi", valido, "BI novo com SHA-256, esquema e release"))


def comparar_pacote(ctx: Contexto) -> dict[str, Any]:
    """Pacote igual ao da referência, salvo o release e o instante de geração."""
    ref = _par(ctx, "referencia_pacote")
    integ = _par(ctx, "referencia_integracao")
    nosso, pasta = _release(ctx), _pasta_release(ctx)
    manifesto_ref = _json(ref / "manifest.json")
    deles = str(manifesto_ref["release_id"])
    gerado = GERADO_EM.search((ref / "shell.json").read_bytes())
    gerado_em = gerado.group(0) if gerado else None

    nossos = sorted(str(p.relative_to(pasta)) for p in pasta.rglob("*") if p.is_file())
    dos_deles = sorted(str(p.relative_to(ref)) for p in ref.rglob("*") if p.is_file())
    novos = {BI_FILE, BI_FILE + ".sha256"}
    esperados = dos_deles
    if novos.isdisjoint(dos_deles):
        _conferir_bi_novo(ctx, pasta)
        esperados = sorted([*dos_deles, *novos])
    ctx.checar(comparar("reproducao.pacote.arquivos", esperados, nossos, "arquivos esperados"))
    diferentes, trocados = [], 0
    for nome in sorted(set(nossos) & set(dos_deles)):
        if nome.endswith(".sha256"):
            continue  # confere em conferir_pacote; muda com o release
        if nome == "manifest.json":
            if _manifesto_normalizado(pasta, nosso, deles, gerado_em) != _json(ref / nome):
                diferentes.append(nome)
            trocados += 1
            continue
        a = _conteudo(ref / nome)
        bruto = _conteudo(pasta / nome)
        b = _normalizar(bruto, nosso, deles, gerado_em)
        trocados += b != bruto
        if a != b:
            diferentes.append(nome)
    ctx.checar(
        comparar(
            "reproducao.pacote.conteudo",
            [],
            diferentes,
            f"conteúdo igual ao da referência; {trocados} arquivos só com release e "
            "instante de geração trocados",
        )
    )
    pares = {
        "portal/portal-combinado.json": ctx.pasta / "portal" / "portal-combinado.json",
        "portal/panorama-combinado.json": ctx.pasta / "portal" / "panorama-combinado.json",
        "portal/relatorio.json": ctx.pasta / "portal" / "relatorio.json",
        "navegacao-com-familias.json": ctx.pasta / "navegacao" / "navegacao-com-familias.json",
        "familias/registro.json": ctx.pasta / "familias" / "registro.json",
        "rotulos-relatorio.json": ctx.pasta / "evidencias" / "camadas" / "rotulos-relatorio.json",
        "prova-identidades.json": ctx.pasta / "evidencias" / "familias" / "prova-identidades.json",
    }
    for nome, nosso_arquivo in pares.items():
        a = (integ / nome).read_bytes()
        b = _normalizar(nosso_arquivo.read_bytes(), nosso, deles, None)
        ctx.checar(
            comparar(
                f"reproducao.pacote.{nome}",
                hashlib.sha256(a).hexdigest(),
                hashlib.sha256(b).hexdigest(),
                "igual ao da integração de referência, com o release trocado",
            )
        )
    return {"arquivos": len(nossos), "diferentes": diferentes, "release_referencia": deles}


def etapas(*, reproducao: bool = False) -> list[Etapa]:
    """Sequência da E8; ``reproducao`` acrescenta a comparação com o pacote de referência."""
    sequencia = [
        Etapa(
            "series",
            "séries unificadas do release",
            series,
            _entradas_script("empacotar_series_release"),
        ),
        Etapa(
            "portal",
            "portal e panorama combinados",
            portal,
            _entradas_script("combinar_portal_sidra"),
        ),
        Etapa(
            "indice",
            "índice de metadados da Gold",
            indice,
            _entradas_script("gerar_indice_metadados"),
        ),
        Etapa("navegacao_bruta", "navegação sem famílias", navegacao_bruta, _entradas_navegacao),
        Etapa(
            "familias",
            "famílias e universos preservados",
            familias,
            _entradas_script("gerar_familias_sidra"),
        ),
        Etapa(
            "navegacao_familias", "navegação com famílias", navegacao_familias, _entradas_navegacao
        ),
        Etapa("bi", "catálogo de BI e conferência municipal", bi, _entradas_bi),
        Etapa(
            "camadas",
            "catálogo em camadas L0 a L3",
            camadas,
            _entradas_script("gerar_catalogo_camadas"),
        ),
        Etapa("conferir_pacote", "manifesto, registros e cobertura", conferir_pacote),
    ]
    if reproducao:
        sequencia.append(Etapa("comparar_pacote", "pacote igual ao da referência", comparar_pacote))
    return sequencia
