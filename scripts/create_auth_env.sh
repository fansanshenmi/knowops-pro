#!/usr/bin/env bash
# Generate once in this release directory; never overwrite or print secret values.
set -euo pipefail
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
cd "$project_dir"
command -v openssl >/dev/null
if [[ -e .env.auth || -L .env.auth ]]; then
    printf 'Existing .env.auth preserved; refusing to overwrite.\n' >&2
    exit 1
fi
umask 077
(
    set -C
    {
        printf 'JWT_SECRET_KEY='
        openssl rand -hex 32
        for role in ADMIN OPERATOR REVIEWER; do
            printf 'DEMO_%s_PASSWORD=' "$role"
            openssl rand -hex 24
        done
    } > .env.auth
)
printf 'Private .env.auth created; values are not displayed.\n'
