#!/usr/bin/env bash
# Zero-downtime Blue/Green deployment script for Chilling with Chai (Cloud Run).
#
# Publishing goes through `python3 scripts/release_pipeline.py promote`, which
# takes the Production lock, checks every approval and calls this script. Only --rollback is
# meant to be run by hand.
#
#   1. Tags the serving revision as `blue` (instant rollback target).
#   2. Runs unit tests, then deploys the build with no traffic as `green`.
#   3. Checks Green: health, game list and the full multiplayer validation.
#      If anything fails, Blue was never touched.
#   4. Optionally waits (`--wait`, up to 10 min) for live games to finish. Rooms persist in
#      /data/rooms, so games survive the switch either way.
#   5. Moves 100% of traffic to Green, then checks the live site the same way.
#      If anything fails from here on, traffic goes back to Blue.
#
# Options:
#   --source DIR          Worktree holding the exact build to publish
#   --expect-main SHA     Stop before the switch if main is no longer at SHA
#   --wait                Wait for live games before switching
#   --stage-only          Deploy and check Green without moving traffic
#   --promote             Move traffic to the Green that is already deployed
#   --rollback            Move all traffic back to Blue
#   --from-origin-main    Build from a clean worktree of origin/main
#   --skip-tests, --skip-gameplay-tests
#   (PRODUCTION_IMAGE=host/project/repository/name builds the image here instead of in Cloud Build)
#   --unlocked            Emergency only: run without the release pipeline's lock
#
# Exit codes: 0 done, 20 failed after the switch and rolled back, 21 rollback failed too,
# anything else means it stopped before the switch.

set -euo pipefail

SERVICE="great-minds"
REGION="us-central1"
PROJECT="great-minds-party-8472"
LIVE_DOMAIN="https://chillinwithchai.fun"
STAGING_URL="https://great-minds-staging-4tmq3f3fcq-uc.a.run.app"
CONCURRENCY="400"
MEMORY="1Gi"
MAX_INSTANCES="1"

if [[ -x "/opt/homebrew/bin/python3.13" ]]; then
  export CLOUDSDK_PYTHON="/opt/homebrew/bin/python3.13"
fi

MODE="deploy"
WAIT_FOR_IDLE="false"
SKIP_TESTS="false"
SKIP_GAMEPLAY_TESTS="false"
FROM_ORIGIN_MAIN="false"

