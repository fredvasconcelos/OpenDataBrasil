"""Relatório da execução: ``relatorio.md`` (leitura humana), ``relatorio.json`` e erros.

O layout é fixo (ADR-0061, item 6): veredito, números, etapas, checagens, fila de
decisões e recursos. O agente decide só por este relatório e por ``erros.jsonl``.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from odb_orchestration.model import EstadoEtapa, Veredito

GIB = 1024**3


def _erros(pasta: Path) -> list[dict[str, Any]]:
    caminho = pasta / "erros.jsonl"
    if not caminho.exists():
        return []
    return [json.loads(linha) for linha in caminho.read_text(encoding="utf-8").splitlines()]


def separar_erros(
    estado: dict[str, Any], erros: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Divide os erros em pendentes e resolvidos por uma retomada.

    ``erros.jsonl`` só recebe acréscimos e guarda o histórico. Um erro está resolvido
    quando a etapa dele terminou depois (concluída ou pulada por mesmas entradas) e,
    se apontava uma checagem, essa checagem não está mais em ``fail``.
    """
    fechadas = {EstadoEtapa.CONCLUIDA, EstadoEtapa.PULADA}
    falhas = {c["id"] for c in estado.get("checagens", []) if c["resultado"] == "fail"}
    pendentes: list[dict[str, Any]] = []
    resolvidos: list[dict[str, Any]] = []
    for erro in erros:
        etapa = estado.get("etapas", {}).get(erro.get("etapa"), {})
        resolvido = etapa.get("estado") in fechadas and erro.get("check_id") not in falhas
        (resolvidos if resolvido else pendentes).append(erro)
    return pendentes, resolvidos


def veredito(estado: dict[str, Any], sucesso: Veredito) -> str:
    """Veredito a partir das etapas e das checagens."""
    if estado.get("parou_em"):
        return f"{Veredito.FALHOU} NA ETAPA {estado['parou_em']}"
    if any(c["resultado"] == "fail" for c in estado["checagens"]):
        return str(Veredito.BLOQUEADA)
    if estado.get("estado") != "concluida":
        return "EM EXECUÇÃO"
    return str(sucesso)


def _fmt(valor: Any) -> str:
    """Valor legível; coleções grandes viram contagem + SHA-256 (a íntegra fica no JSON)."""
    if isinstance(valor, (dict, list)) and len(valor) > 5:  # noqa: PLR2004 - limite de leitura
        texto = json.dumps(valor, sort_keys=True, ensure_ascii=False, default=str)
        return f"{len(valor)} itens, sha256 {hashlib.sha256(texto.encode()).hexdigest()[:12]}"
    if isinstance(valor, int) and not isinstance(valor, bool):
        return f"{valor:,}".replace(",", ".")
    if isinstance(valor, float):
        return f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return str(valor)


def _linha_estado_pg(estado: dict[str, Any]) -> list[str]:
    """Situação do espelho no PostgreSQL de operação, quando ativado."""
    pg = estado.get("estado_pg")
    if not pg:
        return []
    if pg.get("sincronizado"):
        return ["Estado no PostgreSQL (`operations.orchestration_*`): sincronizado.", ""]
    return [
        f"**Estado no PostgreSQL desatualizado desde {pg.get('falhou_em')}** "
        f"({pg.get('erro')}). O arquivo está completo: rode "
        "`odb orquestrar sincronizar` com esta pasta.",
        "",
    ]


