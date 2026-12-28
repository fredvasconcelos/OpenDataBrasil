"""Contador acumulado de linhas processadas (ADR-0048).

Soma as linhas gravadas por todos os commits Delta encontrados nas raízes indicadas
(Silver, Gold e outras camadas Delta) e o volume da Bronze. É uma medida de dimensão
da carga, de baixa precisão: conta reprocessamentos e reescritas, não valores únicos.

Cada commit é contado uma só vez pelo SHA-256 do seu conteúdo, em todas as raízes: pacotes
de release, backups e cópias para a beta repetem os mesmos arquivos de log e não somam de novo.
Arquivos da Bronze são contados uma vez por inode.

Leitura somente: abre os arquivos JSON do ``_delta_log`` e faz ``stat`` nos arquivos da
Bronze. Não depende de ``deltalake`` nem altera nada.

Uso:
    python contador_linhas.py --raiz principal=/lk --raiz sidra=/carga \
        --saida contador.json --publico contador-publico.json \
        --anterior contador-publico-anterior.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = "odb-contador/1"
NUM_RECORDS = re.compile(r'"numRecords"\s*:\s*(\d+)')
LAYERS = ("silver", "gold")
UMA_CASA_ATE = 10  # abaixo de 10 na escala, uma casa decimal ("1,2 bilhão")
PLURAL_DESDE = 2  # "1,9 milhão", "2,0 milhões"
ESCALAS = (
    (10**12, "trilhão", "trilhões"),
    (10**9, "bilhão", "bilhões"),
    (10**6, "milhão", "milhões"),
)


def layer_of(table: Path) -> str:
    """Camada pelo primeiro segmento do caminho que se chama silver ou gold."""
    for part in table.parts:
        if part.lower() in LAYERS:
            return part.lower()
    return "outras"


class Seen:
    """Commits e arquivos já contados, compartilhados entre as raízes."""

    def __init__(self) -> None:
        """Começa vazio."""
        self.commits: set[bytes] = set()
        self.files: set[tuple[int, int]] = set()


def commit_rows(text: str) -> tuple[int, bool]:
    """Linhas gravadas por um commit e se havia como contá-las.

    Usa o ``numRecords`` das ações ``add``; se alguma ação não tiver estatística, usa o
    ``num_added_rows`` do ``commitInfo`` do commit inteiro.
    """
    from_adds = 0
    adds_without_stats = 0
    from_info: int | None = None
    for line in text.splitlines():
        if not line.strip():
            continue
        action = json.loads(line)
        if "add" in action:
            match = NUM_RECORDS.search(action["add"].get("stats") or "")
            if match:
                from_adds += int(match.group(1))
            else:
                adds_without_stats += 1
        elif "commitInfo" in action:
            metrics = action["commitInfo"].get("operationMetrics") or {}
            value = metrics.get("num_added_rows", metrics.get("numOutputRows"))
            if value is not None:
                from_info = int(value)
    if adds_without_stats:
        return (from_info, True) if from_info is not None else (from_adds, False)
    return from_adds, True


def table_rows(table: Path, seen: Seen) -> dict[str, int]:
    """Soma os commits JSON de uma tabela Delta que ainda não foram contados."""
    log = table / "_delta_log"
    commits = sorted(log.glob("*.json"))
    rows = 0
    uncounted = 0
    repeated = 0
    for commit in commits:
        raw = commit.read_bytes()
        digest = hashlib.sha256(raw).digest()
        if digest in seen.commits:
            repeated += 1
            continue
        seen.commits.add(digest)
        value, ok = commit_rows(raw.decode("utf-8"))
        rows += value
        uncounted += 0 if ok else 1
    first = int(commits[0].stem) if commits else 0
    return {
        "linhas": rows,
        "commits": len(commits),
        "commits_sem_contagem": uncounted,
        "commits_repetidos": repeated,
        "historico_incompleto": int(first > 0),
    }


def scan(root: Path, seen: Seen | None = None) -> dict[str, Any]:
    """Percorre uma raiz: tabelas Delta não são descidas; arquivos sob 'bronze' contam bytes."""
    totals: dict[str, Any] = {
        "tabelas": 0,
        "commits": 0,
        "commits_sem_contagem": 0,
        "commits_repetidos": 0,
        "tabelas_historico_incompleto": 0,
        "bronze_bytes": 0,
        "bronze_arquivos": 0,
        **{f"linhas_{c}": 0 for c in (*LAYERS, "outras")},
    }
    seen = seen or Seen()
    seen_tables: set[str] = set()
    for current, dirs, files in os.walk(root):
        here = Path(current)
        if "_delta_log" in dirs:
            dirs[:] = []
            real = os.path.realpath(here)
            if real in seen_tables:
                continue
            seen_tables.add(real)
            result = table_rows(here, seen)
            totals["tabelas"] += 1
            totals["commits"] += result["commits"]
            totals["commits_sem_contagem"] += result["commits_sem_contagem"]
            totals["commits_repetidos"] += result["commits_repetidos"]
            totals["tabelas_historico_incompleto"] += result["historico_incompleto"]
            totals[f"linhas_{layer_of(here.relative_to(root))}"] += result["linhas"]
            continue
        if "bronze" in (p.lower() for p in here.relative_to(root).parts):
            for name in files:
                try:
                    info = (here / name).stat()
                except OSError:
                    continue
                key = (info.st_dev, info.st_ino)
                if key in seen.files:
                    continue
                seen.files.add(key)
                totals["bronze_bytes"] += info.st_size
                totals["bronze_arquivos"] += 1
    totals["linhas_processadas"] = sum(totals[f"linhas_{c}"] for c in (*LAYERS, "outras"))
    return totals


def approximate(total: int) -> str:
    """Texto "mais de" com dois algarismos, arredondado para baixo: 1.234.567.890 → "1,2 bilhão"."""
    for size, singular, plural in ESCALAS:
        if total >= size:
            scaled = total / size
            digits = 1 if scaled < UMA_CASA_ATE else 0
            floor = int(scaled * 10**digits) / 10**digits
            text = f"{floor:.{digits}f}".replace(".", ",")
            return f"{text} {singular if floor < PLURAL_DESDE else plural}"
    return f"{total:,}".replace(",", ".")


def build(
    roots: list[tuple[str, Path]], now: datetime | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Relatório interno (por raiz, sem caminhos absolutos) e resumo público."""
    when = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    seen = Seen()
    by_root = {label: scan(path, seen) for label, path in roots}
    keys = next(iter(by_root.values())).keys() if by_root else []
    total = {k: sum(r[k] for r in by_root.values()) for k in keys}
    report = {
        "schema": SCHEMA,
        "gerado_em": when,
        "raizes": by_root,
        "total": total,
        "definicao": "Linhas gravadas por todos os commits Delta (Silver, Gold e outras), "
        "incluindo reprocessamentos; cada commit contado uma vez pelo SHA-256 do conteúdo "
        "(cópias de pacotes e backups não somam); Bronze em bytes e arquivos, uma vez por inode.",
    }
    rows = int(total.get("linhas_processadas", 0))
    public = {
        "schema": SCHEMA,
        "atualizado_em": when,
        "linhas_processadas": rows,
        "texto": f"mais de {approximate(rows)}",
        "bronze_bytes": int(total.get("bronze_bytes", 0)),
        "observacao": "Medida de dimensão, de baixa precisão; inclui reprocessamentos.",
    }
    return report, public


