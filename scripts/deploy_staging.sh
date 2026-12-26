#!/usr/bin/env bash
# Staging deploy step for Chilling with Chai (Cloud Run service `great-minds-staging`).
#
# Staging is shared by every team, so do not run this directly. Use:
#
#   python3 scripts/release_pipeline.py --team <team> stage
#
# That command takes the Staging lock, picks the PRs whose issues are claimed, merges their
# exact commits into a throwaway worktree and then calls this script to test, deploy and
# validate that worktree.
#
# Options:
#   --source DIR             Worktree to deploy (required)
#   --base-sha SHA           Commit of main the build is based on
#   --pr-shas 3:SHA,4:SHA    PRs in the build, with the exact commit of each
#   --skipped 5:SHA:reason   PRs left out, with the reason
#   --validation-report FILE Where to write the gameplay validation report
#   --skip-tests             Skip unit tests
#   --skip-gameplay-tests    Skip the live gameplay validation
#
# With STAGING_IMAGE=host/project/repository/name set, the image is built here with Docker and pushed
# there. The GitHub workflow uses this because its account may not start Cloud Build jobs.

set -euo pipefail

SERVICE="great-minds-staging"
REGION="us-central1"
PROJECT="great-minds-party-8472"
STAGING_BUCKET="gs://great-minds-party-8472-staging-data"
STAGING_URL="https://great-minds-staging-4tmq3f3fcq-uc.a.run.app"
PRODUCTION_URL="https://chillinwithchai.fun"
CONCURRENCY="400"
MEMORY="1Gi"
MAX_INSTANCES="1"

if [[ -x "/opt/homebrew/bin/python3.13" ]]; then
  export CLOUDSDK_PYTHON="/opt/homebrew/bin/python3.13"
fi

SKIP_TESTS="false"
SKIP_GAMEPLAY_TESTS="false"
VALIDATION_REPORT=""
DEPLOY_SOURCE=""
BASE_SHA=""
PR_SHAS=""
SKIPPED=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-tests) SKIP_TESTS="true"; shift ;;
    --skip-gameplay-tests) SKIP_GAMEPLAY_TESTS="true"; shift ;;
    --source|--base-sha|--pr-shas|--skipped|--validation-report)
      if [[ $# -lt 2 ]]; then
        echo "Missing value for $1" >&2
        exit 2
      fi
      case "$1" in
        --source) DEPLOY_SOURCE="$2" ;;
        --base-sha) BASE_SHA="$2" ;;
        --pr-shas) PR_SHAS="$2" ;;
        --skipped) SKIPPED="$2" ;;
        --validation-report) VALIDATION_REPORT="$2" ;;
      esac
      shift 2
      ;;
    -h|--help)
      sed -n '2,22p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [[ -z "$DEPLOY_SOURCE" ]]; then
  echo "❌ Staging is shared. Deploy it with: python3 scripts/release_pipeline.py --team <team> stage" >&2
  exit 2
fi

# 3:sha,4:sha -> 3,4
STAGED_PR_NUMBERS="$(sed -E 's/:[^,]*//g' <<< "$PR_SHAS")"
PR_NUMBER=""
GIT_REF="staging-preview"
if [[ -z "$STAGED_PR_NUMBERS" ]]; then
  GIT_REF="main"
elif [[ "$STAGED_PR_NUMBERS" != *,* ]]; then
  PR_NUMBER="$STAGED_PR_NUMBERS"
fi
GIT_SHA="$(git -C "$DEPLOY_SOURCE" rev-parse HEAD)"

# The tests and checks come from the PRs. On GitHub this machine also holds a login and a token that can
# post results, so they run in a container that sees only the build's own files.
run_from_build() {
  local out="$1"
  shift
  if [[ -n "${STAGING_IMAGE:-}" ]]; then
    docker run --rm --init --volume "${DEPLOY_SOURCE}:/build:ro" --volume "${out}:/out" --workdir /build \
      --env PYTHONDONTWRITEBYTECODE=1 --env STAGING_URL= --env ARCADE_DATA_DIR=/tmp/data --env OUT=/out \
      python:3.12 "$@"
  else
    (cd "$DEPLOY_SOURCE" && env -u GH_TOKEN STAGING_URL="" OUT="$out" "$@")
  fi
}
OUT_DIR="$(mktemp -d "/tmp/cwc-staging-out.XXXXXX")"

if [[ "$SKIP_TESTS" != "true" ]]; then
  echo "🧪 Running unit tests on the combined build..."
  run_from_build "$OUT_DIR" python3 -m unittest discover -s tests -v
fi

echo "🧪 Deploying ${GIT_SHA:0:7} (PRs: ${STAGED_PR_NUMBERS:-none, main only}) to '${SERVICE}'..."
DEPLOY_FROM=(--source "$DEPLOY_SOURCE")
if [[ -n "${STAGING_IMAGE:-}" ]]; then
  docker build --quiet --platform linux/amd64 --tag "${STAGING_IMAGE}:${GIT_SHA}" "$DEPLOY_SOURCE"
  docker push --quiet "${STAGING_IMAGE}:${GIT_SHA}"
  DEPLOY_FROM=(--image "${STAGING_IMAGE}:${GIT_SHA}")
