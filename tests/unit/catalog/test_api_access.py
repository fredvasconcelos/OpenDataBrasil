"""Chaves, planos e realm da API externa (ADR-0066), sem banco."""

import json
from pathlib import Path

import pytest

from odb_catalog.api_access import (
    AccessError,
    generate_key,
    load_plans,
    normalize_email,
    parse_key,
    secret_digest,
)

ROOT = Path(__file__).resolve().parents[3]


def test_chave_tem_o_formato_da_adr_e_volta_ao_segredo() -> None:
    prefix, secret, token = generate_key()
    assert token.startswith(f"odb_{prefix}_")
    assert len(prefix) == 8
    assert len(secret) == 32
    assert len(token) == len("odb_") + 8 + 1 + 43
    assert parse_key(token) == (prefix, secret)
    assert len(secret_digest(secret)) == 32


def test_chaves_sorteadas_nao_se_repetem() -> None:
    tokens = {generate_key()[2] for _ in range(200)}
    assert len(tokens) == 200


@pytest.mark.parametrize(
    "mutate",
    [
        lambda t: t[:-1],  # segredo curto
        lambda t: t + "A",  # segredo longo
        lambda t: t.replace("odb_", "odx_", 1),
        lambda t: t.upper(),  # prefixo em maiúsculas
        lambda t: " " + t,
        lambda t: t.replace("_", "-", 1),
        lambda t: "",
    ],
)
def test_chave_mal_formada_e_recusada(mutate: object) -> None:
    token = generate_key()[2]
    assert parse_key(mutate(token)) is None  # type: ignore[operator]


def test_email_normalizado_e_validado() -> None:
    assert normalize_email("  Pessoa@Exemplo.ORG ") == "pessoa@exemplo.org"
    for bad in ("sem-arroba", "a@b", "a b@c.org", "x" * 250 + "@a.org"):
        with pytest.raises(AccessError):
            normalize_email(bad)


def test_planos_do_repositorio_sao_validos() -> None:
    limits, plans = load_plans(ROOT / "configs/api_externa/planos.toml")
    assert "piloto" in plans
    piloto = plans["piloto"]
    assert piloto.requests_per_minute <= limits.requests_per_minute
    assert piloto.burst >= 1
    assert limits.expensive_concurrent >= 1


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        ("[planos.a]\n", "faltam"),
        (
            "[global]\nrequisicoes_por_minuto=10\nrequisicoes_por_dia=10\n"
            "consultas_caras_simultaneas=1\n[planos.Maiusculo]\nrajada=1\n",
            "nome inválido",
        ),
        (
            "[global]\nrequisicoes_por_minuto=10\nrequisicoes_por_dia=10\n"
            "consultas_caras_simultaneas=1\n[planos.a]\nrequisicoes_por_minuto=0\n",
            "inteiro positivo",
        ),
        (
            "[global]\nrequisicoes_por_minuto=10\nrequisicoes_por_dia=10\n"
            "consultas_caras_simultaneas=1\n[planos.a]\nrequisicoes_por_minuto=11\nrajada=1\n"
            "requisicoes_por_dia=1\nlinhas_por_dia=1\n",
            "teto global",
        ),
    ],
)
def test_planos_invalidos_sao_recusados(tmp_path: Path, body: str, fragment: str) -> None:
    path = tmp_path / "planos.toml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(AccessError, match=fragment):
        load_plans(path)


def test_realm_do_keycloak_fecha_o_que_a_adr_pede() -> None:
    """Sem cadastro aberto, com bloqueio por força bruta e só código com PKCE S256."""
    realm = json.loads(
        (ROOT / "infrastructure/vitrine/keycloak/realm-odb.json").read_text(encoding="utf-8")
    )
    assert realm["realm"] == "odb"
    assert realm["registrationAllowed"] is False
    assert realm["bruteForceProtected"] is True
    assert realm["sslRequired"] == "external"
    assert "length(12)" in realm["passwordPolicy"]
    for client in realm["clients"]:
        assert client["implicitFlowEnabled"] is False
        assert client["directAccessGrantsEnabled"] is False
        assert client["attributes"]["pkce.code.challenge.method"] == "S256"
        assert all("*" not in uri for uri in client["redirectUris"])
