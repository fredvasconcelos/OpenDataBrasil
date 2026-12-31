"""Gera o catálogo de BI de um release existente, sem alterar a publicação."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from uuid import UUID

from odb_api.deps import _NoVerifier
from odb_catalog.db import make_engine
from odb_catalog.publication import PublicationService, Release
from odb_common.settings import Settings
from odb_orchestration.catalogo_bi import gerar_catalogo_bi
from odb_semantics.bi import BI_FILE


def _mapear(release: Release, regras: Sequence[str]) -> Release:
    """Troca só o prefixo mais específico e conserva a versão de cada tabela."""
    destinos: dict[str, Path] = {}
    for regra in regras:
        prefixo, _, pasta = regra.partition("=")
        prefixo = prefixo.rstrip("/")
        if not prefixo or not pasta or prefixo in destinos:
            raise ValueError("Mapeamento inválido ou ambíguo, use PREFIXO=PASTA")
        destinos[prefixo] = Path(pasta).resolve()
    tabelas = release.tables.copy()
    for nome, tabela in release.tables.items():
        uri = tabela.storage_uri
        for prefixo in sorted(destinos, key=len, reverse=True):
            if uri == prefixo or uri.startswith(prefixo + "/"):
                raiz = destinos[prefixo]
                caminho = (raiz / uri[len(prefixo) :].lstrip("/")).resolve()
                if not caminho.is_relative_to(raiz):
                    raise ValueError("Tabela fora da pasta mapeada")
                tabelas[nome] = replace(tabela, storage_uri=caminho.as_uri())
                break
    return replace(release, tables=tabelas)


def main() -> None:
    """Lê o release pelo catálogo e executa a conferência municipal integral."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True, type=UUID)
    parser.add_argument("--portal", required=True, type=Path)
    parser.add_argument("--catalogo", required=True, type=Path)
    parser.add_argument("--destino", required=True, type=Path)
    parser.add_argument("--mapear", action="append", default=[], metavar="PREFIXO=PASTA")
    args = parser.parse_args()
    engine = make_engine(Settings())
    try:
        release = PublicationService(engine, _NoVerifier(), actor="bi").get(str(args.release))
    finally:
        engine.dispose()
    if release.status not in ("validated", "active"):
        raise SystemExit(f"release {release.release_id} está {release.status}")
    arquivo = gerar_catalogo_bi(
        _mapear(release, args.mapear),
        portal=args.portal,
        catalogo=args.catalogo,
        destino=args.destino,
    )
    caminho = args.destino / release.release_id / BI_FILE
    print(
        json.dumps(
            {
                "arquivo": str(caminho),
                "bytes": caminho.stat().st_size,
                "sha256": caminho.with_name(BI_FILE + ".sha256").read_text().strip(),
                "kpis": len(arquivo.kpis),
                "indicadores": len(arquivo.conferencia_municipios),
            }
        )
    )


if __name__ == "__main__":
    main()
