#!/usr/bin/env bash
# Lista os releases fixados pelas APIs em execução para protegê-los na retenção da Gold.
# Uso: infrastructure/scripts/releases_servidos.sh
# Repita os argumentos impressos em "odb gold retencao relatorio" e "odb gold retencao aplicar".
set -euo pipefail

formato='{{range .Config.Env}}{{if eq (index (split . "=") 0) "ODB_REVIEW_RELEASE_ID" "ODB_API_CONTAS_RELEASE_ID"}}{{println .}}{{end}}{{end}}'
uuid='^[[:xdigit:]]{8}(-[[:xdigit:]]{4}){3}-[[:xdigit:]]{12}$'
declare -A servidos=()
conteineres=$(docker ps -q)
while IFS= read -r conteiner; do
    [[ -n $conteiner ]] || continue
    variaveis=$(docker inspect --format "$formato" "$conteiner")
    while IFS='=' read -r nome valor; do
        case "$nome" in
            ODB_REVIEW_RELEASE_ID|ODB_API_CONTAS_RELEASE_ID)
                [[ -n $valor ]] || continue
                if [[ ! $valor =~ $uuid ]]; then
                    printf 'UUID inválido em %s no contêiner %s.\n' "$nome" "$conteiner" >&2
                    exit 1
                fi
                servidos[${valor,,}]=1
                ;;
        esac
    done <<< "$variaveis"
done <<< "$conteineres"

for id in "${!servidos[@]}"; do
    printf -- '--servido %s\n' "$id"
done | sort
