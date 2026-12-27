#!/usr/bin/env bash
# Backup dos bancos da API externa da Vitrine (ADR-0066), rodado da Fábrica.
#
# odb_access (contas, chaves, consumo, auditoria) e keycloak (usuários, hashes de senha,
# segredos TOTP) só existem na Vitrine, como o odb_metrics. Os dumps ficam no servidor E
# são copiados para a Fábrica (cópia fora da Vitrine, CLAUDE.md §26.1), com modo 0600:
# o dump do keycloak permite trocar senhas e segundo fator.
#
# Uso (na raiz do repositório):  infrastructure/vitrine/backup-access.sh
#   - servidor: /srv/odb/backups/access/<banco>-<instante>.dump (mantém 30 de cada);
#   - Fábrica:  ${ODB_BACKUP_DIR:-./backups}/vitrine-access/ (mantém 90 de cada).
# Banco ainda não criado (identidade desligada): é pulado, sem erro.
# O deploy.sh chama este script antes das migrações do odb_access.
# Restauração: docs/runbooks/api-externa-identidade.md, seção "Backup e restauração".
set -euo pipefail

HOST="${ODB_VITRINE_HOST:?defina o destino SSH em ODB_VITRINE_HOST}"
REMOTE=/srv/odb
cd "$(git rev-parse --show-toplevel)"
DEST="${ODB_BACKUP_DIR:-./backups}/vitrine-access"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
umask 077
mkdir -p "$DEST"

for DB in odb_access keycloak; do
  NAME="$DB-$STAMP.dump"
  resultado=$(ssh -o BatchMode=yes "$HOST" "bash -s" <<REMOTO
set -euo pipefail
umask 077
mkdir -p -m 0700 $REMOTE/backups/access
cd $REMOTE/app
# </dev/null: sem ele o exec consome o resto deste script, que chega pela entrada padrão.
if ! docker compose --env-file .env exec -T postgres sh -c 'psql -U "\$POSTGRES_USER" -d postgres -tAc "SELECT datname FROM pg_database"' \
  </dev/null | grep -qx $DB; then
  echo pulado
  exit 0
fi
docker compose --env-file .env exec -T postgres sh -c 'pg_dump -U "\$POSTGRES_USER" -d $DB -Fc' \
  </dev/null > $REMOTE/backups/access/$NAME.tmp
mv $REMOTE/backups/access/$NAME.tmp $REMOTE/backups/access/$NAME
ls -1t $REMOTE/backups/access/$DB-*.dump | tail -n +31 | xargs -r rm -f
echo feito
REMOTO
)
  if [ "$resultado" = pulado ]; then
    echo "acesso: banco $DB ainda não existe; pulado"
    continue
  fi
  scp -q "$HOST:$REMOTE/backups/access/$NAME" "$DEST/$NAME"
  chmod 0600 "$DEST/$NAME"
  # Confere que o dump abre (lista o conteúdo, sem restaurar).
  docker compose exec -T postgres pg_restore --list < "$DEST/$NAME" >/dev/null \
    || { echo "ERRO: dump ilegível: $DEST/$NAME" >&2; exit 1; }
  ls -1t "$DEST"/"$DB"-*.dump | tail -n +91 | xargs -r rm -f
  echo "acesso: $DEST/$NAME ($(du -h "$DEST/$NAME" | cut -f1))"
done
