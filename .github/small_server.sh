#!/usr/bin/env bash
# Start the demo with as little processor and memory as a free server has, and use it once.
set -euo pipefail
source .env

docker build --tag hyperdesk-server backend
docker compose exec -T db createdb --username hyperdesk demo
docker run --detach --rm --name small-server --cpus 0.1 --memory 512m \
  --network hyperdesk_default --publish 9000:10000 \
  --env PORT=10000 --env DEMO=true --env LOG_JSON=true \
  --env "DATABASE_URL=postgresql://hyperdesk:$POSTGRES_PASSWORD@db:5432/demo" \
  --env "JWT_SECRET=$JWT_SECRET" --env "WEBHOOK_SECRET=$WEBHOOK_SECRET" \
  hyperdesk-server
trap 'docker logs --tail 30 small-server; docker stop small-server' EXIT

server=http://localhost:9000
echo "Wait until it answers"
time curl -fs --retry 150 --retry-delay 1 --retry-all-errors "$server/health"

token=$(curl -fsS -X POST "$server/demo" | jq -r .access_token)
visitor=(-H "Authorization: Bearer $token")
ticket=$(curl -fsS "$server/tickets" "${visitor[@]}" | jq -r '.[] | select(.subject == "Return?").id')
draft=$(curl -fsS "$server/tickets/$ticket" "${visitor[@]}" | jq '.runs[-1].draft')
curl -fsS "$server/drafts/$(jq -r .id <<<"$draft")/approve" "${visitor[@]}" \
  --json "$(jq '{body}' <<<"$draft")" | jq .status
echo "Wait until the reply looks sent"
for _ in {1..30}; do
  status=$(curl -fsS "$server/tickets/$ticket" "${visitor[@]}" | jq -r .status)
  [[ $status == sent ]] && break
  sleep 1
done
echo "$status"
docker stats --no-stream --format 'Memory: {{.MemUsage}}' small-server
[[ $status == sent ]]
