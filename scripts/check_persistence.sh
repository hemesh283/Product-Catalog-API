#!/usr/bin/env bash
# Proves that products survive a full stack restart (task point 5).
set -euo pipefail

API="http://localhost:8080/api"
NAME="Persistence check $(date +%s)"

echo "1. Starting the stack..."
docker compose up -d --wait

echo "2. Creating a product..."
response=$(curl -sf -X POST "$API/products" \
  -H "Content-Type: application/json" \
  -d "{\"name\": \"$NAME\", \"category_id\": 1, \"description\": \"Created by check_persistence.sh\", \"price_paise\": 100, \"stock\": 1, \"image_url\": \"/images/earbuds.webp\"}")
id=$(echo "$response" | grep -o '"id":[0-9]*' | head -n 1 | cut -d: -f2)
echo "   Created product $id: $NAME"

echo "3. Removing every container (the named volume is kept)..."
docker compose down

echo "4. Starting the stack again..."
docker compose up -d --wait

echo "5. Reading product $id back..."
status=$(curl -s -o /tmp/persistence_check.json -w "%{http_code}" "$API/products/$id")

if [ "$status" = "200" ] && grep -q "$NAME" /tmp/persistence_check.json; then
  echo "PASS: product $id survived the restart"
  curl -sf -X DELETE "$API/products/$id" > /dev/null
  echo "   Cleaned up: soft-deleted product $id"
else
  echo "FAIL: expected HTTP 200 containing \"$NAME\", got HTTP $status"
  exit 1
fi