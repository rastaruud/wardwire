#!/usr/bin/env bash
# wardwire helper (runs on your Mac, not in the container). Same flow as the Quaywatch helper:
# 1. takes the NEWEST wardwire-step*.zip from ~/Downloads, copies it into your git clone,
#    commits with COMMIT_MSG.txt (removed before the commit) and pushes main
# 2. waits for the GitHub Actions build of that commit (needs `gh`)
# 3. re-pulls the image, redeploys the Portainer stack and waits until the container is running and healthy
#
# Settings do NOT live in this script but in ~/.ww-push.env (chmod 600), e.g.:
#   PORTAINER_URL=https://portainer.example.com:9443
#   PORTAINER_INSECURE=0                 # 1 = accept self-signed TLS
# The Portainer API key (Portainer > My account > Access tokens) is best kept in the
# macOS Keychain instead of a file (the script reads it from there when PORTAINER_API_KEY is empty):
#   security add-generic-password -a "$USER" -s wardwire-portainer -w      # prompts for the key
# Alternatively put PORTAINER_API_KEY=ptr_xxx in ~/.ww-push.env. With no key at all: WW_SKIP_DEPLOY=1 and
# redeploy by hand in Portainer.
# More optional variables (environment or env file):
#   WW_REPO (default ~/wardwire-git), WW_DOWNLOADS (~/Downloads), WW_ENV_FILE
#   PORTAINER_STACK (default wardwire), PORTAINER_ENDPOINT (empty = first environment)
#   WW_HEALTH_TIMEOUT (seconds, default 300)
#   WW_SKIP_DEPLOY=1       push only, do not deploy
#   WW_SKIP_BUILD_WAIT=1   do not wait for GitHub Actions (e.g. without `gh`)
#   Without PORTAINER_URL/PORTAINER_API_KEY the Portainer step is skipped.
set -euo pipefail

ENV_FILE="${WW_ENV_FILE:-$HOME/.ww-push.env}"
if [ -f "$ENV_FILE" ]; then
  # GNU stat (Linux) first; on macOS '-c' fails, then the BSD variant is used
  perms="$(stat -c '%a' "$ENV_FILE" 2>/dev/null || stat -f '%Lp' "$ENV_FILE" 2>/dev/null || echo '?')"
  case "$perms" in
    600|400) ;;
    *) echo "WARNING: $ENV_FILE has permissions $perms - please run 'chmod 600 $ENV_FILE' (it contains the API key)." >&2 ;;
  esac
  # shellcheck disable=SC1090
  source "$ENV_FILE"
fi

PORTAINER_URL="${PORTAINER_URL:-https://portainer.home.jaekle.ch}"
PORTAINER_API_KEY="${PORTAINER_API_KEY:-}"
if [ -z "$PORTAINER_API_KEY" ] && command -v security >/dev/null 2>&1; then
  # macOS Keychain (entry wardwire-portainer); empty if not present
  PORTAINER_API_KEY="$(security find-generic-password -a "${USER:-$(id -un)}" -s wardwire-portainer -w 2>/dev/null || true)"
fi
STACK_NAME="${PORTAINER_STACK:-wardwire}"
PORTAINER_ENDPOINT="${PORTAINER_ENDPOINT:-}"
PORTAINER_INSECURE="${PORTAINER_INSECURE:-0}"
HEALTH_TIMEOUT="${WW_HEALTH_TIMEOUT:-300}"
REPO="${WW_REPO:-$HOME/wardwire-git}"
DL="${WW_DOWNLOADS:-$HOME/Downloads}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

case "$REPO" in ""|"/"|"$HOME") echo "WW_REPO ($REPO) is not a sensible git clone folder."; exit 1 ;; esac
[ -d "$REPO/.git" ] || { echo "$REPO is not a git clone of wardwire."; exit 1; }
zip="$(ls -t "$DL"/wardwire-step*.zip 2>/dev/null | head -n 1 || true)"
[ -n "$zip" ] || { echo "No wardwire-step*.zip found in $DL."; exit 1; }
echo "Newest ZIP file: $zip"

