"""Contrato do realm importado na primeira partida do Keycloak (ADR-0066)."""

import json
from pathlib import Path
from typing import Any

import pytest

REALM_PATH = Path(__file__).resolve().parents[3] / "infrastructure/vitrine/keycloak/realm-odb.json"


@pytest.fixture(scope="module")
def realm() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(REALM_PATH.read_text(encoding="utf-8"))
    return data


@pytest.fixture(scope="module")
def clients(realm: dict[str, Any]) -> dict[str, Any]:
    return {client["clientId"]: client for client in realm["clients"]}


def test_cadastro_por_email_com_verificacao_e_recuperacao(realm: dict[str, Any]) -> None:
    assert realm["realm"] == "odb"
    assert realm["sslRequired"] == "external"
    assert realm["bruteForceProtected"] is True
    assert "length(12)" in realm["passwordPolicy"]
    for property_name in (
        "registrationAllowed",
        "registrationEmailAsUsername",
        "loginWithEmailAllowed",
        "verifyEmail",
        "resetPasswordAllowed",
    ):
        assert realm[property_name] is True
    assert realm["smtpServer"] == {
        "host": "${ODB_KC_SMTP_HOST}",
        "port": "${ODB_KC_SMTP_PORT}",
        "from": "${ODB_KC_SMTP_FROM}",
        "fromDisplayName": "${ODB_KC_SMTP_FROM_DISPLAY_NAME}",
        "auth": "${ODB_KC_SMTP_AUTH}",
        "user": "${ODB_KC_SMTP_USER}",
        "password": "${ODB_KC_SMTP_PASSWORD}",
        "starttls": "${ODB_KC_SMTP_STARTTLS}",
        "ssl": "${ODB_KC_SMTP_SSL}",
    }


@pytest.mark.parametrize("client_id", ["odb-portal", "odb-admin"])
def test_clientes_publicos_usam_codigo_pkce(client_id: str, clients: dict[str, Any]) -> None:
    client = clients[client_id]
    assert client["publicClient"] is True
    assert client["standardFlowEnabled"] is True
    assert client["implicitFlowEnabled"] is False
    assert client["directAccessGrantsEnabled"] is False
    assert client["serviceAccountsEnabled"] is False
    assert client["attributes"]["pkce.code.challenge.method"] == "S256"
    assert all("*" not in uri for uri in client["redirectUris"])


def test_portal_tem_escopo_email_e_browser_padrao(clients: dict[str, Any]) -> None:
    portal = clients["odb-portal"]
    assert "email" in portal["defaultClientScopes"]
    assert "minimum.acr.value" not in portal["attributes"]
    assert "browser" not in portal.get("authenticationFlowBindingOverrides", {})


def test_admin_exige_nivel_otp_no_fluxo_do_cliente(
    realm: dict[str, Any], clients: dict[str, Any]
) -> None:
    client = clients["odb-admin"]
    assert client["redirectUris"] == ["http://127.0.0.1:3002/admin/retorno"]
    assert client["attributes"]["post.logout.redirect.uris"] == "http://127.0.0.1:3002/admin"
    assert client["attributes"]["minimum.acr.value"] == "otp"
    assert json.loads(realm["attributes"]["acr.loa.map"]) == {"senha": 1, "otp": 2}
    flows = {flow["alias"]: flow for flow in realm["authenticationFlows"]}
    browser = flows["Administração ODB"]
    assert client["authenticationFlowBindingOverrides"]["browser"] == browser["id"]
    password, step_up = browser["authenticationExecutions"]
    assert password["authenticator"] == "auth-username-password-form"
    assert password["requirement"] == "REQUIRED"
    assert step_up["requirement"] == "CONDITIONAL"
    condition, otp = flows[step_up["flowAlias"]]["authenticationExecutions"]
    assert condition["authenticator"] == "conditional-level-of-authentication"
    assert otp["authenticator"] == "auth-otp-form"
    assert otp["requirement"] == "REQUIRED"
    config = next(
        config
        for config in realm["authenticatorConfig"]
        if config["alias"] == condition["authenticatorConfig"]
    )
    assert config["config"] == {"loa-condition-level": "2", "loa-max-age": "0"}


def test_api_admin_so_tem_introspeccao_e_audiencia_do_token_admin(clients: dict[str, Any]) -> None:
    api = clients["odb-admin-api"]
    assert api["secret"] == "${ODB_KEYCLOAK_ADMIN_API_SECRET}"
    assert api["clientAuthenticatorType"] == "client-secret"
    for property_name in (
        "publicClient",
        "standardFlowEnabled",
        "implicitFlowEnabled",
        "directAccessGrantsEnabled",
        "serviceAccountsEnabled",
    ):
        assert api[property_name] is False
    assert api["redirectUris"] == []
    mapper = next(
        mapper
        for mapper in clients["odb-admin"]["protocolMappers"]
        if mapper["protocolMapper"] == "oidc-audience-mapper"
    )
    assert mapper["config"]["included.client.audience"] == "odb-admin-api"
    assert mapper["config"]["access.token.claim"] == "true"
