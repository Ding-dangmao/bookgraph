#!/usr/bin/env bash
# 1Panel postgres:18 官方二进制在 /usr/local，Alpine pgvector 装在 /usr/lib/postgresql18。
# 缺 symlink 时会出现：could not access file "vector"
set -euo pipefail
CTR="${1:-1Panel-postgresql-sDVc}"
docker exec -u root "$CTR" bash -lc '
set -e
apk add --no-cache postgresql-pgvector >/dev/null
mkdir -p /usr/local/lib/postgresql /usr/local/share/postgresql/extension
ln -sfn /usr/lib/postgresql18/vector.so /usr/local/lib/postgresql/vector.so
for f in /usr/share/postgresql18/extension/vector*; do
  ln -sfn "$f" "/usr/local/share/postgresql/extension/$(basename "$f")"
done
psql -U book -d book -c "SELECT '\''[1,2,3]'\''::vector" >/dev/null
echo "pgvector ok"
'
