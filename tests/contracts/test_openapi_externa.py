"""Contrato da API externa (ADR-0066).

Para atualizar a referência e a cópia do portal, use
ODB_API_MODE=externa uv run python -m odb_api.app tests/contracts/openapi-externa.json
cp tests/contracts/openapi-externa.json apps/portal/src/lib/openapi-externa.json
"""

import json
from pathlib import Path

from odb_api.app import create_app
from odb_api.config import ApiSettings

REFERENCE = Path(__file__).parent / "openapi-externa.json"
PORTAL_COPY = REFERENCE.parents[2] / "apps/portal/src/lib/openapi-externa.json"


def test_portal_copy_matches_external_openapi() -> None:
    assert PORTAL_COPY.read_bytes() == REFERENCE.read_bytes()


def test_external_openapi_matches_reference() -> None:
    current = json.loads(json.dumps(create_app(None, ApiSettings(mode="externa")).openapi()))
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    assert set(current["paths"]) == set(reference["paths"])
    assert current == reference
    assert {"/api/v1/contas/table", "/api/v1/contas/export"} <= current["paths"].keys()
    for path, methods in current["paths"].items():
        assert not path.startswith(("/api/v1/portal/", "/api/v1/metrics"))
        for operation in methods.values():
            if path == "/health":
                assert "security" not in operation
            else:
                account = path == "/api/v1/conta" or path.startswith("/api/v1/conta/")
                scheme = "keycloak" if account else "chave"
                assert operation["security"] == [{scheme: []}]
                assert current["components"]["securitySchemes"][scheme]["scheme"] == "bearer"
