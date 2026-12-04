#!/bin/bash
# turn.sh PORT I TEXT -> "code seconds" for one chat turn on profile pI
k=$(printf 'key-profile-%03d-xyz' $2)
curl -s -m 300 localhost:$1/p/p$2/v1/chat/completions -H "Authorization: Bearer $k" -H "Content-Type: application/json" -H "X-Hermes-Session-Id: s$2" -d "{\"model\":\"hermes-agent\",\"messages\":[{\"role\":\"user\",\"content\":\"${3:-oi}\"}]}" -o /dev/null -w "%{http_code} %{time_total}\n"
