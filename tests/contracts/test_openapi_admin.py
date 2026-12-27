"""Contrato da administração local (ADR-0066).

Para atualizar a referência, use
ODB_API_MODE=admin uv run python -m odb_api.app tests/contracts/openapi-admin.json
"""

import json
from pathlib import Path

from odb_api.app import create_app
from odb_api.config import ApiSettings

REFERENCE = Path(__file__).parent / "openapi-admin.json"


def test_admin_openapi_matches_reference() -> None:
    current = json.loads(json.dumps(create_app(None, ApiSettings(mode="admin")).openapi()))
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    assert current == reference
    assert current["components"]["securitySchemes"]["Keycloak"]["scheme"] == "bearer"
    expected = {
        "sessao": {"get"},
        "contas": {"get", "post"},
        "contas/situacao": {"post"},
        "contas/plano": {"post"},
        "chaves": {"get", "post"},
        "chaves/{prefix}/revogar": {"post"},
        "auditoria": {"get"},
        "planos": {"get"},
        "uso": {"get"},
    }
    paths = current["paths"]
    assert set(paths) == {"/health", *("/api/v1/admin/" + name for name in expected)}
    assert set(paths["/health"]) == {"get"}
    assert "security" not in paths["/health"]["get"]
    for name, methods in expected.items():
        operations = paths["/api/v1/admin/" + name]
        assert set(operations) == methods
        for operation in operations.values():
            assert operation["security"] == [{"Keycloak": []}]
