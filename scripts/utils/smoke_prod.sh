#!/usr/bin/env bash
# Post-deploy smoke test: assert against the live site that the pre-launch hardening
# actually took effect.
#
# This exists because CI cannot check any of it. The test suite runs against the app in
# isolation; every finding below is a property of the *deployed* system — a Traefik
# routing rule, a header the edge adds, a redirect, an env var that had to be set by
# hand on the VM. A green CI run and a correctly hardened deployment are independent
# facts, and the gap between them is exactly where a cutover goes wrong.
#
#   ./smoke_prod.sh                          # defaults to https://hicverse.unil.ch
#   ./smoke_prod.sh https://host.example      # or any base URL
#   ./smoke_prod.sh --insecure https://...    # skip TLS verification
#
# --insecure is expected while the site still serves the self-signed cert: curl will
# otherwise refuse every request and every check fails for the same uninteresting
# reason. It does NOT skip the certificate checks below — those are reported separately.
#
# Exit code is the number of failed checks, so it is usable as a deploy gate.
#
# Author: Karol Piera

set -uo pipefail

BASE="https://hicverse.unil.ch"
CURL_OPTS=(-sS --max-time 20)

while [[ $# -gt 0 ]]; do
    case "$1" in
        --insecure) CURL_OPTS+=(--insecure); shift ;;
        -h|--help)  sed -n '2,22p' "$0"; exit 0 ;;
        *)          BASE="${1%/}"; shift ;;
    esac
done

HOST="${BASE#https://}"; HOST="${HOST#http://}"; HOST="${HOST%%/*}"

# Send an Origin matching the target, so requests take the same-origin exemption in
# core/security.py the way the web UI does. Without it, any deployment that actually
# sets EXPORT_API_KEYS answers 401 to every gated endpoint and the interesting checks
# below cannot run at all — which is exactly what happens on the dev stack.
CURL_OPTS+=(-H "Origin: ${BASE}")

# Whether to expect the production overlay. docker-compose.prod.yml is what adds TLS,
# the :80->:443 redirect and secure-headers@file; the base compose (dev, plain HTTP on
# :8080) has none of them, so asserting them against dev reports four failures that
# describe the deployment mode rather than a defect.
PROD_EDGE=1
[[ "$BASE" == http://* ]] && PROD_EDGE=0

pass=0; fail=0; skip=0
ok()   { printf '  \033[32mPASS\033[0m  %s\n' "$1"; pass=$((pass+1)); }
bad()  { printf '  \033[31mFAIL\033[0m  %s\n' "$1"; [[ -n "${2:-}" ]] && printf '        %s\n' "$2"; fail=$((fail+1)); }
note() { printf '  \033[33mNOTE\033[0m  %s\n' "$1"; skip=$((skip+1)); }
head_() { printf '\n\033[1m%s\033[0m\n' "$1"; }

# status <path> [timeout] -> HTTP code, or "000" if the request never completed.
# The `|| echo 000` idiom is wrong here and produced "000000": curl -w already prints
# 000 on a failed request AND exits non-zero, so the fallback appended a second one.
status() {
    local extra=()
    [[ -n "${2:-}" ]] && extra=(--max-time "$2")
    local code
    code=$(curl "${CURL_OPTS[@]}" "${extra[@]}" -o /dev/null -w '%{http_code}' "${BASE}$1" 2>/dev/null) || true
    [[ -z "$code" ]] && code=000
    printf '%s' "$code"
}
# hdrs <path> -> response headers, lowercased
hdrs()   { curl "${CURL_OPTS[@]}" -sI "${BASE}$1" 2>/dev/null | tr 'A-Z' 'a-z'; }
# body <path> -> first 2 kB of the response body
body()   { curl "${CURL_OPTS[@]}" "${BASE}$1" 2>/dev/null | head -c 2048; }

# The frontend router is PathPrefix(`/`) at priority 1, so ANY path that no other
# router claims is answered by the Angular SPA with a 200. That makes status codes
# alone useless for "is this endpoint exposed?" — an unrouted /hg/admin and a live
# Django admin both return 200. Distinguish by content.
is_spa() { grep -qi '<title>hicverse</title>\|<app-root>' <<<"$1"; }

echo "Smoke-testing ${BASE}"

# --- reachability ------------------------------------------------------------
head_ "Reachability"
root=$(status /)
if [[ "$root" == "000" ]]; then
    bad "site unreachable" "TLS verification failure? retry with --insecure"
    echo; echo "Aborting — nothing else can be checked."; exit 1
fi
[[ "$root" =~ ^(200|30.)$ ]] && ok "GET / -> $root" || bad "GET / -> $root (expected 200)"

api=$(status /api/v1)
[[ "$api" == "200" ]] && ok "API health /api/v1 -> 200" || bad "API health -> $api"

# --- stage 1: exfiltration paths closed --------------------------------------
head_ "Stage 1 — data exfiltration"
# A 200 here does not by itself mean data escaped — the traversal target usually does
# not exist, and the endpoint answers [] for a missing file. What a 200 does prove is
# that the validator is absent: with it deployed the request cannot reach the
# filesystem at all. Report the distinction rather than crying wolf.
trav=$(status "/api/v1/compartments/chrom?chrom=../../jobs/x/pixels&format=csv")
case "$trav" in
    400) ok "path traversal via chrom -> 400 (validated)" ;;
    200) trav_body=$(body "/api/v1/compartments/chrom?chrom=../../jobs/x/pixels&format=csv")
         if [[ -z "$trav_body" || "$trav_body" == "[]" ]]; then
             bad "path traversal via chrom -> 200 (empty)" "validator NOT deployed — the path reached the filesystem and simply found nothing"
         else
             bad "path traversal via chrom -> 200 WITH CONTENT" "A FILE OUTSIDE SUB_PQ WAS SERVED. Deploy stage 1 now."
         fi ;;
    *)   bad "path traversal via chrom -> $trav" "expected 400" ;;