unzip -q "$zip" -d "$TMP"
src="$TMP/wardwire"
[ -d "$src" ] || { echo "Unexpected ZIP structure (no wardwire/ folder)."; exit 1; }
[ -s "$src/COMMIT_MSG.txt" ] || { echo "This ZIP contains no COMMIT_MSG.txt."; exit 1; }
msg="$(cat "$src/COMMIT_MSG.txt")"
rm -f "$src/COMMIT_MSG.txt"            # never ends up in the repository

# Replace the clone's contents with the ZIP contents (except .git), same as the Quaywatch helper
if command -v rsync >/dev/null; then
  rsync -a --delete --exclude .git "$src/" "$REPO/"
else
  find "$REPO" -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +
  cp -a "$src"/. "$REPO"/
fi

cd "$REPO"
git add -A
if git diff --cached --quiet; then
  echo "Nothing changed - the repository already has this version."
  exit 0
fi
[ -f VERSION ] && echo "Version:  $(tr -d '[:space:]' < VERSION)"
echo "Commit message: $msg"
git commit -q -m "$msg"
git push origin main
sha="$(git rev-parse HEAD)"
slug="$(git remote get-url origin | sed -E 's#^(git@github\.com:|https://github\.com/)##; s#\.git$##')"
echo "Pushed. Build progress: https://github.com/$slug/actions"

# ---------------------------------------------------------------- Deploy
[ "${WW_SKIP_DEPLOY:-0}" = "1" ] && exit 0
if [ -z "$PORTAINER_URL" ] || [ -z "$PORTAINER_API_KEY" ]; then
  echo "PORTAINER_URL / PORTAINER_API_KEY not set - skipping the Portainer step."
  exit 0
fi
command -v jq >/dev/null || { echo "jq is required for the Portainer step (brew install jq)."; exit 1; }

# 1) wait for the image build, otherwise Portainer would still pull the OLD image
if [ "${WW_SKIP_BUILD_WAIT:-0}" != "1" ]; then
  if command -v gh >/dev/null; then
    echo "Waiting for ALL GitHub Actions runs of ${sha:0:7} ..."
    stable=0; prev=-1; t0=$(date +%s)
    while :; do
      runs="$(gh run list --commit "$sha" --limit 50 --json databaseId,workflowName,status,conclusion 2>/dev/null || echo '[]')"
      n="$(jq 'length' <<<"$runs")"
      open="$(jq '[.[]|select(.status!="completed")]|length' <<<"$runs")"
      if [ "$n" -gt 0 ] && [ "$open" = 0 ] && [ "$n" = "$prev" ]; then
        stable=$((stable+1)); [ "$stable" -ge 2 ] && break      # the same finished set twice in a row
      else
        stable=0
      fi
      prev="$n"
      elapsed=$(( $(date +%s) - t0 ))
      [ "$n" = 0 ] && [ "$elapsed" -gt 240 ] && { echo "No Actions runs found for this commit (Actions enabled? 'gh auth status'?) - no deploy."; exit 1; }
      [ "$elapsed" -gt 1500 ] && { echo "Timed out waiting for the build - no deploy."; exit 1; }
      sleep 8
    done
    jq -r '.[]|"  \(.workflowName): \(.conclusion)"' <<<"$runs"
    if [ "$(jq '[.[]|select(.conclusion!="success" and .conclusion!="skipped")]|length' <<<"$runs")" != 0 ]; then
      echo "At least one workflow FAILED - no deploy."; exit 1
    fi
    echo "All builds succeeded."
  else
    echo "WARNING: 'gh' is missing - cannot wait for the build; Portainer may still pull the old image."
  fi
fi

# 2) Portainer calls
BASE="${PORTAINER_URL%/}/api"
CURL=(curl -fsS --max-time 60 -H "X-API-Key: $PORTAINER_API_KEY")
[ "$PORTAINER_INSECURE" = "1" ] && CURL+=(-k)
api() {
  "${CURL[@]}" "$@" && return 0
  local rc=$? url=""
  for a in "$@"; do url="$a"; done
  echo "Portainer call failed (curl code $rc): $url" >&2
  echo "  -> check PORTAINER_URL, PORTAINER_API_KEY (401 = wrong key) and, if needed, PORTAINER_INSECURE=1." >&2
  return "$rc"
}

