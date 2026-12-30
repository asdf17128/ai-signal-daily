#!/usr/bin/env bash
# AI Signal Daily / AI早高峰 — Single-chain daily automation (mutex-locked, resumable, zero-parallel-crash)
# Pipeline order:
#   Phase 1: Curate 6 pieces (news + hot paper + 2 thought/founder + 2 agent/coding) -> deploy blog immediately
#   Cooldown: 10s pause so local LLM settles cleanly before Metal TTS starts
#   Phase 2: Write zero-fluff 15-min script + low-RAM batched VoxCPM2 synthesis -> deploy MP3 + podcast.xml
#   Phase 3: Commit & push updated digest/archive/site/podcast.xml to GitHub (excluding audio/ & voice_ref/)
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"
export TZ="${TZ:-Asia/Shanghai}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

TARGET_DATE="$(date +%Y-%m-%d)"
DRY_RUN=0
SKIP_PODCAST=0
SKIP_GIT=0
SKIP_DEPLOY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --date)
      TARGET_DATE="$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --skip-podcast)
      SKIP_PODCAST=1
      shift
      ;;
    --skip-git)
      SKIP_GIT=1
      shift
      ;;
    --skip-deploy)
      SKIP_DEPLOY=1
      shift
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

LOG_DIR="${REPO_ROOT}/state/cache_tmp/logs"
mkdir -p "${LOG_DIR}"
LOG_FILE="${LOG_DIR}/daily-${TARGET_DATE}.log"
ln -sfn "${LOG_FILE}" "${LOG_DIR}/latest.log"

log() {
  printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "${LOG_FILE}"
}

# 1. Atomic POSIX mutex lock (prevents overlapping runs that could exhaust unified GPU memory)
LOCK_DIR="/tmp/ai-signal-daily.lock"
if ! mkdir "${LOCK_DIR}" 2>/dev/null; then
  OLD_PID="$(cat "${LOCK_DIR}/pid" 2>/dev/null || true)"
  if [[ -n "${OLD_PID}" ]] && kill -0 "${OLD_PID}" 2>/dev/null; then
    log "ABORT: Another daily-publish instance is already running (PID=${OLD_PID})."
    exit 0
  fi
  log "WARN: Removing stale lock from dead PID=${OLD_PID:-unknown}."
  rm -rf "${LOCK_DIR}"
  mkdir "${LOCK_DIR}"
fi
echo "$$" > "${LOCK_DIR}/pid"

CAFFEINATE_PID=""
cleanup() {
  if [[ -n "${CAFFEINATE_PID}" ]] && kill -0 "${CAFFEINATE_PID}" 2>/dev/null; then
    kill "${CAFFEINATE_PID}" 2>/dev/null || true
  fi
  rm -rf "${LOCK_DIR}"
}
trap cleanup EXIT INT TERM

# Keep Mac awake during the scheduled run without changing permanent power settings
if command -v caffeinate >/dev/null 2>&1 && [[ "${DRY_RUN}" -eq 0 ]]; then
  caffeinate -dimsu -w "$$" &
  CAFFEINATE_PID=$!
fi

# Activate Python virtualenv
if [[ ! -f "${REPO_ROOT}/.venv/bin/activate" ]]; then
  log "ERROR: Missing virtualenv at ${REPO_ROOT}/.venv"
  exit 1
fi
# shellcheck disable=SC1091
source "${REPO_ROOT}/.venv/bin/activate"

# Load local .env if present (to read LLM_BASE_URL etc.)
LLM_URL="http://127.0.0.1:18089/v1"
if [[ -f "${REPO_ROOT}/.env" ]]; then
  ENV_URL="$(grep -E '^LLM_BASE_URL=' "${REPO_ROOT}/.env" | tail -n 1 | cut -d= -f2- | tr -d '"' | tr -d "'" || true)"
  if [[ -n "${ENV_URL}" ]]; then
    LLM_URL="${ENV_URL%/}"
  fi
fi

log "============================================================"
log "Starting AI早高峰 daily pipeline for ${TARGET_DATE} (PID=$$, dry_run=${DRY_RUN})"

# 2. Pre-flight checks (config + local LLM + ffmpeg + voice reference)
ai-signal validate-config >> "${LOG_FILE}" 2>&1