fi
gcloud run deploy "$SERVICE" \
  "${DEPLOY_FROM[@]}" \
  --region "$REGION" \
  --project "$PROJECT" \
  --concurrency "$CONCURRENCY" \
  --memory "$MEMORY" \
  --max-instances "$MAX_INSTANCES" \
  --update-env-vars "^@^APP_ENV=staging@ALLOW_ADMIN_PASSCODE_FALLBACK=0@PRODUCTION_URL=${PRODUCTION_URL}@STAGING_URL=${STAGING_URL}@STAGING_GIT_REF=${GIT_REF}@STAGING_GIT_SHA=${GIT_SHA}@STAGING_BASE_SHA=${BASE_SHA}@STAGING_PR_NUMBER=${PR_NUMBER}@STAGING_PR_NUMBERS=${STAGED_PR_NUMBERS}@STAGING_PR_SHAS=${PR_SHAS}@STAGING_SKIPPED_PRS=${SKIPPED}" \
  --quiet

RESOLVED_URL="$(gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" --format='value(status.url)')"
TARGET_URL="${RESOLVED_URL:-$STAGING_URL}"

echo "🔍 Smoke-testing Staging at: ${TARGET_URL}"
HEALTH_JSON="$(curl -fsS --max-time 15 "${TARGET_URL}/api/health")" || {
  echo "❌ Staging /api/health failed!" >&2
  exit 1
}
echo "   /api/health -> ${HEALTH_JSON}"

GAMES_COUNT="$(curl -fsS --max-time 15 "${TARGET_URL}/api/arcade/games" | python3 -c "import json,sys; d=json.load(sys.stdin); print(len(d.get('games', [])))")" || {
  echo "❌ Staging /api/arcade/games failed!" >&2
  exit 1
}
if [[ "${GAMES_COUNT:-0}" -lt 5 ]]; then
  echo "❌ Staging returned only ${GAMES_COUNT:-0} games!" >&2
  exit 1
fi
echo "   /api/arcade/games -> ${GAMES_COUNT} published games OK"

GAMEPLAY_OK="skipped"
if [[ "$SKIP_GAMEPLAY_TESTS" != "true" ]]; then
  REPORT_FILE="${VALIDATION_REPORT:-$(mktemp "/tmp/cwc-staging-validation.XXXXXX")}"
  echo ""
  echo "🎮 Running all-games live multiplayer gameplay validation against Staging..."
  # The checks must match the deployed code, not this checkout.
  # shellcheck disable=SC2016
  if run_from_build "$OUT_DIR" sh -c 'exec python3 scripts/validate_gameplay.py --base-url "$1" --report "$OUT/report.json"' sh "$TARGET_URL"; then
    GAMEPLAY_OK="passed"
  else
    GAMEPLAY_OK="failed"
  fi
  if [[ -f "$OUT_DIR/report.json" && ! -L "$OUT_DIR/report.json" ]]; then
    cp "$OUT_DIR/report.json" "$REPORT_FILE"
  fi
  if [[ -f "$REPORT_FILE" ]]; then
    echo "📤 Uploading staging_validation.json receipt to ${STAGING_BUCKET}..."
    gcloud storage cp "$REPORT_FILE" "${STAGING_BUCKET}/staging_validation.json" \
      --project "$PROJECT" --content-type "application/json" --quiet \
      || echo "⚠️  Could not upload the receipt, so publishing stays blocked until it is uploaded." >&2
  fi
  if [[ "$GAMEPLAY_OK" != "passed" ]]; then
    echo ""
    echo "❌ Staging multiplayer gameplay validation FAILED!" >&2
    echo "   Staging URL: ${TARGET_URL}" >&2
    echo "   Report JSON: ${REPORT_FILE}" >&2
    echo "   Diagnose suspect PRs: python3 scripts/release_pipeline.py diagnose --report ${REPORT_FILE}" >&2
    exit 1
  fi
fi

echo ""
echo "✅ Isolated Staging deployment complete!"
echo "   Staging URL:       ${TARGET_URL}"
echo "   Release Manager:   ${PRODUCTION_URL}/admin#releases"
echo "   Ref / Commit:      ${GIT_REF} (${GIT_SHA:0:7})"
echo "   Gameplay Gate:     ${GAMEPLAY_OK}"
if [[ -n "$STAGED_PR_NUMBERS" ]]; then
  echo "   Included PR(s):    #${STAGED_PR_NUMBERS//,/, #}"
fi
if [[ -n "$SKIPPED" ]]; then
  echo "   Left out:          $(sed -E 's/([0-9]+):[^:,]*:([^,]*)/#\1 (\2)/g; s/,/, /g' <<< "$SKIPPED")"
fi
