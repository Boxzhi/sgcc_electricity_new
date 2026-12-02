#!/usr/bin/env bash
set -euo pipefail
img="$1"
tmp=$(mktemp -d)
fake="luxe-test-ha-$$"
app="luxe-test-app-$$"
cleanup() {
  docker logs "$app" 2>&1 | tail -n 50 || true
  docker rm -f "$app" "$fake" >/dev/null 2>&1 || true
  sudo rm -rf "$tmp"
}
trap cleanup EXIT
docker run --rm --network none --entrypoint python \
  -v "$tmp:/fixture" -v "$PWD/tests:/tests:ro" \
  "$img" /tests/docker_lifecycle_fixture.py
sudo sha256sum "$tmp/data/options.json" "$tmp/data/sgcc_cache.json" \
  "$tmp/data/luxe_migration_verified.json" "$tmp/config/sgcc/sgcc_usage.db" > "$tmp/before.sha"
docker run -d --name "$fake" --network none --entrypoint python \
  -v "$PWD/tests:/tests:ro" "$img" -u /tests/docker_lifecycle_fake_ha.py
docker run -d --init --stop-timeout 60 --name "$app" \
  --network "container:$fake" \
  -v "$tmp/data:/data" -v "$tmp/config:/config" "$img"
docker exec "$fake" python /tests/docker_lifecycle_probe.py online
docker stop -t 60 "$app"
test "$(docker inspect -f '{{.State.ExitCode}}' "$app")" = 0
docker exec "$fake" python /tests/docker_lifecycle_probe.py offline
sudo sha256sum -c "$tmp/before.sha"
docker start "$app"
docker exec "$fake" python /tests/docker_lifecycle_probe.py online
docker stop -t 60 "$app"
test "$(docker inspect -f '{{.State.ExitCode}}' "$app")" = 0
docker exec "$fake" python /tests/docker_lifecycle_probe.py offline
sudo sha256sum -c "$tmp/before.sha"
echo "Native Docker stop/start, all 12 states and data preservation: PASS"
