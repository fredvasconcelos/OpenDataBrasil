#!/usr/bin/env bash
# Backup do catálogo PostgreSQL e conferência opcional da Bronze (docs/runbooks/backup.md).
#
# Desde a B6 da ADR-0070, este script não copia mais a Bronze para backups/bronze no
# mesmo SSD. O backup externo da Bronze é feito com `odb bronze backup-gravar` no HD
# externo (runbook docs/runbooks/retencao-bronze.md, seção 6).
#
# Destino: ODB_BACKUP_DIR (no .env ou no ambiente); padrão: ./backups na raiz do
# projeto, fora do Git.
#
# Uso:
#   infrastructure/scripts/backup.sh            # dump do catálogo
#   infrastructure/scripts/backup.sh --verify   # também confere os artefatos stored no
#                                               # volume Bronze (original ou .gz)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

env_value() {  # lê uma variável do .env sem executar o arquivo
  [ -f .env ] || return 0
  { grep -E "^$1=" .env || true; } | tail -n1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//'
}

VERIFY=0
for arg in "$@"; do
  case "$arg" in
    --verify) VERIFY=1 ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "opção desconhecida: $arg" >&2; exit 2 ;;
  esac
done

DEST="${ODB_BACKUP_DIR:-$(env_value ODB_BACKUP_DIR)}"
DEST="${DEST:-$ROOT/backups}"
case "$DEST" in /*) ;; *) DEST="$ROOT/$DEST" ;; esac
KEEP="${ODB_BACKUP_KEEP_DUMPS:-$(env_value ODB_BACKUP_KEEP_DUMPS)}"
KEEP="${KEEP:-14}"
PROJECT="${COMPOSE_PROJECT_NAME:-opendatabrasil}"
IMAGE="${ODB_BACKUP_IMAGE:-opendatabrasil/odb:${ODB_IMAGE_TAG:-dev}}"
PG_USER="$(env_value POSTGRES_USER)"; PG_USER="${PG_USER:-postgres}"
PG_DB="$(env_value POSTGRES_DB)"; PG_DB="${PG_DB:-odb}"
STAMP="$(date -u +%Y%m%dt%H%M%Sz)"

mkdir -p "$DEST/catalog"
echo "destino: $DEST"

# 1. Catálogo: dump no formato custom (pg_restore), com retenção dos últimos $KEEP.
DUMP="$DEST/catalog/odb-$STAMP.dump"
docker compose exec -T postgres pg_dump -U "$PG_USER" -d "$PG_DB" -Fc > "$DUMP.part"
mv "$DUMP.part" "$DUMP"
echo "catálogo: $(basename "$DUMP") ($(du -h "$DUMP" | cut -f1))"
ls -1t "$DEST"/catalog/odb-*.dump | tail -n +"$((KEEP + 1))" | xargs -r rm --

# Lista dos artefatos guardados e seus SHA-256, lida antes da conferência (ver o passo 2).
LIST="$DEST/catalog/checksums-$STAMP.txt"
trap 'rm -f "$LIST"' EXIT
if [ "$VERIFY" = 1 ]; then
  docker compose exec -T postgres psql -U "$PG_USER" -d "$PG_DB" -Atc \
    "SELECT checksum_sha256 || '  ' || replace(storage_uri, 'file:///lakehouse/bronze/', '')
       FROM operations.bronze_artifact WHERE ingestion_status = 'stored'" > "$LIST"
fi

# 2. Conferência opcional: lê cada artefato stored no próprio volume (original ou .gz)
#    e compara o SHA-256 do conteúdo com o catálogo. Artefatos gravados depois da lista
#    entram na conferência da próxima execução.
if [ "$VERIFY" = 1 ]; then
  docker run --rm --user "$(id -u):$(id -g)" \
    -v "${PROJECT}_lake_bronze:/src:ro" -v "$LIST:/list:ro" \
    --entrypoint odb "$IMAGE" bronze conferir-volume --lista /list --raiz /src
fi
