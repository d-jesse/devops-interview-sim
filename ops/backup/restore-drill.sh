#!/usr/bin/env bash
# Restore drill: proves a backup can actually be restored, not just taken.
#
# Starts a throwaway S3-compatible store, replicates a database to it
# with the production Litestream config while the app's own code is
# writing to it, throws the database away, restores it from the bucket
# alone, and checks every row came back.
#
# Needs only Docker. Runs in CI on every push and by hand:
#   ops/backup/restore-drill.sh
set -euo pipefail

cd "$(dirname "$0")/../.."

LITESTREAM_IMAGE=litestream/litestream:0.5.19
S3_IMAGE=adobe/s3mock:4.7.0
ID="dis-drill-$$"
APP_IMAGE="$ID-app"

cleanup() {
  docker rm -f "$ID-s3" "$ID-litestream" >/dev/null 2>&1 || true
  docker volume rm "$ID" >/dev/null 2>&1 || true
  docker network rm "$ID" >/dev/null 2>&1 || true
  docker image rm "$APP_IMAGE" >/dev/null 2>&1 || true
}
trap cleanup EXIT

LITESTREAM_ENV=(
  -e LITESTREAM_BUCKET=dis-backup
  -e LITESTREAM_ENDPOINT="http://$ID-s3:9090"
  -e LITESTREAM_REGION=us-east-1
  -e LITESTREAM_ACCESS_KEY_ID=drill
  -e LITESTREAM_SECRET_ACCESS_KEY=drill-secret
)

# Runs the helper inside the app image, against the database at $1.
app() {
  local db_path=$1; shift
  docker run --rm --user 0 --network "$ID" -v "$ID:/work" \
    -v "$PWD/ops/backup/drill_data.py:/app/drill_data.py:ro" \
    -e DB_PATH="$db_path" -e OLLAMA_BASE_URL=http://unused \
    -e ADMIN_EMAIL=drill@drill.test -e ADMIN_PASSWORD=unused \
    "$APP_IMAGE" python drill_data.py "$@"
}

litestream() {
  docker run --rm --network "$ID" -v "$ID:/work" \
    -v "$PWD/ops/backup/litestream.yml:/etc/litestream.yml:ro" \
    -e LITESTREAM_DB_PATH=/work/app.db "${LITESTREAM_ENV[@]}" \
    "$LITESTREAM_IMAGE" "$@"
}

echo "==> Building the app image"
docker build -q -t "$APP_IMAGE" . >/dev/null

docker network create "$ID" >/dev/null
docker volume create "$ID" >/dev/null

echo "==> Starting a throwaway S3 store"
docker run -d --name "$ID-s3" --network "$ID" \
  -e COM_ADOBE_TESTING_S3MOCK_STORE_INITIAL_BUCKETS=dis-backup "$S3_IMAGE" >/dev/null
for _ in $(seq 1 30); do
  if docker run --rm --network "$ID" curlimages/curl:8.11.1 -sf "http://$ID-s3:9090/dis-backup" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

echo "==> Seeding the database through the app's own code"
app /work/app.db seed

echo "==> Starting replication"
docker run -d --name "$ID-litestream" --network "$ID" -v "$ID:/work" \
  -v "$PWD/ops/backup/litestream.yml:/etc/litestream.yml:ro" \
  -e LITESTREAM_DB_PATH=/work/app.db "${LITESTREAM_ENV[@]}" \
  "$LITESTREAM_IMAGE" replicate >/dev/null
sleep 5

echo "==> Writing more rows while replication is live"
app /work/app.db more
sleep 5

# A graceful stop makes Litestream ship whatever it has not sent yet,
# the same thing systemd does to it on a server shutdown.
docker stop "$ID-litestream" >/dev/null
docker logs "$ID-litestream" 2>&1 | tail -5

expected=$(app /work/app.db fingerprint)
echo "==> Original:  $expected"

echo "==> Destroying the original database and Litestream's local state"
docker run --rm --user 0 -v "$ID:/work" --entrypoint sh "$LITESTREAM_IMAGE" -c \
  'rm -rf /work/app.db /work/app.db-wal /work/app.db-shm /work/.app.db-litestream && ls -A /work | wc -l | grep -qx 0'

echo "==> Restoring from the bucket alone, to a new path"
litestream restore -o /work/restored.db /work/app.db

restored=$(app /work/restored.db fingerprint)
echo "==> Restored:  $restored"

if [ "$expected" != "$restored" ]; then
  echo "FAIL: the restored database does not match the original" >&2
  exit 1
fi
case "$restored" in
  *'"users": 40'*) ;;
  *) echo "FAIL: expected 40 users in the restored database" >&2; exit 1 ;;
esac
echo "PASS: restored database matches the original row for row"
