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
run "$image" init /data/registry --reviewer fixture-reviewer
run "$image" verify | python3 -c 'import json, sys; assert json.load(sys.stdin)["ok"]'

# Use one private volume across API-only and default UI starts; publish only a
# loopback port chosen by the engine and never print the temporary credential.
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
def request(path, token=None, data=None):
    headers = {'Authorization': 'Bearer ' + token} if token else {}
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
assert request('/v1/rpc', token=os.environ['SMOKE_SKILLSTORE_TOKEN'], data=rpc)[0] == 200
PY
}
start_registry -e SOULSTEADS_WEB_UI=false
check_registry false
"$engine" stop -t 30 "$container" >/dev/null
"$engine" rm "$container" >/dev/null
start_registry
check_registry true

# A direct native-Linux loopback listener also supports the scoped WebKitGTK
# cookie envelope. A bridge-published connection is not a direct listener.
"$engine" stop -t 30 "$container" >/dev/null
"$engine" rm "$container" >/dev/null
SMOKE_DIRECT_PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
export SMOKE_DIRECT_PORT
"$engine" run -d --name "$container" --network host \
  --mount "type=volume,source=$volume,target=/data" "$image" \
  serve --host 127.0.0.1 --port "$SMOKE_DIRECT_PORT" --private-read >/dev/null
python3 - <<'PY'
import http.client, json, os, time
port = int(os.environ['SMOKE_DIRECT_PORT'])
origin = f'http://127.0.0.1:{port}'
headers = {
    'Host': f'127.0.0.1:{port}', 'Origin': origin,
    'User-Agent': 'Mozilla/5.0 (X11; Ubuntu; Linux x86_64) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/60.5 Safari/605.1.15',
    'X-Skillstore-Session': 'connect',
    'Authorization': 'Bearer ' + os.environ['SMOKE_SKILLSTORE_TOKEN'],
}
for attempt in range(60):
    try:
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
        conn.request('POST', '/v1/browser/session', headers=headers)
        response = conn.getresponse()
        body = json.loads(response.read())
        break
    except OSError:
        time.sleep(.5)
else:
    raise SystemExit('Skillstore direct listener did not become ready')
assert response.status == 200
cookie = response.getheader('Set-Cookie')
assert cookie.startswith(f'soulsteads-skillstore-local-{port}_')
assert 'Secure;' not in cookie and 'HttpOnly' in cookie and 'SameSite=Strict' in cookie
headers.pop('Authorization')
headers.update({'X-Skillstore-Session': body['selector'], 'Cookie': cookie.split(';', 1)[0], 'Content-Type': 'application/json'})
conn.request('POST', '/v1/browser/rpc', body=json.dumps({'method': 'tracked_access'}), headers=headers)
response = conn.getresponse()
assert response.status == 200 and json.loads(response.read())['ok']
conn.close()
PY