# fetch first, parse second: a failing jq must never show up as a misleading curl write error
if [ -z "$PORTAINER_ENDPOINT" ]; then
  endpoints_json="$(api "$BASE/endpoints")" || exit 1
  EP="$(jq -r '.[0].Id' <<<"$endpoints_json")"
else
  EP="$PORTAINER_ENDPOINT"
fi
stacks_json="$(api "$BASE/stacks")" || exit 1
stack_json="$(jq -c --arg n "$STACK_NAME" '[.[] | select(.Name==$n)] | first // empty' <<<"$stacks_json")"
[ -n "$stack_json" ] || { echo "Stack '$STACK_NAME' not found in Portainer (create it by hand once, see README)."; exit 1; }
SID="$(jq -r '.Id' <<<"$stack_json")"
ENV_JSON="$(jq -c '.Env // []' <<<"$stack_json")"
IS_GIT="$(jq -r 'if .GitConfig then "yes" else "no" end' <<<"$stack_json")"
echo "Stack '$STACK_NAME' id=$SID endpoint=$EP git=$IS_GIT"

start_ts="$(date +%s)"
if [ "$IS_GIT" = "yes" ]; then
  payload="$(jq -nc --argjson env "$ENV_JSON" '{env:$env, prune:false, pullImage:true}')"
  api -X PUT -H "Content-Type: application/json" -d "$payload" \
      "$BASE/stacks/$SID/git/redeploy?endpointId=$EP" >/dev/null
else
  content="$(api "$BASE/stacks/$SID/file" | jq -r '.StackFileContent')"
  payload="$(jq -nc --arg c "$content" --argjson env "$ENV_JSON" \
             '{stackFileContent:$c, env:$env, prune:false, pullImage:true}')"
  api -X PUT -H "Content-Type: application/json" -d "$payload" \
      "$BASE/stacks/$SID?endpointId=$EP" >/dev/null
fi
echo "Redeploy triggered (pullImage=true)."

# 3) wait until the stack's containers are running and healthy (compose project label = stack name, lowercase)
project="$(tr '[:upper:]' '[:lower:]' <<<"$STACK_NAME")"
filters="$(jq -rn --arg p "com.docker.compose.project=$project" '{label:[$p]}|@json|@uri')"
deadline=$(( $(date +%s) + HEALTH_TIMEOUT ))
saw_new=0
echo "Waiting up to ${HEALTH_TIMEOUT}s for healthy containers ..."
while :; do
  list="$(api "$BASE/endpoints/$EP/docker/containers/json?all=1&filters=$filters")"
  total="$(jq 'length' <<<"$list")"
  fresh="$(jq --argjson t "$((start_ts-5))" '[.[]|select(.Created>=$t)]|length' <<<"$list")"
  [ "$fresh" -gt 0 ] && saw_new=1
  bad=0; summary=""
  for id in $(jq -r '.[].Id' <<<"$list"); do
    info="$(api "$BASE/endpoints/$EP/docker/containers/$id/json")"
    name="$(jq -r '.Name|ltrimstr("/")' <<<"$info")"
    state="$(jq -r '.State.Status' <<<"$info")"
    health="$(jq -r '.State.Health.Status // "none"' <<<"$info")"
    summary+="$name=$state/$health  "
    if [ "$state" != "running" ] || { [ "$health" != "none" ] && [ "$health" != "healthy" ]; }; then bad=1; fi
  done
  # right after the call the OLD containers may still be listed -> require new ones (or give up after 60 s)
  if [ "$total" -gt 0 ] && [ "$bad" = 0 ] && { [ "$saw_new" = 1 ] || [ "$(date +%s)" -gt $((start_ts+60)) ]; }; then
    [ "$saw_new" = 1 ] || echo "Note: no newly created containers seen (image unchanged?)."
    echo "Healthy: $summary"; echo "Deploy OK."; exit 0
  fi
  if [ "$(date +%s)" -gt "$deadline" ]; then
    echo "TIMEOUT - not healthy: $summary"; exit 1
  fi
  sleep 5
done
