#!/bin/zsh
# Refuse to push during a deploy blackout.
#
# Deploy blackouts are 06:30-08:30 ET, morning and evening: a push triggers a
# Render deploy, a deploy restarts the single web worker, and a restart during
# the digest send window can cost real customers their digest.
#
# This exists because a note reminding me to check the clock failed twice.
# 2026-07-17 a push went out at 20:07 ET. 2026-07-26 another went out at 07:54
# ET, four minutes after I printed the time in the same command that pushed.
# Printing the time is not a gate. This is a gate: it exits non-zero and the
# push never runs.
#
#   ./scripts/safe_push.sh                  # push HEAD to main
#   FORCE_BLACKOUT_PUSH=1 ./scripts/safe_push.sh   # deliberate override
#
# The override exists for a genuine emergency (shipping a fix FOR a broken
# send). It prints loudly so it can never be mistaken for the normal path.
set -u

H=$(TZ=America/New_York date +%H%M)
NOW=$(TZ=America/New_York date '+%A %H:%M ET')

in_blackout() {
  # 0630-0830 and 1830-2030 ET
  { [ "$1" -ge 630 ]  && [ "$1" -lt 830 ]; } && return 0
  { [ "$1" -ge 1830 ] && [ "$1" -lt 2030 ]; } && return 0
  return 1
}

if in_blackout "$H"; then
  if [ "${FORCE_BLACKOUT_PUSH:-0}" = "1" ]; then
    echo "!! BLACKOUT OVERRIDE: pushing at $NOW anyway (FORCE_BLACKOUT_PUSH=1)."
    echo "!! Confirm digest_jobs shows no run in progress before you do this."
  else
    echo "BLOCKED: $NOW is inside a deploy blackout (06:30-08:30 ET, AM and PM)."
    echo "A push deploys, a deploy restarts the worker, and a restart during the"
    echo "send window can cost customers their digest."
    echo
    echo "Wait for the window to close, or, for a genuine emergency:"
    echo "  FORCE_BLACKOUT_PUSH=1 $0"
    exit 1
  fi
fi

echo "Clock check passed ($NOW). Pushing HEAD to main."
exec git push origin HEAD:main