def gerar(
    pasta: Path,
    estado: dict[str, Any],
    sucesso: Veredito,
    numeros: list[tuple[str, Any, Any]],
    notas: list[str],
) -> str:
    """Grava os três arquivos e devolve o veredito.

    ``numeros`` são linhas (rótulo, referência, obtido) para a tabela de comparação.
    """
    final = veredito(estado, sucesso)
    erros = _erros(pasta)
    pendentes, resolvidos = separar_erros(estado, erros)
    checagens = estado["checagens"]
    contagem = Counter(c["resultado"] for c in checagens)
    linhas = [
        f"# {final}",
        "",
        f"Execução `{estado['execucao']}`, perfil `{estado['perfil']}`. "
        f"Início {estado['iniciado_em']}; fim {estado.get('terminado_em', '—')}.",
        "",
        f"Checagens: **{contagem.get('pass', 0)} pass, {contagem.get('warn', 0)} warn, "
        f"{contagem.get('fail', 0)} fail**. Erros pendentes: **{len(pendentes)}**"
        f" (resolvidos na retomada: {len(resolvidos)}).",
        "",
        *_linha_estado_pg(estado),
        "## Números",
        "",
        "| Item | Referência | Obtido |",
        "|---|---:|---:|",
        *[f"| {r} | {_fmt(a)} | {_fmt(b)} |" for r, a, b in numeros],
        "",
        "## Etapas",
        "",
        "| Etapa | Estado | Duração | RSS máx. do processo | Pico cgroup (com cache) "
        "| Tentativas |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for etapa_id, reg in estado["etapas"].items():
        rec = reg.get("recursos", {})
        pico = rec.get("cgroup_pico_bytes")
        pico_txt = "—" if pico is None else f"{pico / GIB:.2f} GiB"
        rss = rec.get("rss_max_processo_bytes")
        rss_txt = "—" if rss is None else f"{rss / GIB:.2f} GiB"
        if pico is not None and not rec.get("cgroup_pico_por_etapa", True):
            pico_txt += " (acumulado)"
        linhas.append(
            f"| `{etapa_id}` {reg.get('descricao', '')} | {reg.get('estado')} | "
            f"{rec.get('duracao_s', '—')} s | {rss_txt} | {pico_txt} | {reg.get('tentativas', 0)} |"
        )
    linhas += ["", "## Checagens", "", "| Id | Resultado | Esperado | Obtido | Mensagem |"]
    linhas.append("|---|---|---:|---:|---|")
    ordem = {"fail": 0, "warn": 1, "pass": 2}
    for c in sorted(checagens, key=lambda c: (ordem.get(c["resultado"], 3), c["id"])):
        conhecido = (
            f" (aviso conhecido `{c['aviso_conhecido']}`)" if c.get("aviso_conhecido") else ""
        )
        linhas.append(
            f"| `{c['id']}` | {c['resultado']}{conhecido} | {_fmt(c['esperado'])} | "
            f"{_fmt(c['obtido'])} | {c['mensagem']} |"
        )
    decisoes = [e for e in pendentes if e["acao"] == "decidir"]
    decisoes += [d for itens in estado.get("decisoes", {}).values() for d in itens]
    linhas += ["", "## Fila de decisões do mantenedor", ""]
    linhas += [f"- `{e['etapa']}` {e.get('tabela') or ''}: {e['mensagem']}" for e in decisoes]
    if not decisoes:
        linhas.append("Nenhuma.")
    linhas += ["", "## Erros pendentes", ""]
    linhas += [
        f"- {e['instante']} `{e['etapa']}` [{e['classe']} → {e['acao']}] {e['mensagem']}"
        for e in pendentes
    ] or ["Nenhum."]
    if resolvidos:
        linhas += ["", "## Erros resolvidos na retomada", ""]
        linhas += [
            f"- {e['instante']} `{e['etapa']}` [{e['classe']}] {e['mensagem']}" for e in resolvidos
        ]
    linhas += ["", "## Notas", "", *[f"- {n}" for n in notas], ""]
    (pasta / "relatorio.md").write_text("\n".join(linhas), encoding="utf-8")
    (pasta / "relatorio.json").write_text(
        json.dumps(
            {
                "veredito": final,
                "estado": estado,
                "numeros": numeros,
                "erros": pendentes,
                "erros_resolvidos": resolvidos,
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
        + "\n",
        encoding="utf-8",
    )
    if not (pasta / "erros.jsonl").exists():
        (pasta / "erros.jsonl").write_text("", encoding="utf-8")
    return final
