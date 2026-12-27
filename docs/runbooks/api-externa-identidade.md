# Runbook: identidade da API externa (Keycloak e odb_access)

Escopo: ADR-0066, passos E4b, E4c e E4d. Cobre o Keycloak, o banco `odb_access`, a CLI
`odb api-clients`, o serviço `api-externa`, a página "Minhas chaves" do portal e a página
de administração local.

**Regra:** pelo túnel da Cloudflare passam só a API externa (`/api/v1/*`, `/health`) e as
telas de login do realm `odb` (`/auth/realms/odb/*`, `/auth/resources/*`), no host
`api.opendatabrasil.org`. O console do Keycloak, o realm `master` e a CLI nunca passam: o
Caddy responde 404 a eles, e o console escuta só em `127.0.0.1:8180`, usado por túnel SSH.

## O que existe

| Peça | Onde | Observação |
|---|---|---|
| Bancos `keycloak` e `odb_access` | PostgreSQL da Vitrine | criados por `infrastructure/postgres/init/03-access-database.sh` |
| Papéis | `odb_keycloak`, `odb_access_admin`, `odb_access_api` | senhas no `.env` da Vitrine, geradas pelo `deploy.sh` |
| Tabelas do `odb_access` | migrações em `packages/catalog/src/odb_catalog/access_migrations` | aplicadas pelo serviço `access-migrate` a cada deploy |
| Keycloak 26.8.4 | serviço `keycloak`, perfil `identidade` | realm versionado em `infrastructure/vitrine/keycloak/realm-odb.json` |
| CLI | serviço `access-admin`, perfil `identidade` | `odb api-clients ...` com o papel `odb_access_admin` |
| Planos (quotas) | `configs/api_externa/planos.toml` | números do piloto aprovados em 27/12/2026 |
| API externa | serviço `api-externa`, perfil `identidade` | `ODB_API_MODE=externa`, 1 processo, 3 GiB; Valkey na base 1 |
| Borda | bloco `http://{$ODB_API_EXTERNA_HOST}` do `Caddyfile`, rede `externa` | log sem IP, sem query de `/conta/retorno` e sem `request>uri` na API |
| Minhas chaves | portal, rotas `/conta/*` | desligada até `ODB_IDENTITY_ENABLED=true`; sem isso, tudo em `/conta` dá 404 |

## Primeira subida do Keycloak

1. Faça o deploy normal. Ele cria as senhas, os bancos, o backup e as migrações.
2. No servidor, em `/srv/odb/app`:

   ```bash
   docker compose --env-file .env --profile identidade up -d --wait keycloak
   ```

   A primeira partida importa o realm `odb` e leva cerca de 35 s. O contêiner usa cerca
   de 700 MiB, num teto de 1 GiB.
3. Na Fábrica, abra o túnel e acesse o console:

   ```bash
   ssh -N -L 8180:127.0.0.1:8180 <servidor>
   # navegador: http://127.0.0.1:8180/auth/admin/
   ```

4. Entre com o administrador temporário. O usuário é `odb-inicial`, e a senha é
   `ODB_KEYCLOAK_BOOTSTRAP_PASSWORD`, no `.env` do servidor. Leia a senha com `grep`, sem
   imprimir o resto do arquivo.
5. No realm **master**:
   - crie o administrador definitivo, com o papel `admin`;
   - defina a senha dele, com 12 caracteres ou mais;
   - marque a ação obrigatória **Configure OTP**.
6. Saia, entre com o administrador definitivo e cadastre o TOTP.
7. Apague o usuário `odb-inicial`. Remova `ODB_KEYCLOAK_BOOTSTRAP_PASSWORD` do `.env` só
   depois de confirmar que o login definitivo funciona.

O realm só é importado se ainda não existir. Mudança feita depois no
`realm-odb.json` não chega ao banco sozinha: aplique pelo console e atualize o arquivo
no mesmo commit.

## Abertura externa (E4c)

Faça na homologação antes da VPS, e só depois da data da exceção do Keycloak (ADR-0066).

1. **Frontend URL do realm master.** Pelo túnel SSH, no console, em *Realm settings* do
   realm **master**, defina *Frontend URL* como `http://127.0.0.1:8180/auth`. Sem isso, o
   console anuncia o host público ao trocar `ODB_KEYCLOAK_URL`. Confira depois que o
   emissor do master é o loopback e o do `odb` é o público.
