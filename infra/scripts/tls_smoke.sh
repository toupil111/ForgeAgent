#!/bin/sh
# 使用一次性自签证书验证 Nginx TLS 模板；只证明配置可运行，不代表生产证书有效。
set -eu

repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
work_dir=$(mktemp -d "${TMPDIR:-/tmp}/forgeagent-tls.XXXXXX")
container_name="forgeagent-tls-smoke-$$"
cleanup() {
  docker rm -f "$container_name" >/dev/null 2>&1 || true
  rm -rf "$work_dir"
}
trap cleanup EXIT INT TERM

openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=localhost' \
  -keyout "$work_dir/tls.key" -out "$work_dir/tls.crt" >/dev/null 2>&1
docker run --detach --rm --name "$container_name" --network forgeagent_default \
  -e PUBLIC_HOST=localhost \
  -p 127.0.0.1:18081:80 -p 127.0.0.1:18443:443 \
  -v "$repo_root/infra/deploy/nginx-tls.conf.template:/etc/nginx/templates/default.conf.template:ro" \
  -v "$work_dir/tls.crt:/run/secrets/tls_certificate:ro" \
  -v "$work_dir/tls.key:/run/secrets/tls_private_key:ro" \
  nginx:alpine >/dev/null

attempt=0
while [ "$attempt" -lt 20 ]; do
  if curl --insecure --fail --silent --show-error \
    --resolve localhost:18443:127.0.0.1 https://localhost:18443/api/health \
    > "$work_dir/health.json" 2>/dev/null; then
    break
  fi
  attempt=$((attempt + 1))
  sleep 1
done
grep -q '"status":"ok"' "$work_dir/health.json"
headers=$(curl --insecure --silent --show-error --dump-header - --output /dev/null \
  --resolve localhost:18443:127.0.0.1 https://localhost:18443/api/health | tr -d '\r')
printf '%s\n' "$headers" | grep -qi '^strict-transport-security:'
redirect=$(curl --silent --show-error --dump-header - --output /dev/null \
  http://127.0.0.1:18081/health | tr -d '\r')
printf '%s\n' "$redirect" | grep -q '^HTTP/1.1 308'
printf '%s\n' "$redirect" | grep -qi '^Location: https://'
printf '%s\n' '{"status":"passed","scope":"ephemeral-self-signed-local-tls-smoke"}'
