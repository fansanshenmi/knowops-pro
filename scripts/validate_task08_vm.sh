#!/usr/bin/env bash
# Run only from a fresh knowops-task08-* clone on the authorized VM.
set -euo pipefail
cd "$(dirname "$0")/.."
scope=${PWD##*/}
[[ "$scope" =~ ^knowops-task08-[a-z0-9-]+$ ]] || { echo "Use a dedicated Task08 directory"; exit 2; }
local_dir="$PWD/.local/task08"
network="${scope}-net"
image=knowops-test:demo
marker="knowops.scope=$scope"

docker_vm() { sudo -n docker "$@"; }
app() {
    docker_vm run --pull never --user "$(id -u):$(id -g)" --network "$network" \
        --label "$marker" --env-file "$local_dir/app.env" \
        -v "$PWD:/src:ro" -v "$local_dir:/task08" -w /src "$@"
}
command_app() { app --rm "$image" "$@"; }
worker() {
    app -d --name "$scope-$1" -e "AGENT_CHECKPOINT_SCHEMA=$2" "$image" \
        celery -A app.tasks.celery_app:celery_app worker --pool=solo --concurrency=1 \
        --loglevel=INFO -Q task08_diagnostics,knowledge -n "$1@%h" --without-gossip --without-mingle
}
owned() {
    [[ $(docker_vm inspect --format '{{index .Config.Labels "knowops.scope"}}' "$scope-$1") == "$scope" ]]
}
stop_worker() { owned "$1" && docker_vm stop -t 15 "$scope-$1"; }

case "${1:-}" in
    start|start-test|start-scenarios)
        umask 077
        mkdir -p "$PWD/.local"
        mkdir "$local_dir"
        db_password=$(openssl rand -hex 32)
        jwt=$(openssl rand -hex 48)
        cat >"$local_dir/postgres.env" <<EOF
POSTGRES_USER=knowops
POSTGRES_DB=knowops_test
POSTGRES_PASSWORD=$db_password
EOF
        cat >"$local_dir/app.env" <<EOF
DATABASE_URL=postgresql+psycopg://knowops:$db_password@postgres:5432/knowops_test
JWT_SECRET_KEY=$jwt
CELERY_BROKER_URL=redis://redis:6379/0
TEST_BROKER_URL=redis://redis:6379/1
PYTHONPATH=/src/backend
DIAGNOSTIC_LLM_BACKEND=mock
DIAGNOSTIC_DISPATCH_ENABLED=true
DIAGNOSTIC_QUEUE=task08_diagnostics
DIAGNOSTIC_MAX_ATTEMPTS=1
AGENT_CHECKPOINT_SCHEMA=task08_checkpoint
KNOWLEDGE_STORAGE_PATH=/task08/knowledge
EOF
        openssl rand -hex 24 >"$local_dir/operator-password"
        docker_vm network create --internal --label "$marker" "$network"
        docker_vm run --pull never -d --name "$scope-postgres" --network "$network" \
            --network-alias postgres --label "$marker" --env-file "$local_dir/postgres.env" pgvector/pgvector:pg16
        docker_vm run --pull never -d --name "$scope-redis" --network "$network" \
            --network-alias redis --label "$marker" redis:7.4-alpine
        for attempt in {1..30}; do
            if docker_vm exec "$scope-postgres" pg_isready -h 127.0.0.1 -U knowops -d knowops_test >/dev/null; then break; fi
            sleep 1
        done
        docker_vm exec "$scope-postgres" psql -X -At -U knowops -d knowops_test -c \
            "SELECT current_database(), to_regclass('public.alembic_version') IS NULL" | grep -Fx 'knowops_test|t'
        command_app alembic -c backend/alembic.ini upgrade head
        command_app alembic -c backend/alembic.ini check
        if [[ "$1" == start-test ]]; then exit 0; fi
        command_app python scripts/init_agent_checkpoint.py --database knowops_test --schema task08_checkpoint
        seed_args=()
        if [[ "$1" == start-scenarios ]]; then
            openssl rand -hex 24 >"$local_dir/reviewer-password"
            seed_args=(--reviewer-file /task08/reviewer-password)
        fi
        command_app python scripts/task08_demo_fixture.py --password-file /task08/operator-password "${seed_args[@]}"
        app -d --name "$scope-api" "$image" \
            uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
        worker worker task08_checkpoint
        app -d --name "$scope-beat" "$image" celery -A app.tasks.celery_app:celery_app beat \
            --loglevel=WARNING --schedule=/task08/beat-schedule --pidfile=/task08/beat.pid
        ;;
    scenarios)
        owned api
        docker_vm exec "$scope-api" python scripts/demo_scenarios.py
        ;;
    fault)
        stop_worker worker
        if owned fault-worker 2>/dev/null; then docker_vm start "$scope-fault-worker"
        else worker fault-worker task08_missing_checkpoint; fi
        ;;
    recover) stop_worker fault-worker; owned worker && docker_vm start "$scope-worker" ;;
    address)
        owned api
        docker_vm inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$scope-api"
        ;;
    test)
        # Browser-only fault settings must not override pytest's normal defaults.
        command_app env -u DIAGNOSTIC_LLM_BACKEND -u DIAGNOSTIC_DISPATCH_ENABLED \
            -u DIAGNOSTIC_QUEUE -u DIAGNOSTIC_MAX_ATTEMPTS -u AGENT_CHECKPOINT_SCHEMA \
            -u KNOWLEDGE_STORAGE_PATH -u CELERY_BROKER_URL python scripts/test_postgres.py --from-environment
        ;;
    audit)
        command_app python scripts/task08_demo_fixture.py --audit
        docker_vm exec "$scope-postgres" psql -X -At -U knowops -d knowops_test -c \
            'SELECT count(DISTINCT thread_id) AS checkpoint_threads FROM task08_checkpoint.checkpoints' | grep -Fx 2
        ;;
    stop)
        for service in beat fault-worker worker api redis postgres; do
            if owned "$service" 2>/dev/null; then docker_vm stop -t 15 "$scope-$service"; fi
        done
        ;;
    *) echo 'Usage: validate_task08_vm.sh start|start-test|start-scenarios|scenarios|address|fault|recover|test|audit|stop'; exit 2 ;;
esac