2. **`.env` da Vitrine.** Preencha:
   - `ODB_API_EXTERNA_HOST=api.opendatabrasil.org`;
   - `ODB_KEYCLOAK_URL=https://api.opendatabrasil.org/auth`;
   - `ODB_KEYCLOAK_PORTAL_URL` e `ODB_PORTAL_PUBLIC_URL` com a URL pública do portal (as
     URIs de retorno do realm saem daí; reimporte ou ajuste pelo console);
   - `ODB_API_EXTERNA_TERMS_VERSION` só quando houver texto de termos aprovado (vazio,
     a página não pede aceite).
   O `deploy.sh` gera `ODB_PORTAL_SESSION_SECRET` (32 bytes). Trocar o segredo encerra
   todas as sessões do portal.
3. **Subida:**

   ```bash
   docker compose --env-file .env --profile identidade up -d --wait keycloak api-externa
   ```

4. **Túnel da Cloudflare.** No túnel fixo, adicione a rota pública
   `api.opendatabrasil.org` → serviço `http://caddy:80`, com **HTTP Host Header** igual a
   `api.opendatabrasil.org`. Não crie rota para `127.0.0.1:8180` nem para outro caminho.
5. **Conferência de fora** (de outra rede):
   - `curl -s https://api.opendatabrasil.org/health` responde 200;
   - `/auth/admin/` e `/auth/realms/master/` respondem 404;
   - `/api/v1/catalog` sem chave responde 401; com chave, 200 e os cabeçalhos
     `RateLimit-*` e `X-ODB-*`.
6. **Página Minhas chaves.** Com o resto conferido, `ODB_IDENTITY_ENABLED=true` no `.env`
   e recrie o portal. O ícone da chave aparece no cabeçalho (o navegador consulta
   `/conta/situacao`, que responde 204 com `X-ODB-Identidade: on|off`). Para desligar,
   volte a `false` e recrie o portal: as chaves já emitidas continuam valendo na API.

Limites da API externa (variáveis `ODB_API_EXTERNA_*` da API):

- antes da autenticação, 120 pedidos por minuto por IP e 20 respostas 401 por IP em 10
  minutos; acima disso, 429 com `Retry-After`;
- depois, as quotas do plano da chave e, só para os pedidos que passam nelas, o teto global
  do serviço (`[global]` do `planos.toml`);
- sem Valkey, os contadores valem por processo por 30 s, com aviso no log;
- uma revogação ou suspensão feita pela CLI pode levar até 30 s para valer (cache da
  verificação de chaves); a revogação pela página vale na hora para a própria chave.

## E-mail e cadastro aberto (E4d)

- O Keycloak envia verificação de e-mail e recuperação de senha pelo SMTP do portal,
  com remetente `portal@opendatabrasil.org`. Preencha no `.env` da Vitrine
  `ODB_KC_SMTP_HOST`, `ODB_KC_SMTP_PORT`, `ODB_KC_SMTP_USER` e `ODB_KC_SMTP_PASSWORD`
  (STARTTLS por padrão) **antes** da primeira subida: o realm só lê essas variáveis na
  importação. Num realm já importado, ajuste em *Realm settings → Email* pelo console e
  use *Test connection*.
- `ODB_API_EXTERNA_SIGNUP_PLAN=piloto` faz a conta nascer no primeiro acesso de quem
  confirmou o e-mail. Vazio, só entram contas criadas pela administração.
- Termos: `ODB_API_EXTERNA_TERMS_VERSION` igual à linha "Versão" de `TERMOS-DE-USO.md`.
  Ao mudar o texto, suba a versão nos dois lugares; criar chave passa a pedir o novo
  aceite.

## Página de administração (E4d)

- Serviços `access-admin-api` (só na rede `admin`, sem porta) e `portal-admin` (só em
  `127.0.0.1:3002` no servidor). Nenhum dos dois passa pelo Caddy nem pelo túnel.
- Subida: `docker compose --env-file .env --profile identidade up -d --wait
  access-admin-api portal-admin`.
- Acesso, da Fábrica: `ssh -N -L 3002:127.0.0.1:3002 <servidor>` e, no navegador,
  `http://127.0.0.1:3002/admin`. O login abre as telas do Keycloak em `ODB_KEYCLOAK_URL`:
  antes da abertura externa (que ainda aponta para `127.0.0.1:8180`), abra também
  `-L 8180:127.0.0.1:8180` no mesmo túnel.
