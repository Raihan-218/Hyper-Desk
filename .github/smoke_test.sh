#!/usr/bin/env bash
# Use the running containers once, from an upload to a ticket.
#
# GitHub has no Ollama, so no draft can be written here. The last step checks that the ticket
# reached the worker through Redis, and that a person sees what is wrong.
set -euo pipefail
source .env

api=http://localhost:8000
password="only for this check"

printf '%s\n%s\n' "$password" "$password" | docker compose exec -T api python -m app.create_user \
  --workspace Acme --email admin@example.com --role admin --support-email help@acme.example.com

login=$(jq -n --arg password "$password" '{email: "admin@example.com", $password}')
token=$(curl -fsS "$api/auth/login" --json "$login" | jq -r .access_token)
signed_in=(-H "Authorization: Bearer $token")

echo "Upload a help doc and find a passage in it"
curl -fsS "$api/documents" "${signed_in[@]}" -F file=@backend/evals/docs/returns.md | jq -c .
curl -fsS -G "$api/search" "${signed_in[@]}" --data-urlencode "q=How long can I send it back?" |
  jq -e '.[0].heading == "Returns > Time limit"'

echo "Send an email and wait for the worker"
email='{
  "message_id": "smoke-test",
  "from": "priya@example.com",
  "to": "help@acme.example.com",
  "subject": "Return",
  "text": "How long can I send it back?"
}'
ticket=$(curl -fsS "$api/webhooks/email" -H "X-Webhook-Secret: $WEBHOOK_SECRET" --json "$email" |
  jq -r .ticket_id)
for _ in {1..30}; do
  error=$(curl -fsS "$api/tickets/$ticket" "${signed_in[@]}" | jq -r '.runs[-1].error // ""')
  [[ $error ]] && break
  sleep 2
done
grep Ollama <<<"$error"

echo "Open the review screen, and the API through it"
curl -fs --retry 60 --retry-delay 1 --retry-all-errors http://localhost:5173/ | grep "<title>"
curl -fsS http://localhost:5173/api/health
