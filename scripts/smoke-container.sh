#!/bin/sh
# Exercise the installed CLI and its state in disposable, network-disabled containers.
set -eu
engine=${1:-docker}
image=${2:-localhost/soulsteads-agent-skillstore:smoke}
# Use an explicit name: Podman removes anonymous volumes with --rm.
suffix=$(od -An -N 8 -tx1 /dev/urandom | tr -d " \n")
volume=$("$engine" volume create "soulsteads-smoke-$suffix")
trap '"$engine" volume rm "$volume" >/dev/null' EXIT
run() {
  "$engine" run --rm --network none --mount "type=volume,source=$volume,target=/data" "$@"
}
run --entrypoint sh "$image" -ec 'test "$(id -u)" -eq 10001 && test -w /data'
run "$image" sync-plugin hermes /data/hermes-plugin >/dev/null
run "$image" sync-plugin openclaw /data/openclaw-plugin >/dev/null
run --entrypoint sh "$image" -ec '
    test -s /data/hermes-plugin/sync.py && test -s /data/hermes-plugin/plugin.yaml &&
    test -s /data/openclaw-plugin/index.js && test -s /data/openclaw-plugin/openclaw.plugin.json'
run "$image" init /data/registry --reviewer fixture-reviewer
run "$image" verify | python3 -c 'import json, sys; assert json.load(sys.stdin)["ok"]'

# Qualify the actual non-root native image with private disposable registry
# state and engine-assigned loopback port. No host networking or external
# account is needed. Never print the fixture token.
container="soulsteads-smoke-$suffix"
cleanup() {
  "$engine" rm -f "$container" >/dev/null 2>&1 || :
  "$engine" volume rm "$volume" >/dev/null
}
trap cleanup EXIT
run "$image" --kind agent token smoke-client --token-file /data/smoke.token >/dev/null
SMOKE_SKILLSTORE_TOKEN=$(run --entrypoint cat "$image" /data/smoke.token)
export SMOKE_SKILLSTORE_TOKEN
start_registry() {
  "$engine" run -d --name "$container" --mount "type=volume,source=$volume,target=/data" \
    -p 127.0.0.1::8765 "$@" "$image" serve --host 0.0.0.0 --port 8765 --private-read >/dev/null
  SMOKE_PORT=$("$engine" port "$container" 8765/tcp | head -n 1 | awk -F: '{print $NF}')
  export SMOKE_PORT
}
check_registry() {
  SMOKE_UI="$1" python3 - <<'PY'
import json, os, time, urllib.error, urllib.request
base = 'http://127.0.0.1:' + os.environ['SMOKE_PORT']
client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
token = os.environ['SMOKE_SKILLSTORE_TOKEN']
def request(path, bearer=None, data=None):
    headers = {'Authorization': 'Bearer ' + bearer} if bearer else {}
    if data is not None:
        headers['Content-Type'] = 'application/json'
    try:
        with client.open(urllib.request.Request(base + path, headers=headers, data=data), timeout=2) as response:
            return response.status, response.read(), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers
for attempt in range(60):
    try:
        status, _, headers = request('/')
        break
    except (OSError, urllib.error.URLError):
        time.sleep(.5)
else:
    raise SystemExit('Skillstore listener did not become ready')
ui = os.environ['SMOKE_UI'] == 'true'
assert status == (200 if ui else 404), ('index', status)
if ui:
    assert headers['Content-Type'] == 'text/html; charset=utf-8'
assert request('/ui/app.js')[0] == (200 if ui else 404)
assert request('/v1/health')[0] == 200
rpc = json.dumps({'method': 'tracked_access'}).encode()
assert request('/v1/rpc', data=rpc)[0] == 403
assert request('/v1/rpc', bearer='invalid-fixture-token', data=rpc)[0] == 403
assert request('/v1/rpc', bearer=token, data=rpc)[0] == 200
if not ui:
    for action in ('session', 'logout', 'rpc'):
        code, _, headers = request('/v1/browser/' + action, bearer=token, data=rpc)
        assert code == 404 and 'Set-Cookie' not in headers
PY
}
start_registry -e SOULSTEADS_WEB_UI=false
check_registry false
"$engine" stop -t 30 "$container" >/dev/null
"$engine" rm "$container" >/dev/null
start_registry
check_registry true
unset SMOKE_SKILLSTORE_TOKEN
