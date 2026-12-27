"""Contrato da API externa (ADR-0066).

Para atualizar a referência, use
ODB_API_MODE=externa uv run python -m odb_api.app tests/contracts/openapi-externa.json
"""

import json
from pathlib import Path

from odb_api.app import create_app
from odb_api.config import ApiSettings

REFERENCE = Path(__file__).parent / "openapi-externa.json"


def test_external_openapi_matches_reference() -> None:
    current = json.loads(json.dumps(create_app(None, ApiSettings(mode="externa")).openapi()))
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    assert set(current["paths"]) == set(reference["paths"])
    assert current == reference
    for path, methods in current["paths"].items():
        assert not path.startswith(("/api/v1/portal/", "/api/v1/metrics", "/api/v1/contas"))
        for operation in methods.values():
            if path == "/health":
                assert "security" not in operation
            else:
                scheme = "Keycloak" if path.startswith("/api/v1/conta") else "ChavePessoal"
                assert operation["security"] == [{scheme: []}]
                assert current["components"]["securitySchemes"][scheme]["scheme"] == "bearer"
