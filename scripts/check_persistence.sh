#!/usr/bin/env bash
# Proves that products survive a full stack restart (task point 5).
# Needs an admin account: docker compose exec api python -m app.create_admin <email>
set -euo pipefail

API="http://localhost:8080/api"
NAME="Persistence check $(date +%s)"
ADMIN_EMAIL="${ADMIN_EMAIL:-admin@example.com}"

read -rsp "Password for $ADMIN_EMAIL: " ADMIN_PASSWORD
echo

echo "1. Starting the stack..."
docker compose up -d --wait

echo "2. Logging in as $ADMIN_EMAIL..."
TOKEN=$(curl -sf -X POST "$API/auth/login" \
  --data-urlencode "username=$ADMIN_EMAIL" \
  --data-urlencode "password=$ADMIN_PASSWORD" \
  | grep -o '"access_token":"[^"]*"' | cut -d'"' -f4)
AUTH="Authorization: Bearer $TOKEN"

echo "3. Creating a product..."
response=$(curl -sf -X POST "$API/products" \
  -H "$AUTH" \
  -H "Content-Type: application/json" \
  -d "{\"name\": \"$NAME\", \"category_id\": 1, \"description\": \"Created by check_persistence.sh\", \"price_paise\": 100, \"stock\": 1, \"image_url\": \"/images/earbuds.webp\"}")
id=$(echo "$response" | grep -o '"id":[0-9]*' | head -n 1 | cut -d: -f2)
echo "   Created product $id: $NAME"

echo "4. Removing every container (the named volume is kept)..."
docker compose down

echo "5. Starting the stack again..."
docker compose up -d --wait

echo "6. Reading product $id back, with the same token..."
status=$(curl -s -o /tmp/persistence_check.json -w "%{http_code}" -H "$AUTH" "$API/products/$id")

if [ "$status" = "200" ] && grep -q "$NAME" /tmp/persistence_check.json; then
  echo "PASS: product $id survived the restart"
  curl -sf -X DELETE -H "$AUTH" "$API/products/$id" > /dev/null
  echo "   Cleaned up: soft-deleted product $id"
else
  echo "FAIL: expected HTTP 200 containing \"$NAME\", got HTTP $status"
  exit 1
fi