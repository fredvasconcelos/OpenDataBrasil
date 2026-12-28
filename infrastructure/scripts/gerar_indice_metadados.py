"""Gera o índice de metadados de um release na Fábrica (M2 do merge SIDRA; ADR-0046, D8).

A cobertura por tabela de origem e as categorias observadas varrem o
``indicator_observation`` inteiro: no release combinado (240 milhões de linhas) levam
cerca de 6 minutos. Este script roda as **mesmas funções da API** sobre o release fixado
e grava ``<destino>/<release_id>/indice-metadados.json.gz`` com o SHA-256 ao lado. A API
(``ODB_API_METADATA_INDEX_DIR``) carrega o arquivo do release em vez de recalcular; um
arquivo de outro release é recusado.

Uso (no contêiner da API, na rede do catálogo):
    python -I gerar_indice_metadados.py --release <release_id> --destino /catalogo
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import time
from pathlib import Path

from odb_api.deps import _NoVerifier
from odb_api.gold import METADATA_INDEX_FILE, GoldGateway, read_metadata_index
from odb_api.release import ReleaseContext
from odb_catalog.db import make_engine
from odb_catalog.publication import PublicationService
from odb_common.settings import Settings
from odb_common.storage import LakehouseLayout, Layer
from odb_query_engine import DuckDBConfig, DuckDBReadEngine


def main() -> None:
    """Calcula, grava e relê o índice para conferir."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True)
    parser.add_argument("--destino", type=Path, required=True)
    args = parser.parse_args()
    settings = Settings()
    release = PublicationService(make_engine(settings), _NoVerifier(), actor="indice").get(
        args.release
    )
    if release.status not in ("validated", "active"):
        raise SystemExit(f"release {args.release} está {release.status}")
    gold_root = LakehouseLayout(settings.lakehouse_root_uri).layer_uri(Layer.GOLD)
    gold = GoldGateway(DuckDBReadEngine(DuckDBConfig.from_settings(settings), [gold_root]))
    ctx = ReleaseContext(release)
    started = time.time()
    payload = gold.metadata_index(ctx)
    data = gzip.compress(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(), mtime=0
    )
    folder = args.destino / release.release_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / METADATA_INDEX_FILE
    path.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    (folder / (METADATA_INDEX_FILE + ".sha256")).write_text(digest + "\n")
    back = read_metadata_index(path, release.release_id)
    if back["coverage"] != gold.coverage(ctx):
        raise SystemExit("índice relido diverge do calculado")
    print(
        json.dumps(
            {
                "arquivo": str(path),
                "bytes": len(data),
                "sha256": digest,
                "indicadores": len(payload["coverage"]),
                "segundos": round(time.time() - started, 1),
            }
        )
    )


if __name__ == "__main__":
    main()
