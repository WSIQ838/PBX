#!/bin/sh
set -eu
app_password=$(cat /run/pbx-core/app-password)
case "$app_password" in *[!a-f0-9]*) echo 'Invalid app password format' >&2; exit 1;; esac
case "${POSTGRES_PASSWORD:-}" in *[!a-f0-9]*) echo 'Invalid bootstrap password format' >&2; exit 1;; esac
[ "${#app_password}" -eq 64 ] && [ "${#POSTGRES_PASSWORD}" -eq 64 ] && [ "$app_password" != "$POSTGRES_PASSWORD" ] || {
    echo 'Provision two independent 64-hex passwords' >&2; exit 1;
}
export PBX_CORE_LAB_APP_PASSWORD="$app_password"
unset app_password
PGOPTIONS='-c log_statement=none -c log_min_error_statement=panic' \
psql -X -q --no-password --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -v ON_ERROR_STOP=1 -f /run/pbx-core/schema.sql
unset PBX_CORE_LAB_APP_PASSWORD
