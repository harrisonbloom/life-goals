#!/usr/bin/env bash
# Morning refresh: pull Garmin Connect health data, build data.json from today's
# pulls, check, commit, push.
# Connector pulls (Drive, Finance, Calendar) must already be saved in $PULLS — see REFRESH.md.
set -euo pipefail
cd "$(dirname "$0")/.."
DATE="${1:-$(TZ=America/Los_Angeles date +%F)}"
PULLS="/workspace/life-goals-pulls/$DATE"
mkdir -p "$PULLS"
# Official Garmin client lives in the box-local venv; pull_garmin.py also adds this to sys.path.
# A box replacement wipes dot-folders like .venv under /workspace, so recreate the client if missing.
if [ ! -d /workspace/garmin/.venv/lib/python3.13/site-packages/garmin_personal_api ]; then
  python3 -m venv /workspace/garmin/.venv && /workspace/garmin/.venv/bin/python -m pip install -q garmin-connect-personal-api-python \
    || echo "WARN: could not reinstall garmin-connect-personal-api-python"
fi
export PYTHONPATH="/workspace/garmin/.venv/lib/python3.13/site-packages${PYTHONPATH:+:$PYTHONPATH}"
if python3 scripts/pull_garmin.py --out "$PULLS/health.json" --date "$DATE"; then
  :
else
  echo "WARN: Garmin pull failed; health fields will be 'No data yet' (not a Google Health error)"
fi
for f in workout_tracker.txt finance_accounts.txt finance_connections.txt finance_card_tx.txt finance_bank_tx.txt calendar_events.txt; do
  [ -s "$PULLS/$f" ] || echo "WARN: missing $PULLS/$f (its fields will show 'No data yet')"
done
python3 scripts/build_data.py --pulls "$PULLS" --date "$DATE"
python3 scripts/check_public.py --pulls "$PULLS"
git add data.json
if git diff --cached --quiet; then echo "data.json unchanged"; exit 0; fi
git commit -q -m "data: morning refresh $DATE"
git push -q origin main
echo "pushed $(git rev-parse --short HEAD)"