def keep_monotonic(public: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
    """O número público nunca diminui: limpeza de logs não pode reduzir o contador.

    Se o valor anterior publicado for maior, ele é mantido e a medição atual fica anotada.
    """
    if not previous or int(previous.get("linhas_processadas", 0)) <= public["linhas_processadas"]:
        return public
    kept = dict(previous)
    kept["medicao_atual_menor"] = {
        "linhas_processadas": public["linhas_processadas"],
        "medido_em": public["atualizado_em"],
    }
    return kept


def parse_root(value: str) -> tuple[str, Path]:
    """Aceita rotulo=caminho; o rótulo vai ao relatório no lugar do caminho."""
    label, sep, path = value.partition("=")
    if not sep or not label or not path:
        raise argparse.ArgumentTypeError("use rotulo=caminho")
    return label, Path(path)


def main() -> None:
    """Gera os dois arquivos JSON."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--raiz", type=parse_root, action="append", required=True)
    parser.add_argument("--saida", type=Path, required=True)
    parser.add_argument("--publico", type=Path, required=True)
    parser.add_argument("--anterior", type=Path, help="contador público já publicado")
    args = parser.parse_args()
    report, public = build(args.raiz)
    if args.anterior and args.anterior.exists():
        public = keep_monotonic(public, json.loads(args.anterior.read_text(encoding="utf-8")))
    args.saida.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.publico.write_text(
        json.dumps(public, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(public, ensure_ascii=False))


if __name__ == "__main__":
    main()