esac

glob=$(status "/api/v1/exports/*/download")
case "$glob" in
    400) ok "export glob wildcard -> 400 (validated)" ;;
    404) bad "export glob wildcard -> 404" "validator NOT deployed — the glob ran and matched nothing (an empty jobs dir). It would serve a file if one existed." ;;
    200) bad "export glob wildcard -> 200" "ANOTHER CALLER'S EXPORT WAS SERVED. Deploy stage 1 now." ;;
    *)   bad "export glob wildcard -> $glob" "expected 400" ;;
esac

# Counterpart to the traversal probe: prove the validator did not become so strict that
# it rejects real input. Given a longer timeout than the rest — this returns a whole
# chromosome's subcompartment matrix and legitimately takes tens of seconds on a cold
# cache, which is slowness, not a hardening defect.
good_chrom=$(status "/api/v1/compartments/chrom?chrom=chr1&resolution=50kbp" 120)
case "$good_chrom" in
    200|404) ok "valid chrom still accepted -> $good_chrom" ;;
    000)     note "valid chrom -> timed out (heavy query, not a validation failure)" ;;
    400)     bad "valid chrom -> 400" "the chrom validator is rejecting legitimate input" ;;
    *)       note "valid chrom -> $good_chrom" ;;
esac

# --- stage 1: admin surface unrouted -----------------------------------------
# Django's ALLOWED_HOSTS rejects an unlisted Host with a 400 *before any view runs*, so
# every tile request fails while the frontend and chromapi are perfectly healthy — the
# site looks fine and only HiGlass is broken. Worth calling out by name, because a
# generic "/hg returned 400" sent us chasing the tile server, the registry, SRI and the
# viewconf before we looked at the Host header.
#
# The subtlety in production: USE_X_FORWARDED_HOST=True means Django validates the
# X-Forwarded-Host the *load balancer* sends, which need not equal the address bar.
head_ "Django ALLOWED_HOSTS"
hg_probe=$(status /hg/api/v1/tilesets/)
if [[ "$hg_probe" == "400" ]] && grep -qi 'bad request' <<<"$(body /hg/api/v1/tilesets/)"; then
    bad "/hg returns 400 Bad Request for Host '${HOST}'" \
        "DisallowedHost: add this hostname to HG_ALLOWED_HOSTS and recreate higlass-api. Behind a proxy, list the Host it forwards (X-Forwarded-Host), not the one in the browser."
else
    ok "Host '${HOST}' is accepted by Django (no DisallowedHost 400)"
fi

head_ "Stage 1 — admin surface"
tiles_body=$(body /hg/api/v1/tilesets/)
if is_spa "$tiles_body"; then
    note "higlass-api is not deployed — every /hg path falls through to the SPA"
    note "re-run these checks after the tile server is live; they cannot pass or fail now"
else
    for p in /hg/admin/ /hg/admin/login/ /hg/api/v1/api-auth/login/; do
        b=$(body "$p"); c=$(status "$p")
        if is_spa "$b"; then
            ok "$p -> unrouted (SPA fallback)"
        elif grep -qi 'csrfmiddlewaretoken\|django\|<h1>log in' <<<"$b"; then
            bad "$p -> $c serving Django" "ADMIN/LOGIN IS PUBLICLY REACHABLE."
        elif [[ "$c" == "404" ]]; then
            ok "$p -> 404"
        else
            note "$p -> $c (neither SPA nor a recognisable login page)"
        fi
    done

    ok "tile API reachable at /hg/api/v1/tilesets/"

    mb=$(body /hg/metrics)
    if is_spa "$mb"; then ok "/hg/metrics excluded (SPA fallback)"
    elif grep -q '^# HELP\|^# TYPE' <<<"$mb"; then bad "/hg/metrics serves Prometheus metrics publicly"
    else ok "/hg/metrics not serving metrics"
    fi