DEPLOY_SOURCE=""
EXPECT_MAIN=""
EXPECT_LIVE_SHA=""
UNLOCKED="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --wait) WAIT_FOR_IDLE="true" ;;
    --stage-only) MODE="stage" ;;
    --promote) MODE="promote" ;;
    --rollback) MODE="rollback" ;;
    --skip-tests) SKIP_TESTS="true" ;;
    --skip-gameplay-tests) SKIP_GAMEPLAY_TESTS="true" ;;
    --from-origin-main) FROM_ORIGIN_MAIN="true" ;;
    --unlocked) UNLOCKED="true" ;;
    --source|--expect-main)
      if [[ $# -lt 2 ]]; then
        echo "Missing value for $1" >&2
        exit 2
      fi
      if [[ "$1" == "--source" ]]; then DEPLOY_SOURCE="$2"; else EXPECT_MAIN="$2"; fi
      shift
      ;;
    -h|--help)
      sed -n '2,32p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
  shift
done

if [[ "$MODE" != "rollback" && "${CWC_PRODUCTION_LOCK:-}" != "held" && "$UNLOCKED" != "true" ]]; then
  echo "❌ Publish with the Publish workflow on GitHub, or: python3 scripts/release_pipeline.py promote" >&2
  echo "   (Emergency only: add --unlocked to run this script on its own.)" >&2
  exit 2
fi

WORKTREE_DIR=""
SWITCHED="false"
on_exit() {
  local code=$?
  trap - EXIT
  set +e
  if [[ "$SWITCHED" == "true" && "$code" -ne 0 ]]; then
    echo "❌ Failed after the switch. Moving all traffic back to Blue..." >&2
    if gcloud run services update-traffic "$SERVICE" \
      --region "$REGION" --project "$PROJECT" --to-tags blue=100 --quiet; then
      echo "⏪ Blue is live again." >&2
      code=20
    else
      echo "🚨 Could not move traffic back to Blue. Run: ./scripts/deploy_blue_green.sh --rollback" >&2
      code=21
    fi
  fi
  if [[ -n "$WORKTREE_DIR" && -d "$WORKTREE_DIR" ]]; then
    git worktree remove --force "$WORKTREE_DIR" >/dev/null 2>&1 || rm -rf "$WORKTREE_DIR"
  fi
  exit "$code"
}
trap on_exit EXIT
trap 'exit 130' INT TERM

get_live_revision() {
  gcloud run services describe "$SERVICE" \
    --region "$REGION" --project "$PROJECT" \
    --format="json" | python3 -c "
import json, sys
svc = json.load(sys.stdin)
traffic = svc.get('status', {}).get('traffic', [])
best = max(traffic, key=lambda t: int(t.get('percent') or 0), default={})
print(best.get('revisionName', ''))
"
}

# The check script comes with the release. On GitHub this machine also holds the Production login and
# the key for main, so the script runs in a container that sees only the release's own files.
run_game_checks() {
  local source
  source="$(cd "${DEPLOY_SOURCE:-.}" && pwd)"
  if [[ -n "${PRODUCTION_IMAGE:-}" ]]; then
    docker run --rm --volume "${source}:/release:ro" --env PYTHONDONTWRITEBYTECODE=1 \
      python:3.12-slim python3 /release/scripts/validate_gameplay.py --base-url "$1"
  else
    python3 "${source}/scripts/validate_gameplay.py" --base-url "$1"
  fi
}

get_tag_url() {
  local tag="$1"
  gcloud run services describe "$SERVICE" \
    --region "$REGION" --project "$PROJECT" \
    --format="json" | python3 -c "
import json, sys
svc = json.load(sys.stdin)
for t in svc.get('status', {}).get('traffic', []):
    if t.get('tag') == '$tag' and t.get('url'):
        print(t['url'])
        break
"
}

check_health_url() {
  local url="$1"
  curl -fsS --max-time 10 "${url}/api/health"
}

if [[ "$MODE" == "rollback" ]]; then
  echo "⏪ Rolling back 100% traffic to tagged 'blue' revision..."
  gcloud run services update-traffic "$SERVICE" \
    --region "$REGION" --project "$PROJECT" \
    --to-tags blue=100 --quiet
  echo "✅ Rollback complete. Live health:"
  check_health_url "$LIVE_DOMAIN" | python3 -m json.tool
  exit 0
fi

if [[ "$MODE" == "deploy" || "$MODE" == "stage" ]]; then
  if [[ -n "$DEPLOY_SOURCE" ]]; then
    GIT_REF="main"
    GIT_SHA="$(git -C "$DEPLOY_SOURCE" rev-parse HEAD)"
  elif [[ "$FROM_ORIGIN_MAIN" == "true" ]]; then
    echo "🔄 Fetching latest origin/main into an isolated temp worktree..."
    git fetch origin main --prune --quiet
    WORKTREE_DIR="$(mktemp -d "/tmp/cwc-prod-deploy.XXXXXX")"
    rm -rf "$WORKTREE_DIR"
    git worktree add --detach "$WORKTREE_DIR" origin/main --quiet
    DEPLOY_SOURCE="$WORKTREE_DIR"
    GIT_REF="main"
    GIT_SHA="$(git -C "$WORKTREE_DIR" rev-parse HEAD)"
  else
    DEPLOY_SOURCE="."
    GIT_REF="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo main)"
    GIT_SHA="$(git rev-parse HEAD 2>/dev/null || echo "")"
  fi

  EXPECT_LIVE_SHA="$GIT_SHA"

  if [[ "$SKIP_TESTS" != "true" ]]; then
    echo "🧪 Running unit tests before staging Green..."
    (cd "$DEPLOY_SOURCE" && STAGING_URL="" python3 -m unittest discover -s tests -v)
  fi

  CURRENT_REV="$(get_live_revision)"
  if [[ -z "$CURRENT_REV" ]]; then
    echo "❌ Could not find the live revision, so there would be nothing to roll back to. Stopping." >&2
    exit 1
  fi
  echo "🔵 Pinning current live revision ($CURRENT_REV) as tag 'blue'..."
  gcloud run services update-traffic "$SERVICE" \
    --region "$REGION" --project "$PROJECT" \
    --set-tags "blue=${CURRENT_REV}" --quiet

  echo "🟢 Building & staging new revision (${GIT_REF} @ ${GIT_SHA:0:7}) with --no-traffic --tag green..."
  DEPLOY_FROM=(--source "$DEPLOY_SOURCE")
  if [[ -n "${PRODUCTION_IMAGE:-}" ]]; then
    docker build --quiet --platform linux/amd64 --tag "${PRODUCTION_IMAGE}:${GIT_SHA}" "$DEPLOY_SOURCE"
    docker push --quiet "${PRODUCTION_IMAGE}:${GIT_SHA}"
    DEPLOY_FROM=(--image "${PRODUCTION_IMAGE}:${GIT_SHA}")
  fi
  gcloud run deploy "$SERVICE" \
    "${DEPLOY_FROM[@]}" \
    --region "$REGION" \
    --project "$PROJECT" \
    --no-traffic \
    --tag green \
    --concurrency "$CONCURRENCY" \
    --memory "$MEMORY" \
    --max-instances "$MAX_INSTANCES" \
    --update-env-vars "APP_ENV=production,PRODUCTION_URL=${LIVE_DOMAIN},STAGING_URL=${STAGING_URL},DEPLOY_GIT_REF=${GIT_REF},DEPLOY_GIT_SHA=${GIT_SHA}" \
    --quiet

  GREEN_URL="$(get_tag_url green)"
  if [[ -z "$GREEN_URL" ]]; then
    echo "❌ Could not resolve Green preview URL. Production Blue was NOT touched." >&2
    exit 1
  fi
  echo "🔍 Smoke-testing Green at: $GREEN_URL"

  HEALTH_JSON="$(check_health_url "$GREEN_URL")" || {
    echo "❌ Green /api/health failed! Aborting — Blue remains 100% live." >&2
    exit 1
  }
  echo "   /api/health -> $HEALTH_JSON"

  GAMES_COUNT="$(curl -fsS --max-time 10 "${GREEN_URL}/api/arcade/games" | python3 -c "import json,sys; d=json.load(sys.stdin); print(len(d.get('games', [])))")" || {
    echo "❌ Green /api/arcade/games failed! Aborting — Blue remains 100% live." >&2
    exit 1
  }
  if [[ "${GAMES_COUNT:-0}" -lt 5 ]]; then
    echo "❌ Green returned only ${GAMES_COUNT:-0} games! Aborting — Blue remains 100% live." >&2
    exit 1
  fi
  echo "   /api/arcade/games -> ${GAMES_COUNT} published games OK"

  if [[ "$SKIP_GAMEPLAY_TESTS" != "true" ]]; then
    echo "🎮 Running all-games live multiplayer gameplay validation against isolated Green..."
    if ! run_game_checks "$GREEN_URL"; then
      echo "❌ Green multiplayer gameplay validation FAILED! Aborting — Blue remains 100% live." >&2
      exit 1
    fi
  fi

  if [[ "$MODE" == "stage" ]]; then
    echo ""
    echo "✅ Green is staged & verified (0% live traffic)."
    echo "   Preview URL: $GREEN_URL"
    echo "   Promote when ready: ./scripts/deploy_blue_green.sh --promote"
    exit 0
  fi
fi

# --- Promote Green -> 100% traffic ---
if [[ "$WAIT_FOR_IDLE" == "true" ]]; then
  WAIT_MAX_SECONDS="${WAIT_MAX_SECONDS:-600}"
  WAIT_STARTED_AT="$(date +%s)"
  echo "⏳ Waiting for active live players on Blue to finish (--wait, max ${WAIT_MAX_SECONDS}s)..."
  while true; do
    INFO="$(curl -fsS --max-time 10 "${LIVE_DOMAIN}/api/health" 2>/dev/null || echo '{}')"
    # activeSse is not used: closed connections stay counted for a while, including our own checks'.
    PLAYERS="$(python3 -c "import json,sys; d=json.load(sys.stdin); print(int(d.get('recentPlayers', d.get('activePlayers')) or 0))" <<< "$INFO")"
    if [[ "$PLAYERS" -eq 0 ]]; then
      echo "   Nobody is playing — safe to switch!"
      break
    fi
    ELAPSED="$(( $(date +%s) - WAIT_STARTED_AT ))"
    if [[ "$ELAPSED" -ge "$WAIT_MAX_SECONDS" ]]; then
      echo "   Reached --wait cap (${ELAPSED}s); rooms persist via /data/rooms/ for seamless Green hydration — proceeding with cutover."
      sleep 3
      break
    fi
    echo "   ${PLAYERS} player(s) in a live game... checking again in 10s"
    sleep 10
  done
else
  # Allow 3 seconds so Blue's 2s snapshot ticker flushes any in-flight room state to /data/rooms/
  echo "💾 Waiting 3s for active room snapshot flush before cutover..."
  sleep 3
fi

if [[ -n "$EXPECT_MAIN" ]]; then
  CURRENT_MAIN="$(git ls-remote origin refs/heads/main | cut -f1)"
  if [[ "$CURRENT_MAIN" != "$EXPECT_MAIN" ]]; then
    echo "❌ main moved during the release (${EXPECT_MAIN:0:7} -> ${CURRENT_MAIN:0:7}). Stopping before the switch; Blue stays live." >&2
    exit 1
  fi
fi

echo "🚀 Switching 100% traffic to Green (Blue stays ready for rollback)..."
SWITCHED="true"
gcloud run services update-traffic "$SERVICE" \
  --region "$REGION" --project "$PROJECT" \
  --to-tags green=100 --quiet

# From here on, any failure moves traffic back to Blue (see on_exit).
echo "✅ Checking the live site ($LIVE_DOMAIN)..."
live_site_ok() {
  LIVE_HEALTH="$(check_health_url "$LIVE_DOMAIN")" || return 1
  EXPECT_LIVE_SHA="$EXPECT_LIVE_SHA" python3 -c '
import json, os, sys
d = json.load(sys.stdin)
want = os.environ["EXPECT_LIVE_SHA"]
sys.exit(0 if d.get("status") == "ok" and not d.get("draining") and (not want or d.get("gitSha") == want) else 1)
' <<< "$LIVE_HEALTH"
}
# The switch can take a few seconds to reach the public address.
LIVE_READY="false"
for _ in 1 2 3 4 5 6; do
  if live_site_ok; then
    LIVE_READY="true"
    break
  fi
  sleep "${LIVE_CHECK_INTERVAL:-5}"
done
if [[ "$LIVE_READY" != "true" ]]; then
  echo "❌ The live site is not serving a healthy copy of this release." >&2
  exit 1
fi
echo "$LIVE_HEALTH" | python3 -m json.tool
if [[ "$SKIP_GAMEPLAY_TESTS" != "true" ]]; then
  # Covers the game list too: a missing published game fails the validation.
  run_game_checks "$LIVE_DOMAIN"
fi
echo ""
echo "🎉 Blue/Green cutover complete!"
echo "   Instant rollback if needed: ./scripts/deploy_blue_green.sh --rollback"