MODELS_ENDPOINT="${LLM_URL}/models"
if ! curl --noproxy '*' -sf --max-time 8 "${MODELS_ENDPOINT}" >/dev/null; then
  log "ERROR: Local LLM server is unreachable at ${MODELS_ENDPOINT}. Aborting safely."
  exit 1
fi
log "✓ Local LLM healthy (${MODELS_ENDPOINT})"

if ! command -v ffmpeg >/dev/null 2>&1; then
  log "ERROR: ffmpeg not found in PATH=${PATH}"
  exit 1
fi

if [[ "${DRY_RUN}" -eq 1 ]]; then
  log "✓ Dry-run pre-flight passed (config valid, LLM reachable, ffmpeg ok, lock ok). Exiting cleanly."
  exit 0
fi

DEPLOY_FLAG=""
if [[ "${SKIP_DEPLOY}" -eq 0 ]]; then
  DEPLOY_FLAG="--deploy"
fi

# 3. Phase 1 — Daily 6-piece text curation + immediate blog publish (idempotent if already done)
DIGEST_JSON="${REPO_ROOT}/state/digests/${TARGET_DATE}.json"
if [[ -f "${DIGEST_JSON}" ]]; then
  log "Phase 1 skipped: ${DIGEST_JSON} already exists (resuming cleanly)."
else
  log "Phase 1: Running daily 6-piece curation (ai-signal run --date ${TARGET_DATE} ${DEPLOY_FLAG})..."
  # Lower CPU priority slightly so interactive desktop apps stay smooth
  nice -n 10 ai-signal run --date "${TARGET_DATE}" ${DEPLOY_FLAG} >> "${LOG_FILE}" 2>&1
  log "✓ Phase 1 complete: written edition curated and published."
fi

# Cool-down pause so local llama-server finishes flushing KV caches before MLX TTS runs
log "Cooling down 10s before Phase 2..."
sleep 10

# 4. Phase 2 — Zero-fluff 15-min podcast generation (low-RAM 3-seg isolated VoxCPM2 batches) + blog publish
if [[ "${SKIP_PODCAST}" -eq 0 ]]; then
  EP_MP3="${REPO_ROOT}/site/audio/episodes/${TARGET_DATE}.mp3"
  HAS_PODCAST="$(python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print('1' if d.get('podcast') else '0')" "${DIGEST_JSON}" 2>/dev/null || echo '0')"
  if [[ -f "${EP_MP3}" && "${HAS_PODCAST}" == "1" ]]; then
    log "Phase 2 skipped: ${EP_MP3} already produced and linked in digest."
  else
    log "Phase 2: Producing zero-fluff podcast (ai-signal podcast --date ${TARGET_DATE} ${DEPLOY_FLAG})..."
    ai-signal podcast --date "${TARGET_DATE}" ${DEPLOY_FLAG} >> "${LOG_FILE}" 2>&1
    log "✓ Phase 2 complete: podcast mastered, podcast.xml updated, and deployed."
  fi
else
  log "Phase 2 skipped via --skip-podcast."
fi

# 5. Phase 3 — Sync state/, archive/, site/ metadata & podcast.xml to GitHub
if [[ "${SKIP_GIT}" -eq 0 ]]; then
  log "Phase 3: Syncing updates to GitHub origin/main..."
  git add config/ state/ archive/ site/ assets/ >> "${LOG_FILE}" 2>&1 || true
  if git diff --cached --quiet; then
    log "No new tracked git changes to commit."
  else
    git commit -m "chore(daily): AI早高峰 ${TARGET_DATE} digest & podcast RSS" >> "${LOG_FILE}" 2>&1
    if ! git push origin main >> "${LOG_FILE}" 2>&1; then
      log "WARN: git push rejected, attempting safe pull --rebase then push..."
      git pull --rebase origin main >> "${LOG_FILE}" 2>&1
      git push origin main >> "${LOG_FILE}" 2>&1
    fi
    log "✓ Phase 3 complete: pushed to GitHub origin/main."
  fi
else
  log "Phase 3 skipped via --skip-git."
fi

# 6. Prune logs older than 30 days
find "${LOG_DIR}" -name 'daily-*.log' -type f -mtime +30 -delete 2>/dev/null || true

log "✓ All phases completed cleanly for ${TARGET_DATE}!"
