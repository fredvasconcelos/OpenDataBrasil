#!/usr/bin/env bash
# Bancos da API externa (ADR-0066): odb_access e keycloak, separados do catálogo.
#
# Como o odb_metrics (ADR-0027), ficam fora do banco do catálogo: o deploy da Vitrine
# restaura o catálogo da Fábrica com `pg_restore --clean`, e estes bancos só existem na
# Vitrine (contas, chaves e auditoria não vêm da Fábrica).
#
#   odb_keycloak      -> dono do banco keycloak (só o Keycloak conecta nele)
#   odb_access_admin  -> CLI `odb api-clients` e página de administração (E4d)
#   odb_access_api    -> serviço api-externa (E4c): lê chaves e soma o consumo
#   odb_owner         -> dono do odb_access e das tabelas (roda as migrações)
#
# As tabelas e as permissões vêm das migrações (`odb api-clients migrar`), não daqui.
#
# Roda sozinho na primeira inicialização (volume vazio), depois do 02. É idempotente:
# para criar ou atualizar numa instalação existente, rode de novo
#   docker compose exec -T postgres bash /docker-entrypoint-initdb.d/03-access-database.sh
# (as senhas vêm do ambiente do contêiner e são reaplicadas a cada execução).
#
# Sem as três senhas (Fábrica, CI, desenvolvimento sem identidade), não faz nada.
set -euo pipefail

if [ -z "${ODB_KEYCLOAK_DB_PASSWORD:-}" ] || [ -z "${ODB_ACCESS_ADMIN_PASSWORD:-}" ] \
  || [ -z "${ODB_ACCESS_API_PASSWORD:-}" ]; then
  echo "03-access-database: senhas da identidade ausentes; odb_access e keycloak não criados"
  exit 0
fi

# Nome do banco de acesso: odb_access; os testes de integração usam odb_access_test.
ACCESS_DB="${ODB_ACCESS_DATABASE:-odb_access}"
case "$ACCESS_DB" in
  odb_access | odb_access_test) ;;
  *) echo "03-access-database: ODB_ACCESS_DATABASE inválido: $ACCESS_DB" >&2; exit 1 ;;
esac

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v access_db="$ACCESS_DB" \
  -v keycloak_pw="$ODB_KEYCLOAK_DB_PASSWORD" \
  -v admin_pw="$ODB_ACCESS_ADMIN_PASSWORD" \
  -v api_pw="$ODB_ACCESS_API_PASSWORD" <<'SQL'
SELECT 'CREATE ROLE odb_keycloak LOGIN CONNECTION LIMIT 10'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'odb_keycloak')\gexec
SELECT 'CREATE ROLE odb_access_admin LOGIN CONNECTION LIMIT 5'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'odb_access_admin')\gexec
SELECT 'CREATE ROLE odb_access_api LOGIN CONNECTION LIMIT 10'
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'odb_access_api')\gexec
ALTER ROLE odb_keycloak PASSWORD :'keycloak_pw';
ALTER ROLE odb_access_admin PASSWORD :'admin_pw';
ALTER ROLE odb_access_api PASSWORD :'api_pw';

-- Keycloak: banco e schema dele; o próprio Keycloak cria as tabelas.
SELECT 'CREATE DATABASE keycloak OWNER odb_keycloak'
 WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'keycloak')\gexec
REVOKE ALL ON DATABASE keycloak FROM PUBLIC;
GRANT CONNECT ON DATABASE keycloak TO odb_keycloak;

-- Contas, chaves, consumo e auditoria da API externa.
SELECT format('CREATE DATABASE %I OWNER odb_owner', :'access_db')
 WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'access_db')\gexec
REVOKE ALL ON DATABASE :"access_db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"access_db" TO odb_owner, odb_access_admin, odb_access_api;

\connect keycloak
ALTER SCHEMA public OWNER TO odb_keycloak;
REVOKE ALL ON SCHEMA public FROM PUBLIC;

\connect :"access_db"
ALTER SCHEMA public OWNER TO odb_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO odb_access_admin, odb_access_api;
SQL
