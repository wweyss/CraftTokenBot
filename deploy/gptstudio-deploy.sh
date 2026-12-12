#!/usr/bin/env bash
set -Eeuo pipefail

# Install root-owned at /usr/local/sbin/gptstudio-deploy.
# Invoke only through a forced SSH command and a narrow sudoers rule.

if [[ "$#" -ne 0 ]]; then
    echo "Arguments are not accepted."
    exit 64
fi

APP_DIR="/opt/gptstudio/app"
COMPOSE_FILE="/opt/gptstudio/docker-compose.yml"
ENV_FILE="$APP_DIR/.env"
SERVICE="bot"
CONTAINER="gptstudio_bot"
BRANCH="main"
MIGRATOR_ENV="/etc/gptstudio/migrator.env"
BACKUP_DIR="/root/gptstudio-backups"
DB_NETWORK="gptstudio_app_net"

exec 9>/run/lock/gptstudio-deploy.lock
if ! flock -n 9; then
    echo "Another GPT Studio deployment is already running."
    exit 75
fi

if [[ ! -d "$APP_DIR/.git" || ! -f "$COMPOSE_FILE" || ! -f "$ENV_FILE" ]]; then
    echo "Expected application repository, Compose file, or app .env file was not found."
    exit 1
fi

# Compose interpolation must use the exact environment file that supplies
# the currently running container's settings. Do not print its contents.
COMPOSE=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")

cd "$APP_DIR"

REMOTE_URL="$(git remote get-url origin)"
case "$REMOTE_URL" in
    "https://github.com/wweyss/CraftTokenBot.git"|"https://github.com/wweyss/CraftTokenBot"|"git@github.com:wweyss/CraftTokenBot.git")
        ;;
    *)
        echo "Unexpected Git origin; refusing to deploy."
        exit 1
        ;;
esac

git fetch --prune origin "$BRANCH"

if [[ "$(git branch --show-current)" != "$BRANCH" ]]; then
    echo "The server checkout is not on the main branch; refusing to deploy."
    exit 1
fi

if ! git merge-base --is-ancestor HEAD "origin/$BRANCH"; then
    echo "The server checkout has diverged from origin/main; refusing to reset it."
    exit 1
fi

STATUS="$(git status --porcelain=v1 --untracked-files=all)"
if [[ "$STATUS" == "?? Dockerfile" ]]; then
    EXPECTED_DOCKERFILE="$(mktemp)"
    trap 'rm -f "$EXPECTED_DOCKERFILE"' EXIT
    git show "origin/$BRANCH:Dockerfile" > "$EXPECTED_DOCKERFILE"
    if cmp -s Dockerfile "$EXPECTED_DOCKERFILE"; then
        rm -f Dockerfile
    else
        echo "The existing untracked Dockerfile differs from the repository version."
        echo "Preserving it and aborting deployment for manual review."
        exit 1
    fi
    rm -f "$EXPECTED_DOCKERFILE"
    trap - EXIT
elif [[ -n "$STATUS" ]]; then
    echo "The server repository has local changes; refusing to overwrite them."
    printf '%s\n' "$STATUS"
    exit 1
fi

git reset --hard "origin/$BRANCH"

if ! "${COMPOSE[@]}" config --services | grep -Fxq "$SERVICE"; then
    echo "The expected Compose service '$SERVICE' was not found."
    exit 1
fi

if ! docker inspect "$CONTAINER" >/dev/null 2>&1; then
    echo "The existing bot container was not found; refusing first-time deployment."
    exit 1
fi

OLD_IMAGE_ID="$(docker inspect --format '{{.Image}}' "$CONTAINER")"
IMAGE_REF="$(docker inspect --format '{{.Config.Image}}' "$CONTAINER")"

# Pin the running image before Compose build can replace its last tag.
# Fail before migrations if a rollback image cannot be preserved.
if ! docker tag "$OLD_IMAGE_ID" gptstudio-bot:rollback; then
    echo "Cannot preserve the running image; refusing to build or migrate."
    exit 1
fi

echo "Building only the '$SERVICE' service..."
"${COMPOSE[@]}" build "$SERVICE"

