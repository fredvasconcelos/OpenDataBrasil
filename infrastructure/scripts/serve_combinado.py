"""API da revisão do release combinado (M1): serve um release validado fixado por id.

Igual ao ``build_deps`` da API principal, com três diferenças:

- o release vem de ``ODB_REVIEW_RELEASE_ID`` (validated), não do ativo do escopo; o
  ativo não é alterado;
- o portal é a configuração combinada (``ODB_REVIEW_PORTAL_JSON``);
- a proveniência e os links das tabelas nativas vêm do catálogo (datasets ``ibge-onda-*``);
- as famílias de tabelas irmãs (ADR-0046) vêm de ``<catálogo>/<release>/familias.json``.

Uvicorn: ``uvicorn --app-dir /m serve_combinado:app``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from sqlalchemy import text

from odb_api import families
from odb_api.app import create_app
from odb_api.config import ApiSettings
from odb_api.contas import ContasService
from odb_api.deps import ApiDeps, _NoVerifier, contas_loader, provenance, table_links
from odb_api.display_units import load_display_units
from odb_api.gold import GoldGateway
from odb_api.kpis import KpiService
from odb_api.release import ReleaseResolver
from odb_api.repository import CatalogRepository
from odb_catalog.db import make_engine
from odb_catalog.publication import PublicationService
from odb_common.settings import Settings
from odb_common.storage import LakehouseLayout, Layer
from odb_ingestion.config import load_sources
from odb_query_engine import DuckDBConfig, DuckDBReadEngine
from odb_semantics.panorama import Panorama
from odb_semantics.portal import PortalConfig, load_short_labels

settings = Settings()
api = ApiSettings()
pg = make_engine(settings, pool_size=5)
publication = PublicationService(pg, _NoVerifier(), actor="api-revisao-combinado")
release_id = os.environ["ODB_REVIEW_RELEASE_ID"]
resolver = ReleaseResolver(lambda: publication.get(release_id), ttl_s=api.release_ttl_s)
release = resolver.current().release
if release.status != "validated":
    raise RuntimeError(f"A revisão exige release validated, não {release.status}")
layout = LakehouseLayout(settings.lakehouse_root_uri)
# Raízes extras, só leitura (release de referência com tabelas fora do volume Gold).
extras = [r for r in os.environ.get("ODB_REVIEW_EXTRA_ROOTS", "").split(",") if r]
duck = DuckDBReadEngine(
    DuckDBConfig.from_settings(settings), [layout.layer_uri(Layer.GOLD), *extras]
)
gold = GoldGateway(
    duck,
    geometry_cache_size=api.geometry_cache_size,
    metadata_index_dir=Path(api.metadata_index_dir) if api.metadata_index_dir else None,
)
portal = PortalConfig.model_validate(
    json.loads(Path(os.environ["ODB_REVIEW_PORTAL_JSON"]).read_text())
)
# Panorama combinado (curado + um item por KPI nativo), gerado por combinar_portal_sidra.py.
panorama = Panorama.model_validate(
    json.loads(Path(os.environ["ODB_REVIEW_PANORAMA_JSON"]).read_text())
)
sources = load_sources(settings.sources_config_dir)
prov = provenance(sources)
links = table_links(sources)
with pg.connect() as conn:
    for dataset_id, official_id, url in conn.execute(
        text(
            "SELECT dataset_id, official_id, reference_url FROM catalog.dataset "
            "WHERE dataset_id LIKE 'ibge-onda-%'"
        )
    ):
        prov.setdefault(dataset_id, ("IBGE", "SIDRA"))
        if url:
            links.setdefault(str(official_id), url)
app = create_app(
    ApiDeps(
        settings=api,
        resolver=resolver,
        gold=gold,
        # Famílias de tabelas irmãs (ADR-0046), quando o release tem o registro.
        kpis=families.wrap(
            KpiService(
                gold,
                portal,
                page_max=api.page_max,
                panorama=panorama,
                provenance=prov,
                table_links=links,
                labels=load_short_labels(Path(api.portal_config_dir) / "rotulos.toml"),
                descriptors=Path(api.panorama_path).parent / "descritores"
                if api.panorama_path
                else None,
                display_units=load_display_units(api.display_units_path),
            ),
            Path(api.metadata_index_dir) / release_id / "familias.json"
            if api.metadata_index_dir
            else None,
            release_id,
        ),
        catalog=CatalogRepository(pg),
        engine=duck,
        metrics=None,
        contas=ContasService(
            gold, ReleaseResolver(contas_loader(publication, api), ttl_s=api.release_ttl_s)
        ),
        closers=[duck, pg],
    )
)