- Para dar acesso a alguém: no console do Keycloak (realm `odb`), atribua o papel
  `odb-admin` ao usuário. No primeiro login pela administração, ele cadastra o TOTP; sem
  o segundo fator, a API responde 403 `segundo_fator`.
- Toda ação da página entra na auditoria com o ator `admin:<usuário>`. A CLI continua
  valendo quando a página estiver fora do ar.
- O `deploy.sh` gera `ODB_KEYCLOAK_ADMIN_API_SECRET` (segredo do cliente de
  introspecção) e `ODB_ADMIN_SESSION_SECRET`. Trocar o primeiro exige atualizar o
  segredo do cliente `odb-admin-api` no console; trocar o segundo encerra as sessões.
- Num realm importado antes da E4d, as mudanças desta etapa (SMTP, cadastro, clientes
  `odb-admin` e `odb-admin-api`, mapa LoA) não chegam sozinhas: aplique pelo console,
  conferindo com `realm-odb.json`.

## Contas e chaves (CLI)

No servidor, em `/srv/odb/app`, prefixe cada comando com
`docker compose --env-file .env --profile identidade run --rm access-admin`:

```bash
... contas criar --email pessoa@exemplo.org --nome "Nome ou organização" --plano piloto
... contas listar
... chaves emitir pessoa@exemplo.org --rotulo "Power BI" --dias 365
... chaves listar pessoa@exemplo.org
... chaves revogar <prefixo> --motivo "vazou num arquivo compartilhado"
... contas suspender pessoa@exemplo.org --motivo "uso acima do combinado"
... contas reativar pessoa@exemplo.org --motivo "conversado por e-mail"
... contas plano pessoa@exemplo.org <plano>
... auditoria --limite 50
... planos
```

- Passe `-e ODB_ACCESS_ACTOR=<seu nome>` para que a auditoria registre quem agiu. Sem ele,
  fica `cli:<usuário do sistema>`.
- A chave emitida aparece **uma única vez**, na saída padrão. Entregue à pessoa por
  canal seguro e não a guarde. Se ela perder a chave, revogue e emita outra.
- Nenhum comando apaga contas, chaves ou auditoria: o papel admin nem tem permissão
  para isso. Uma conta encerrada fica suspensa.

## Backup e restauração

- `infrastructure/vitrine/backup-access.sh` roda da Fábrica e o `deploy.sh` o chama antes
  das migrações.
- Ele guarda os dumps de `odb_access` e `keycloak`: 30 no servidor, em
  `/srv/odb/backups/access`, e 90 na Fábrica, em `backups/vitrine-access`, com modo 0600.
  O dump do Keycloak tem hashes de senha e segredos TOTP: trate-o como credencial.
- Restauração, com o Keycloak parado:

  ```bash
  docker compose --env-file .env --profile identidade stop keycloak
  docker compose --env-file .env exec -T postgres sh -c \
    'pg_restore -U "$POSTGRES_USER" -d odb_access --clean --if-exists --single-transaction' \
    < odb_access-<instante>.dump
  docker compose --env-file .env exec -T postgres sh -c \
    'pg_restore -U "$POSTGRES_USER" -d keycloak --clean --if-exists --single-transaction' \
    < keycloak-<instante>.dump
  docker compose --env-file .env --profile identidade up -d --wait keycloak
  ```

## Testes

- Unitários: `tests/unit/catalog/test_api_access.py` (formato das chaves, planos, realm).
- API externa: `tests/unit/api/test_external.py` e o contrato
  `tests/contracts/openapi-externa.json` (o do portal não muda).
- Borda: `tests/vitrine/check_api_externa.py` (Caddy fixado, serviços falsos) e
  `infrastructure/scripts/caddy_log_check.sh` (log sem IP nem código OIDC).
- Portal: `design-system/portal/src/app/conta/*.test.ts*` e
  `src/lib/identity/identity.test.ts`.
- Integração: `tests/integration/test_access_db.py`, no banco `odb_access_test` do
  Compose local. Exige `ODB_KEYCLOAK_DB_PASSWORD`, `ODB_ACCESS_ADMIN_PASSWORD` e
  `ODB_ACCESS_API_PASSWORD` no `.env`. Num volume do PostgreSQL já existente, rode uma vez:

  ```bash
  docker compose exec -T postgres bash /docker-entrypoint-initdb.d/03-access-database.sh
  ```
