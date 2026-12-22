#!/usr/bin/env bash
# Smoke test for a deployed CareerConnect. Read-only except for one login/logout.
#
#   DOMAIN=example.com ./deploy/smoke_test.sh
#   DOMAIN=example.com SMOKE_USER=someone SMOKE_PASSWORD='...' ./deploy/smoke_test.sh
#
# SMOKE_USER should be an existing candidate account with a resume; without it the
# authenticated recommendations check is skipped.
# BASE_URL overrides https://$DOMAIN (set SKIP_TLS=1 for a plain-HTTP local stack).
# Exit code 0 = all checks passed.
set -uo pipefail

BASE_URL="${BASE_URL:-https://${DOMAIN:?set DOMAIN or BASE_URL}}"
READY_WAIT_SECONDS="${READY_WAIT_SECONDS:-300}"
fails=0
jar="$(mktemp)"
trap 'rm -f "$jar"' EXIT

pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; fails=$((fails + 1)); }
code() { curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$@"; }

expect() {  # expect <name> <wanted-code-regex> <curl args...>
  local name="$1" want="$2"; shift 2
  local got; got="$(code "$@")"
  if [[ "$got" =~ ^($want)$ ]]; then pass "$name ($got)"; else fail "$name: got $got, wanted $want"; fi
}

# 1. Liveness, then wait for readiness (models load and the job catalog warms at start).
expect "healthz" "200" "$BASE_URL/healthz"
deadline=$((SECONDS + READY_WAIT_SECONDS))
until [ "$(code "$BASE_URL/readyz")" = "200" ]; do
  if [ $SECONDS -ge $deadline ]; then break; fi
  sleep 5
done
expect "readyz (models loaded)" "200" "$BASE_URL/readyz"

# 2. Frontend, security headers, HTTPS.
expect "frontend index" "200" "$BASE_URL/"
expect "SPA route /login" "200" "$BASE_URL/login"
if curl -sI --max-time 20 "$BASE_URL/" | grep -qi '^content-security-policy:'; then pass "CSP header"; else fail "CSP header missing"; fi
if [ -z "${SKIP_TLS:-}" ]; then
  expect "http redirects to https" "301|302|307|308" "http://${BASE_URL#https://}/"
fi

# 3. Nothing private is exposed.
expect "dotfiles blocked" "403|404" "$BASE_URL/.env"
expect "/metrics needs a token" "401|403|404" "$BASE_URL/metrics"
expect "profile needs login" "401|403" "$BASE_URL/api/profile/"
expect "recommendations need login" "401|403" "$BASE_URL/api/ai/recommendations/"
expect "jobs API" "200" "$BASE_URL/api/jobs/"

# 4. Optional: log in as a candidate and fetch recommendations.
if [ -n "${SMOKE_USER:-}" ] && [ -n "${SMOKE_PASSWORD:-}" ]; then
  curl -s -c "$jar" -b "$jar" --max-time 20 "$BASE_URL/api/csrf/" -o /dev/null
  csrf="$(awk '$6=="csrftoken"{print $7}' "$jar" | tail -1)"
  login_code="$(curl -s -o /dev/null -w '%{http_code}' -c "$jar" -b "$jar" --max-time 20 \
    -H "X-CSRFToken: $csrf" -H "Referer: $BASE_URL/login" -H 'Content-Type: application/json' \
    --data "$(printf '{"username":"%s","password":"%s"}' "$SMOKE_USER" "$SMOKE_PASSWORD")" \
    "$BASE_URL/api/login/")"
  if [ "$login_code" = "200" ]; then pass "login"; else fail "login: got $login_code"; fi
  start=$SECONDS
  body="$(curl -s -b "$jar" --max-time 60 -w '\n%{http_code}' "$BASE_URL/api/ai/recommendations/?refresh=true")"
  rc="${body##*$'\n'}"; took=$((SECONDS - start))
  if [ "$rc" = "200" ]; then
    count="$(printf '%s' "${body%$'\n'*}" | grep -o '"job_id"' | wc -l | tr -d ' ')"
    pass "recommendations ($rc, ${took}s, ${count} jobs)"
    [ "$took" -le 10 ] || fail "recommendations took ${took}s (expected <= 10s once warm)"
  else
    fail "recommendations: got $rc"
  fi
  csrf="$(awk '$6=="csrftoken"{print $7}' "$jar" | tail -1)"
  curl -s -o /dev/null -b "$jar" -c "$jar" --max-time 20 -X POST \
    -H "X-CSRFToken: $csrf" -H "Referer: $BASE_URL/" "$BASE_URL/api/logout/"
else
  echo "SKIP  login + recommendations (set SMOKE_USER and SMOKE_PASSWORD)"
fi

echo
if [ "$fails" -eq 0 ]; then echo "SMOKE TEST PASSED"; else echo "SMOKE TEST FAILED ($fails check(s))"; fi
exit $(( fails > 0 ))
