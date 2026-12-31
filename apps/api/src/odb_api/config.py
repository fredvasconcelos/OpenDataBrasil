"""Configuração da API.

As conexões (PostgreSQL com o papel ``odb_reader``, lakehouse e limites do
DuckDB) vêm de ``odb_common.Settings``. Aqui ficam só os parâmetros do serviço
HTTP, com o prefixo ``ODB_API_``.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from odb_api.powerbi.escapes import validar_servidor


class ApiSettings(BaseSettings):
    """Parâmetros do serviço HTTP."""

    model_config = SettingsConfigDict(env_prefix="ODB_API_", extra="ignore", frozen=True)

    mode: Literal["portal", "externa", "admin"] = "portal"
    externa_url: Annotated[str, AfterValidator(validar_servidor)] = "https://api.opendatabrasil.org"
    externa_ip_per_minute: int = Field(default=120, ge=1)
    externa_auth_failures_per_10min: int = Field(default=20, ge=1)
    externa_page_max: int = Field(default=10_000, ge=1, le=10_000)
    externa_max_response_bytes: int = Field(default=5 * 1024 * 1024, ge=1)
    externa_terms_version: str = ""
    externa_signup_plan: str = ""
    # Parquet dos dados planos prontos para leituras por intervalo (ADR-0067). Vazio
    # usa a pasta temporária do sistema.
    externa_flat_cache_dir: str = ""
    externa_flat_cache_seconds: int = Field(default=3600, ge=1)
    keycloak_userinfo_url: str = ""
    keycloak_client_id: str = "odb-portal"
    keycloak_introspection_url: str = ""
    keycloak_admin_api_secret: SecretStr = SecretStr("")
    keycloak_admin_client_id: str = "odb-admin"
    externa_max_active_keys: int = Field(default=5, ge=1)

    @property
    def page_limit(self) -> int:
        return self.externa_page_max if self.mode == "externa" else self.page_max

    scope: str = "demografia"
    portal_config_dir: str = "configs/portal"
    dictionaries_dir: str = "docs/data_catalog/dicionarios-2026-11-26"
    # Taxonomia do panorama (ADR-0010). Vazio: navegação só com os KPIs do portal.
    panorama_path: str = "configs/catalog/panorama.toml"
    # Escala de exibição das unidades (ADR-0047, D2): só descreve a tela nos metadados.
    display_units_path: str = "configs/catalog/unidades.toml"
    # Origens do portal autorizadas (CORS restritivo, §18.5).
    cors_origins: tuple[str, ...] = ("http://localhost:3000",)
    # Por quanto tempo o release ativo lido do PostgreSQL é reaproveitado.
    release_ttl_s: float = Field(default=5.0, ge=0)
    page_max: int = Field(default=1000, ge=1, le=10_000)
    # Revisões nativas podem restringir a consulta aos valores publicados.
    derived_queries_enabled: bool = True
    # Plano D, D6 (19/11/2026): a janela já permite escolher UF e períodos.
    # Teto padrão de 10 mil; os dois LSPA preservam os 200 mil de 18/11/2026.
    # O motor continua com orçamento próprio para exportações.
    export_max_rows: int = Field(default=10_000, ge=1)
    # Limite simples por IP; 0 desliga. Cache e limites finos ficam para a Fase 7.
    rate_limit_per_minute: int = Field(default=600, ge=0)
    # V1 (13/12/2026): Valkey comum a todos os processos (ex.: valkey://valkey:6379/0).
    # Vazio: balde por processo. Sem Valkey disponível, cai para o balde, com aviso.
    rate_limit_valkey_url: str = ""
    # Redes (CIDR) dos proxies cujo X-Forwarded-For é aceito para identificar o cliente.
    # Na Vitrine, a rede interna do portal; vazio: só o IP da conexão (cada proxy vira
    # um único cliente e o limite passaria a valer para o site inteiro).
    trusted_proxies: tuple[str, ...] = ()
    # Cache de respostas por release, por processo (MiB); 0 desliga. Ligado na Vitrine.
    response_cache_mb: int = Field(default=0, ge=0, le=4096)
    geometry_cache_size: int = Field(default=8, ge=1)
    # Índices de metadados gerados na Fábrica por release (M2 do merge SIDRA); vazio:
    # calculados na primeira consulta.
    metadata_index_dir: str = ""
    # Monta o release na partida de cada processo, um de cada vez (beta, 14/12/2026).
    # Desligado por padrão: testes e API local não pagam a montagem. Ligado na Vitrine.
    warm_on_start: bool = False
    # Arquivo da trava entre os processos do contêiner; vazio: odb-api-warm.lock no temporário.
    warm_lock_path: str = ""
    # Bloco de contas públicas (ADR-0037): escopo com release próprio.
    contas_scope: str = "contas"
    # Homologação local: serve este release (validado ou ativo) em vez do ativo do escopo.
    # Vazio em produção. Nunca serve release reprovado.
    contas_release_id: str = ""
