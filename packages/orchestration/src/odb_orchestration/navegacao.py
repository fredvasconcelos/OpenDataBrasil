"""Serializa a navegação do portal de um release validated, sem HTTP (E8).

Substitui ``gerar_navegacao_bruta.py`` e ``gerar_navegacao_familias.py``, que existiam
só na pasta da remessa. A API é montada pelo servidor de revisão do produto
(``infrastructure/scripts/serve_combinado.py``), configurado pelas variáveis
``ODB_REVIEW_*`` e ``ODB_API_*``. O release é o validated de ``ODB_REVIEW_RELEASE_ID``;
nada é ativado.

Uso (no worker, com o PostgreSQL do catálogo e a Gold montados)::

    python -P -m odb_orchestration.navegacao --servidor <serve_combinado.py> \
        --saida navegacao.json [--sem-familias]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import runpy
from pathlib import Path


def serializar(servidor: Path, *, sem_familias: bool) -> tuple[str, bytes]:
    """Monta a API do servidor de revisão e devolve (release, corpo de /portal/navigation)."""
    from odb_api.families import FamilyKpiService  # noqa: PLC0415 - só no worker com a API
    from odb_api.release import ReleaseContext  # noqa: PLC0415

    modulo = runpy.run_path(str(servidor))
    servico = modulo["app"].state.deps.kpis
    if sem_familias and isinstance(servico, FamilyKpiService):
        servico = servico._inner  # navegação nativa, antes das famílias
    release = modulo["release"]
    corpo: bytes = servico.serialized(ReleaseContext(release))[0]
    return str(release.release_id), corpo


def main() -> None:
    """Grava a navegação; recusa sobrescrever."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--servidor", required=True, type=Path)
    p.add_argument("--saida", required=True, type=Path)
    p.add_argument("--sem-familias", action="store_true")
    args = p.parse_args()
    if args.saida.exists():
        msg = f"{args.saida} já existe; não sobrescrever"
        raise SystemExit(msg)
    release, corpo = serializar(args.servidor, sem_familias=args.sem_familias)
    args.saida.parent.mkdir(parents=True, exist_ok=True)
    args.saida.write_bytes(corpo)
    resumo = {"release": release, "bytes": len(corpo), "sha256": hashlib.sha256(corpo).hexdigest()}
    print(json.dumps(resumo))


if __name__ == "__main__":
    main()
