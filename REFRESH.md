# Morning refresh (run daily, ~3:45 AM America/Los_Angeles, before Harrison wakes at 4:30)

Goal: rebuild `data.json` from real sources and push it; GitHub Pages redeploys in ~1 min.
All steps are **read-only** except the final `git push` of this repo. Don't message other bots,
send email, or change any external data.

`DATE` = today in America/Los_Angeles (`TZ=America/Los_Angeles date +%F`). Harrison lives in Mission Viejo, CA;
every date in the pipeline and the app (today, day-of-plan, split weekday, spend today/week, calendar week,
stale age) is computed in America/Los_Angeles.
`PULLS` = `/workspace/life-goals-pulls/$DATE` (outside the repo; raw pulls never get committed).

## 1. Save connector pulls into `$PULLS`
Call each connector with `write_to_file: true`, then `cp` the result file to the name below.
Wrapper text around the JSON is fine; `build_data.py` extracts the first JSON object.

| File | Connector call | Feeds |
|---|---|---|
| `workout_tracker.txt` | `user-Google-drive` · `read_file_content` `{fileId: "1svCNDySK1Dq60f_Oy5ksorZ1JU8YXioIRk4WdhJlR1E"}` | `split` (today's training) |
| `workout_meta.txt` | `user-Google-drive` · `get_file_metadata` same fileId (optional) | split note (sheet last edited) |
| `finance_accounts.txt` | `user-Finance-xai` · `finance_list_accounts` `{}` | `debt_total`, `invest_total` |
| `finance_connections.txt` | `user-Finance-xai` · `finance_list_connections` `{}` | as-of dates, stale loan link |
| `finance_card_tx.txt` | `user-Finance-xai` · `finance_query_liability_transactions` `{date_from: <1st of month>, date_to: DATE, limit: 200}` | `spend_today/week/month` |
| `finance_bank_tx.txt` | `user-Finance-xai` · `finance_query_account_transactions` same range | `spend_*` |
| `calendar_events.txt` | `user-Google-calendar` · `list_events` `{calendarId: "primary", startTime: <Monday>T00:00:00<offset>, endTime: <next Monday>T00:00:00<offset>}` with the Pacific offset (`-08:00` PST Nov–Mar, `-07:00` PDT; `TZ=America/Los_Angeles date +%:z`) | `dates_week`, `enjoy_cal_today` |

If a month started less than 7 days ago, start the transaction range at that Monday instead so the
week total is complete. If `next_cursor` is not null, page and concatenate the CSV rows.

Health needs no connector: `scripts/pull_garmin.py` reads Harrison's Garmin Instinct 3 Tactical
through Garmin's official Connect Personal API. `refresh.sh` runs it. Credentials stay on the box
(never committed, never printed, never pasted into chat):

- Personal API key: `~/.config/garmin/connect-personal-api-key` (chmod 600), or `$GARMIN_PERSONAL_API_KEY`
- Bearer-token cache: `~/.config/garmin/connect-personal-api-bearer-token.json` (chmod 600)

The official `garmin_personal_api` client (installed in `/workspace/garmin/.venv`) exchanges the
API key for a bearer token, caches it, and re-exchanges automatically when less than one hour
remains. There is no OAuth refresh token and nothing to re-approve each morning. `pull_health.py`
(Google Health / `ghealth`) is retired and is not called.

### Garmin token expiry (so this does not silently break like Google Health did)

- **Bearer access tokens last 24 hours.** Garmin does not issue refresh tokens. The client
  re-posts the Personal API key to
  `https://personal.connectapi.garmin.com/personalapitoken-service/personal-api/personal-api-key/token`
  whenever the cached token has ≤1 hour left, or after a `401`. The 3:45 AM run will usually
  mint a new token on its own. `pull_garmin.py` records the new expiry (not the token) in
  `health.json` as `auth_refresh.new_expiry`.
- **The Personal API key itself expires.** When Harrison created it on Garmin Connect he chose
  30, 90, 180, or 365 days. Garmin emails about a week before it lapses. When the key expires or
  is revoked, bearer re-exchange fails and health fields show "No data yet" with an auth-failed
  note — it will not keep publishing stale Google or invented numbers. To replace the key:
  1. On Garmin Connect Web, open [Personal API Tokens](https://connect.garmin.com/app/settings/personalApiToken),
     delete the expired key if needed, and create a new one. The key is shown only once.
  2. On the box, overwrite `~/.config/garmin/connect-personal-api-key` with the new key
     (`chmod 600`), optionally delete the bearer cache, and rerun `scripts/refresh.sh`.
- Do not nag Harrison about Google Health. Only message him if the Garmin key is rejected, the
  key file is missing, or the Instinct 3 has gone several days without syncing any data.

## 2. Build, check, push
```bash
cd /workspace/life-goals-pwa && scripts/refresh.sh "$DATE"
```
This runs `pull_garmin.py` → `build_data.py` → `check_public.py` (fails if any account mask,
institution, merchant or raw balance would be published) → commits `data.json` → pushes `main`.

## 3. Verify
```bash
sleep 60; curl -s https://harrisonbloom.github.io/life-goals/data.json | python3 -c "import json,sys;d=json.load(sys.stdin);print(d['date'],d['generated'])"
```
`date` must equal `$DATE`. Optional UI check: `node /tmp/pt/test.js https://harrisonbloom.github.io/life-goals/`
(puppeteer-core script; reports JS errors, unlock, offline).

## Field map
Status: **live** = measured (UI shows `live · as of <date>`, plus a red `stale` badge when as_of is
more than 3 days old) · **config** = target/plan from a bot · **missing** = "No data yet" (never guessed).
🔒 = encrypted in `data.json.private`.

| Field | Source | Status today |
|---|---|---|
| plan, targets, checklist | `scripts/config.json` (Career Progression, Daily Goals, Personal Finance, Fitness bots, Nov 14) | config |
| split | Drive Workout tracker sheet | config |
| career_task | `config.json` career.tasks (Career Progression days 31–60 examples), rotates daily | config |
| 🔒 sleep (duration, efficiency or score, stages, bed/wake) | Garmin Connect · Instinct 3 Tactical (`dailySleep`) | missing until the watch syncs |
| 🔒 rhr, hrv | Garmin Connect · daily summary / HRV lastNightAvg | missing until the watch syncs |
| 🔒 tracker | Garmin device name plus last-sync from the daily summary when present. The Personal API has no battery endpoint. | missing until a sync appears |
| 🔒 steps, steps_7d, steps_series | Garmin Connect daily steps (14 days) | missing until the watch syncs |
| 🔒 zone2_week | Garmin activity HR zone 2 minutes when present, otherwise daily moderate intensity minutes | missing until the watch syncs |
| 🔒 calories_in, calories_in_yesterday | Not pulled. Google Health food logs were retired (and were never kept current). Garmin food logs are not imported. | missing; use the on-device quick-log |
| 🔒 protein | Same as calories in: on-device quick-log only. The app still prefers a pulled total if one is ever present, and never adds that to the quick-log. | missing; quick-log is the source |
| 🔒 calories_burned, calories_burned_yesterday | Garmin Connect daily summary `totalKilocalories` (basal + active). Missing days are not zeros. | missing until the watch syncs |
| 🔒 exercise_sessions | Garmin Connect activities this week: type, duration, date (and session kcal when present). No IDs or free-text titles. | missing until the watch syncs |
| 🔒 spend_today/week/month | Finance (Plaid): out-flows minus card payments, transfers, returned payments | live |
| 🔒 debt_total, invest_total | Finance (Plaid) balances, rounded to $100 | live (debt stale: loan link broken) |
| surplus_month | none (needs income + spend target) | missing |
| 🔒 dates_week, enjoy_cal_today | Google Calendar primary, keyword match on titles | live |
| weight, creatine, dating, enjoyment, career win | Harrison's quick-logs (on-device) | logged |
| protein (fallback) | On-device quick-log | logged |
| cert_minutes | none yet | missing |

## Privacy rules (repo is public)
- Never commit `$PULLS`, `data.private.local.json`, the passphrase (`~/.config/life-goals/passphrase`),
  or anything under `~/.config/garmin/`.
- Never print, log, or paste the Personal API key, bearer token, or passphrase.
- Only totals go into `data.json`, and only inside the encrypted `private` block.
- Body weight from Garmin is not published (only the last weigh-in date).
- To rotate the passphrase: write a new one to the passphrase file, rerun step 2, tell Harrison.

## Known fixes Harrison can make
- **Sync the Instinct 3:** Garmin Connect currently has no sleep, HR, HRV, steps, calories, or
  activities for this account (Personal API auth itself works). Wear the watch, open the Garmin
  Connect app on the phone, and wait for a sync. The next morning refresh will pick the data up
  automatically. No Google Health or Fitbit sign-in is needed.
- TD Auto loan: Plaid connection in error since Oct 3. Re-link it in Finance.
- Calories in / protein: log them with the on-device quick-log buttons. There is no calorie-in
  target in `config.json` yet, so the card shows kcal without a "/ target".
- If health fields say the Garmin key failed: create a new Personal API key on Garmin Connect
  (link above) and replace the key file on the box. Do not message about Google Health.