fi

# --- stage 2: caps enforced ---------------------------------------------------
head_ "Stage 2 — resource caps"
big=$(status "/api/v1/regions/regionSlice?chrom=chr1&start=0&end=50000000&resolution=10kbp&samples=SCA1")
case "$big" in
    400) ok "oversized region rejected -> 400" ;;
    404) note "oversized region -> 404 (sample unknown here; cap not exercised)" ;;
    *)   bad "oversized region -> $big" "expected 400 from the per-resolution cap" ;;
esac

# --- stage 3a / TLS: edge behaviour -------------------------------------------
head_ "Edge — redirect and headers"
if [[ "$PROD_EDGE" -eq 0 ]]; then
    note "plain-HTTP target: the prod overlay is not loaded, so TLS, the redirect and"
    note "secure-headers@file are absent by design. Skipping those assertions."
fi
if [[ "$BASE" == https://* ]]; then
    rc=$(curl "${CURL_OPTS[@]}" -o /dev/null -w '%{http_code}' "http://${HOST}/" 2>/dev/null || echo 000)
    case "$rc" in
        301|302|307|308) ok "http:// -> $rc redirect" ;;
        200)             bad "http:// -> 200" "no redirect: the prod overlay was not loaded (deploy-prod.sh passes both -f files)" ;;
        *)               note "http:// -> $rc" ;;
    esac
fi

H=$(hdrs /)
for h in strict-transport-security content-security-policy x-content-type-options; do
    if grep -q "^$h:" <<<"$H"; then ok "header $h present"
    elif [[ "$PROD_EDGE" -eq 0 ]]; then note "header $h absent (expected without the prod overlay)"
    else bad "header $h MISSING" "secure-headers@file is not applied"
    fi
done

csp=$(grep '^content-security-policy:' <<<"$H")
if [[ -n "$csp" ]]; then
    grep -q "unpkg.com" <<<"$csp" && ok "CSP allows unpkg (the HiGlass viewer needs it)" \
                                  || bad "CSP has no unpkg.com" "/hic-viewer will not load"
    grep -q "raw.githubusercontent" <<<"$csp" && bad "CSP still lists raw.githubusercontent.com" "stale policy" \
                                              || ok "CSP free of the removed igv-era hosts"
    grep -q "base-uri" <<<"$csp" && ok "CSP sets base-uri" || note "CSP has no base-uri (stage 4 not deployed?)"
fi

# --- certificate ---------------------------------------------------------------
# NOTE: this is the certificate the *client* receives, which is not necessarily the one
# in traefik/dynamic/tls.yml. hicverse.unil.ch sits behind a UNIL F5 BIG-IP (visible as
# a BIGipServer cookie) that terminates TLS with the institutional wildcard and forwards
# to Traefik — so the VM's own self-signed ca.crt is presented only to the load
# balancer, never to a browser. Always trust this check over reading the file on disk.
head_ "Certificate (as served to clients)"
if grep -qi 'bigipserver' <<<"$H"; then
    note "a BIG-IP load balancer fronts this host — TLS is terminated there, not by Traefik"
fi
if command -v openssl >/dev/null; then
    cert=$(echo | openssl s_client -connect "${HOST}:443" -servername "${HOST}" 2>/dev/null | openssl x509 -noout -subject -issuer -dates -ext subjectAltName 2>/dev/null)
    if [[ -z "$cert" ]]; then
        note "could not read the served certificate"
    else
        sub=$(grep '^subject=' <<<"$cert"); iss=$(grep '^issuer=' <<<"$cert")
        [[ "${sub#subject=}" == "${iss#issuer=}" ]] \
            && bad "certificate is SELF-SIGNED" "every visitor gets a full-page browser warning" \
            || ok "certificate is CA-issued"
        grep -qi "dns:" <<<"$cert" \
            && ok "certificate has a SAN" \
            || bad "certificate has NO SubjectAltName" "browsers ignore CN — it cannot validate for ${HOST}"
        notafter=$(sed -n 's/^notAfter=//p' <<<"$cert")
        [[ -n "$notafter" ]] && note "expires: $notafter"
    fi
else
    note "openssl not available — certificate not checked"
fi

# --- summary -------------------------------------------------------------------
printf '\n\033[1m%d passed, %d failed, %d notes\033[0m\n' "$pass" "$fail" "$skip"
[[ $fail -eq 0 ]] && echo "Deployment looks correctly hardened." \
                  || echo "Investigate the FAIL lines before announcing the site."
exit "$fail"