echo "Checking that the new image does not contain /app/.env..."
if ! docker run --rm --network none --entrypoint /bin/sh "$IMAGE_REF" -c 'test ! -e /app/.env'; then
    echo "The image contains an environment file; refusing to replace the running bot."
    exit 1
fi

# The installed script is root-owned. Keep migration credentials out of the
# bot service and GitHub, and check the actual Compose application environment.
if [[ ! -f "$MIGRATOR_ENV" || -L "$MIGRATOR_ENV" || "$(stat -c '%u:%a' "$MIGRATOR_ENV")" != "0:600" ]]; then
    echo "Missing or insecure migration credentials; aborting before replacement."
    exit 1
fi

run_migrator() {
    docker run --rm --network "$DB_NETWORK" --env-file "$MIGRATOR_ENV" \
        --entrypoint python "$IMAGE_REF" -m deploy_db "$1"
}

run_app_check() {
    # Older Compose versions lack "run --no-build". Use the image we just
    # built and only the resolved DATABASE_URL, not the bot's other secrets.
    "${COMPOSE[@]}" config --format json |
        python3 -c 'import json, sys; u = json.load(sys.stdin)["services"]["bot"]["environment"]["DATABASE_URL"]; assert isinstance(u, str) and u and "\n" not in u and "\r" not in u; print("DATABASE_URL=" + u)' |
        docker run --rm --network "$DB_NETWORK" --env-file /dev/stdin \
            --entrypoint python "$IMAGE_REF" -m deploy_db "$1"
}

echo "Checking production database targets..."
run_app_check app-target
BEFORE_REVISION="$(run_migrator revision)"

umask 077
install -d -m 0700 "$BACKUP_DIR"
BACKUP_TMP="$(mktemp "$BACKUP_DIR/.postgres-deploy-XXXXXX")"
if ! docker exec gptstudio_db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" -d gptstudio' > "$BACKUP_TMP" ||
   ! test -s "$BACKUP_TMP" ||
   ! docker exec -i gptstudio_db pg_restore -l < "$BACKUP_TMP" >/dev/null; then
    rm -f "$BACKUP_TMP"
    echo "PostgreSQL backup failed; aborting before migration."
    exit 1
fi
BACKUP_FILE="$BACKUP_DIR/postgres-deploy-$(date +%F-%H%M%S)-${BACKUP_TMP##*-}.dump"
mv "$BACKUP_TMP" "$BACKUP_FILE"
echo "PostgreSQL backup archive created."

# Migrations merged into main must be reviewed, staged, and compatible with the
# running application. Destructive changes require a separate maintenance plan.
run_migrator migrate
AFTER_REVISION="$(run_migrator revision)"
run_app_check app-check

rollback() {
    if [[ "$BEFORE_REVISION" != "$AFTER_REVISION" ]]; then
        echo "Schema changed. Automatic image rollback is unsafe; stopping bot for manual recovery."
        "${COMPOSE[@]}" stop "$SERVICE" || true
        return 1
    fi
    echo "Deployment health check failed; restoring the previous bot image."
    docker tag gptstudio-bot:rollback "$IMAGE_REF"
    "${COMPOSE[@]}" up -d --no-deps --no-build --force-recreate "$SERVICE"
    sleep 5
    docker inspect --format 'Rollback container state: {{.State.Status}}' "$CONTAINER" || true
}

echo "Replacing only the '$SERVICE' container..."
if ! "${COMPOSE[@]}" up -d --no-deps --no-build --force-recreate "$SERVICE"; then
    rollback
    exit 1
fi

sleep 10

if ! docker inspect "$CONTAINER" >/dev/null 2>&1; then
    rollback
    exit 1
fi

STATE="$(docker inspect --format '{{.State.Status}}' "$CONTAINER")"
RESTARTS="$(docker inspect --format '{{.RestartCount}}' "$CONTAINER")"

if [[ "$STATE" != "running" || "$RESTARTS" != "0" ]]; then
    echo "New bot did not remain healthy (state=$STATE, restarts=$RESTARTS)."
    rollback
    exit 1
fi

echo "GPT Studio bot deployment completed successfully."
echo "Deployed commit: $(git rev-parse --short HEAD)"
echo "PostgreSQL, Redis and Xray services were not recreated."
