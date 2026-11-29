#!/usr/bin/env python3
"""Pull Garmin Connect health data (Instinct 3 Tactical) via the Personal API.

Usage: python3 scripts/pull_garmin.py --out /workspace/life-goals-pulls/<date>/health.json [--date YYYY-MM-DD]

Read-only. Authenticates with the Personal API key at
~/.config/garmin/connect-personal-api-key (or $GARMIN_PERSONAL_API_KEY).
The official client exchanges that key for a 24-hour bearer token, cached at
~/.config/garmin/connect-personal-api-bearer-token.json, and re-exchanges it
when less than one hour remains. Never print, log, or write the key or token.

Writes the same health.json shape as the retired scripts/pull_health.py so
build_data.py can keep working. Body weight values are NOT written (privacy:
the repo is public); only the latest weigh-in date. Food names are never
stored. Calories in and protein are left empty — those used to come from
Google Health food logs, which were never kept up; use the on-device quick-log.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Los_Angeles")
VENV_SITE = Path("/workspace/garmin/.venv/lib/python3.13/site-packages")
SOURCE = "Garmin Instinct 3 Tactical"


def _ensure_lib():
    try:
        import garmin_personal_api  # noqa: F401
        return
    except ImportError:
        pass
    if VENV_SITE.is_dir():
        sys.path.insert(0, str(VENV_SITE))
        try:
            import garmin_personal_api  # noqa: F401
            return
        except ImportError:
            pass
    sys.stderr.write(
        "garmin_personal_api is not importable. Expected it in "
        f"{VENV_SITE} (the box-local Garmin venv).\n"
    )
    raise SystemExit(2)


def _iso_exp(expires_at: float) -> str:
    return dt.datetime.fromtimestamp(expires_at, TZ).isoformat(timespec="seconds")


def parse_ts(value, default_tz=TZ):
    """Accept epoch ms, epoch seconds, or ISO-8601 (with or without Z/offset)."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        n = float(value)
        if n > 1e11:
            n = n / 1000.0
        return dt.datetime.fromtimestamp(n, tz=dt.timezone.utc)
    if isinstance(value, str):
        s = value.strip()
        if s.isdigit() or (s.startswith("-") and s[1:].isdigit()):
            return parse_ts(int(s))
        try:
            n = float(s)
            if n > 1e11:
                return parse_ts(n)
        except ValueError:
            pass
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        s = s.replace(" ", "T")
        try:
            parsed = dt.datetime.fromisoformat(s)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=default_tz)
        return parsed
    return None


def as_min(seconds):
    if seconds is None:
        return None
    try:
        return round(float(seconds) / 60)
    except (TypeError, ValueError):
        return None


def first(*vals):
    for v in vals:
        if v is not None and v != "":
            return v
    return None


def unwrap_sleep(obj):
    if not isinstance(obj, dict):
        return None
    dto = obj.get("dailySleepDTO") if isinstance(obj.get("dailySleepDTO"), dict) else obj
    if not dto.get("sleepTimeSeconds") and not first(
        dto.get("sleepStartTimestampGMT"), dto.get("sleepStartTimestampLocal")
    ):
        return None
    scores = obj.get("sleepScores") or dto.get("sleepScores")
    return dto, scores


def sleep_score(scores):
    if not isinstance(scores, dict):
        return None
    overall = scores.get("overall") or scores.get("total") or scores.get("sleepScore")
    if isinstance(overall, dict) and overall.get("value") is not None:
        try:
            return int(overall["value"])
        except (TypeError, ValueError):
            return overall["value"]
    if isinstance(overall, (int, float)):
        return int(overall)
    return None


def sleep_record(dto, scores, source=SOURCE):
    start = parse_ts(first(dto.get("sleepStartTimestampGMT"), dto.get("sleepStartTimestampLocal")))
    end = parse_ts(first(dto.get("sleepEndTimestampGMT"), dto.get("sleepEndTimestampLocal")))
    if start:
        start = start.astimezone(TZ)
    if end:
        end = end.astimezone(TZ)
    asleep = as_min(dto.get("sleepTimeSeconds"))
    awake = as_min(dto.get("awakeSleepSeconds"))
    unmeas = as_min(dto.get("unmeasurableSleepSeconds")) or 0
    in_bed = None
    if start and end:
        window = (end - start).total_seconds() / 60
        if window > 0:
            in_bed = round(window)
    if in_bed is None and asleep is not None:
        in_bed = asleep + (awake or 0) + unmeas
    wake_date = (end.date().isoformat() if end else None) or (dto.get("calendarDate") or "")[:10]
    night_of = start.date().isoformat() if start else ""
    if not night_of and wake_date:
        try:
            night_of = (dt.date.fromisoformat(wake_date) - dt.timedelta(days=1)).isoformat()
        except ValueError:
            night_of = wake_date
    rec = {
        "night_of": night_of,
        "wake_date": wake_date,
        "bedtime": start.isoformat(timespec="seconds") if start else "",
        "wake": end.isoformat(timespec="seconds") if end else "",
        "asleep_min": asleep,
        "awake_min": awake,
        "in_bed_min": in_bed,
        "stages_min": {
            "deep": as_min(dto.get("deepSleepSeconds")) or 0,
            "rem": as_min(dto.get("remSleepSeconds")) or 0,
            "light": as_min(dto.get("lightSleepSeconds")) or 0,
            "awake": awake or 0,
        },
        "source": source,
    }
    score = sleep_score(scores)
    if score is not None:
        rec["score"] = score
    return rec


def iter_list(obj, *keys):
    if obj is None:
        return []
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    if isinstance(obj, dict):
        for k in keys:
            v = obj.get(k)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
        # single row
        if obj:
            return [obj]
    return []


def item_date(row):
    for k in ("calendarDate", "date", "day", "startDate"):
        v = row.get(k)
        if v:
            return str(v)[:10]
    for k in ("startTimeLocal", "startTimeGMT", "timestamp", "gmtTimestamp", "calendarDateTime"):
        ts = parse_ts(row.get(k))
        if ts:
            return ts.astimezone(TZ).date().isoformat()
    return None


def item_steps(row):
    for k in ("totalSteps", "steps", "stepCount", "countSum"):
        if row.get(k) is not None:
            try:
                return int(float(row[k]))
            except (TypeError, ValueError):
                continue
    return None


def item_kcal(row):
    for k in ("totalKilocalories", "totalCalories", "calories", "kcalSum", "bmrKilocalories"):
        # prefer total (basal+active) when present; handled by call order in calories_from
        pass
    for k in ("totalKilocalories", "totalCalories", "calories", "kcalSum"):
        if row.get(k) is not None:
            try:
                return round(float(row[k]))
            except (TypeError, ValueError):
                continue
    return None


def item_rhr(row):
    for k in ("restingHeartRate", "restingHR", "rhr"):
        if row.get(k) is not None:
            try:
                return int(float(row[k]))
            except (TypeError, ValueError):
                continue
    return None


def item_moderate_min(row):
    for k in ("moderateIntensityMinutes", "moderateMinutes"):
        if row.get(k) is not None:
            try:
                return int(float(row[k]))
            except (TypeError, ValueError):
                continue
    return None


def activity_type(row):
    t = row.get("activityType")
    key = ""
    if isinstance(t, dict):
        key = t.get("typeKey") or t.get("type") or ""
    elif isinstance(t, str):
        key = t
    if not key:
        key = row.get("activityTypeKey") or ""
    if not key:
        return "Workout"
    return str(key).replace("_", " ").replace("-", " ").title()


def activity_start(row):
    return parse_ts(first(row.get("startTimeLocal"), row.get("startTimeGMT"), row.get("startTime")))


def activity_duration_min(row):
    for k in ("duration", "elapsedDuration", "movingDuration", "activeDuration"):
        v = row.get(k)
        if v is None:
            continue
        try:
            n = float(v)
        except (TypeError, ValueError):
            continue
        # Garmin activity-list duration is seconds.
        return round(n / 60)
    return None


def activity_kcal(row):
    for k in ("calories", "activeCalories", "kcal"):
        if row.get(k) is not None:
            try:
                return round(float(row[k]))
            except (TypeError, ValueError):
                continue
    return None


def activity_zone2_min(row):
    """HR zone 2 time. Garmin hrTimeInZone_N values are seconds."""
    for k in ("hrTimeInZone_2", "hrTimeInZone2", "timeInHeartRateZone2"):
        if row.get(k) is not None:
            try:
                return round(float(row[k]) / 60)
            except (TypeError, ValueError):
                continue
    return item_moderate_min(row)


def weight_latest_date(obj):
    """Return only the most recent weigh-in date. Never persist a weight value."""
    rows = iter_list(obj, "dateWeightList", "weightData", "weightList", "data", "dateWeights")
    dates = []
    for row in rows:
        d = item_date(row)
        if not d:
            for k in ("date", "calendarDate", "gmtTimestamp", "timestamp", "sampleDate"):
                ts = parse_ts(row.get(k)) if k not in ("date", "calendarDate", "sampleDate") else None
                if ts:
                    d = ts.astimezone(TZ).date().isoformat()
                    break
                if row.get(k) and k in ("date", "calendarDate", "sampleDate"):
                    d = str(row[k])[:10]
                    break
        if d:
            dates.append(d)
    return max(dates) if dates else None


def latest_hrv(obj):
    rows = iter_list(obj, "hrvSummaries", "entries", "data")
    best = None
    for row in rows:
        summary = row.get("hrvSummary") if isinstance(row.get("hrvSummary"), dict) else row
        ms = first(summary.get("lastNightAvg"), summary.get("weeklyAvg"), summary.get("hrvValue"))
        d = item_date(summary) or item_date(row)
        if ms is None or not d:
            continue
        try:
            ms = float(ms)
        except (TypeError, ValueError):
            continue
        if best is None or d > best[0]:
            best = (d, ms)
    return best


def call(label, fn, errors):
    try:
        return fn()
    except Exception as e:
        # Never include response bodies in case they echo auth material.
        from garmin_personal_api.errors import HttpError
        if isinstance(e, HttpError) and e.status_code == 401:
            raise
        if isinstance(e, HttpError):
            msg = f"{e.method} {e.status_code}"
        else:
            msg = f"{type(e).__name__}"
        print(f"WARN: {label}: {msg}", file=sys.stderr)
        errors.append({"call": label, "error": msg})
        return None


def main():
    _ensure_lib()
    from garmin_personal_api import (
        GarminPersonalApiClient,
        PersonalApiAuthenticator,
        resolve_api_key,
    )
    from garmin_personal_api.errors import GarminPersonalApiError, HttpError

    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--date", default=dt.datetime.now(TZ).date().isoformat())
    a = ap.parse_args()
    today = dt.date.fromisoformat(a.date)
    yesterday = today - dt.timedelta(days=1)
    week_start = today - dt.timedelta(days=today.weekday())
    from_14 = today - dt.timedelta(days=13)
    from_sleep = today - dt.timedelta(days=7)
    errors = []

    out = {
        "pulled_at": dt.datetime.now(TZ).isoformat(timespec="seconds"),
        "date": a.date,
        "auth_refresh": {"ok": False},
        "auth_ok": False,
        "source": SOURCE,
    }

    try:
        api_key = resolve_api_key()
    except Exception as e:
        out["auth_refresh"] = {"ok": False, "error": type(e).__name__}
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(out, indent=2) + "\n")
        print("Garmin Personal API key not found; wrote auth_ok=false", file=sys.stderr)
        return 2

    def obtain(auth, force=False):
        token = auth.obtain_token(api_key, force_refresh=force)
        return token, {
            "ok": True,
            "new_expiry": _iso_exp(token.expires_at),
            "forced": force,
        }

    try:
        with PersonalApiAuthenticator() as auth:
            token, refresh_info = obtain(auth, force=False)
            refresh_info["status"] = "cached_or_issued"
            out["auth_refresh"] = refresh_info
            out["auth_ok"] = True

            def run_client(client):
                sleep_obj = None
                # Prefer the most recent night with actual sleep, looking back a week.
                summaries = call(
                    "sleep-summaries",
                    lambda: client.get_daily_sleep_summaries(from_sleep, today),
                    errors,
                )
                candidate_dates = []
                for row in iter_list(summaries, "dailySleepSummaries", "data"):
                    if row.get("sleepTimeSeconds") or first(
                        row.get("sleepStartTimestampGMT"), row.get("sleepStartTimestampLocal")
                    ):
                        d = item_date(row)
                        if d:
                            candidate_dates.append(d)
                # Always try today and yesterday (Garmin keys sleep by wake date).
                for d in (a.date, yesterday.isoformat()):
                    if d not in candidate_dates:
                        candidate_dates.append(d)
                candidate_dates = sorted(set(candidate_dates), reverse=True)
                best = None
                for d in candidate_dates:
                    raw = call(f"sleep-{d}", lambda d=d: client.get_daily_sleep(d), errors)
                    parsed = unwrap_sleep(raw)
                    if not parsed:
                        continue
                    rec = sleep_record(*parsed)
                    if rec.get("asleep_min") or rec.get("bedtime"):
                        if best is None or rec.get("wake_date", "") > best.get("wake_date", ""):
                            best = rec
                if best:
                    out["sleep"] = best

                summaries = call(
                    "daily-summaries",
                    lambda: client.get_daily_summaries(from_14, today),
                    errors,
                )
                days = {
                    item_date(row): row
                    for row in iter_list(summaries, "data")
                    if item_date(row)
                }

                steps_raw = call(
                    "steps",
                    lambda: client.get_daily_steps(from_14, today),
                    errors,
                )
                steps_map = {}
                for row in iter_list(steps_raw, "data"):
                    d = item_date(row)
                    s = item_steps(row)
                    if d and s is not None:
                        steps_map[d] = s
                for d, row in days.items():
                    if d not in steps_map:
                        s = item_steps(row)
                        if s is not None:
                            steps_map[d] = s
                out["steps_daily"] = [
                    {"date": d, "steps": steps_map[d]} for d in sorted(steps_map)
                ]

                # RHR: latest non-null from daily summaries, then daily heart-rate fallback.
                rhr = None
                for d in sorted(days, reverse=True):
                    bpm = item_rhr(days[d])
                    if bpm is not None:
                        rhr = {"date": d, "bpm": bpm, "source": SOURCE}
                        break
                if rhr is None:
                    for offset in range(0, 8):
                        d = (today - dt.timedelta(days=offset)).isoformat()
                        hr = call(
                            f"heart-rate-{d}",
                            lambda d=d: client.get_daily_heart_rate(d),
                            errors,
                        )
                        if isinstance(hr, dict):
                            bpm = item_rhr(hr)
                            if bpm is not None:
                                rhr = {
                                    "date": item_date(hr) or d,
                                    "bpm": bpm,
                                    "source": SOURCE,
                                }
                                break
                if rhr:
                    out["rhr"] = rhr

                hrv_raw = call(
                    "hrv-summaries",
                    lambda: client.get_daily_hrv_summaries(from_14, today),
                    errors,
                )
                hrv = latest_hrv(hrv_raw)
                if hrv is None:
                    for offset in range(0, 4):
                        d = (today - dt.timedelta(days=offset)).isoformat()
                        one = call(f"hrv-{d}", lambda d=d: client.get_daily_hrv(d), errors)
                        hrv = latest_hrv(one)
                        if hrv:
                            break
                if hrv:
                    out["hrv"] = {"date": hrv[0], "ms": hrv[1], "source": SOURCE}

                def burned_day(date):
                    row = days.get(date)
                    if not row:
                        return None
                    kcal = item_kcal(row)
                    if kcal is None:
                        return None
                    return {"date": date, "kcal": kcal}

                out["calories_burned"] = {
                    "today": burned_day(a.date),
                    "yesterday": burned_day(yesterday.isoformat()),
                }

                # Nutrition left empty on purpose (quick-log only).
                out["nutrition"] = {
                    "today": None,
                    "yesterday": None,
                    "last_date": None,
                }

                lookback_start = today - dt.timedelta(days=60)
                acts = call(
                    "activities",
                    lambda: client.search_activities(
                        start=0,
                        limit=50,
                        start_date=lookback_start,
                        end_date=today,
                    ),
                    errors,
                ) or []
                if not isinstance(acts, list):
                    acts = iter_list(acts, "activities", "data")

                week_sessions = []
                last_ex = None
                zone2_from_acts = 0
                have_zone2 = False
                for row in acts:
                    start = activity_start(row)
                    start_d = start.astimezone(TZ).date().isoformat() if start else item_date(row)
                    if start_d and (last_ex is None or start_d > last_ex):
                        last_ex = start_d
                    if not start_d or start_d < week_start.isoformat() or start_d > a.date:
                        continue
                    z2 = activity_zone2_min(row)
                    if z2 is not None:
                        zone2_from_acts += z2
                        have_zone2 = True
                    week_sessions.append({
                        "date": start_d,
                        "type": activity_type(row),
                        "duration_min": activity_duration_min(row),
                        "kcal": activity_kcal(row),
                    })
                week_sessions.sort(key=lambda x: x["date"])
                moderate = 0
                have_moderate = False
                for d, row in days.items():
                    if week_start.isoformat() <= d <= a.date:
                        m = item_moderate_min(row)
                        if m is not None:
                            moderate += m
                            have_moderate = True
                zone_min = zone2_from_acts if have_zone2 else (moderate if have_moderate else 0)
                out["exercise_week"] = {
                    "week_start": week_start.isoformat(),
                    "sessions": len(week_sessions),
                    "moderate_zone_min": zone_min,
                    "zone2_from": (
                        "activity_hr_zone_2" if have_zone2
                        else ("daily_moderate_intensity" if have_moderate else None)
                    ),
                    "has_intensity": have_zone2 or have_moderate,
                }
                out["exercise_sessions"] = {
                    "week_start": week_start.isoformat(),
                    "sessions": week_sessions,
                    "last_date": last_ex,
                }

                # Weight: date only. A long range is fine; fall back to 90 days on error.
                w = call(
                    "weight",
                    lambda: client.get_weight_measurements(dt.date(2025, 1, 1), today),
                    errors,
                )
                latest = weight_latest_date(w) if w is not None else None
                if latest is None and w is None:
                    w = call(
                        "weight-90d",
                        lambda: client.get_weight_measurements(today - dt.timedelta(days=90), today),
                        errors,
                    )
                    latest = weight_latest_date(w) if w is not None else None
                if latest:
                    out["weight_latest_date"] = latest

                # Personal API has no device/battery endpoint. Use last sync from
                # daily summaries when present, so the UI can flag a stale watch.
                last_sync = None
                for d in sorted(days, reverse=True):
                    row = days[d]
                    ts = parse_ts(first(
                        row.get("lastSyncTimestampGMT"),
                        row.get("lastSyncTime"),
                        row.get("wellnessEndTimeGmt"),
                    ))
                    if ts:
                        last_sync = ts.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
                        break
                if last_sync or days or out.get("sleep") or out.get("steps_daily"):
                    out["devices"] = [{
                        "device": SOURCE,
                        "battery": None,
                        "battery_status": None,
                        "last_sync": last_sync,
                    }]

            with GarminPersonalApiClient(token.access_token) as client:
                try:
                    run_client(client)
                except HttpError as e:
                    if e.status_code == 401:
                        token, refresh_info = obtain(auth, force=True)
                        refresh_info["status"] = "reissued_after_401"
                        out["auth_refresh"] = refresh_info
                        client.update_bearer_token(token.access_token)
                        run_client(client)
                    else:
                        raise
    except HttpError as e:
        out["auth_ok"] = False
        out["auth_refresh"] = {"ok": False, "error": f"HTTP {e.status_code}"}
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(out, indent=2) + "\n")
        print(f"Garmin auth/API HTTP {e.status_code}; wrote auth_ok=false", file=sys.stderr)
        return 2
    except GarminPersonalApiError as e:
        out["auth_ok"] = False
        out["auth_refresh"] = {"ok": False, "error": type(e).__name__}
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(out, indent=2) + "\n")
        print("Garmin Personal API error; wrote auth_ok=false", file=sys.stderr)
        return 2

    if errors:
        out["pull_warnings"] = errors

    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, indent=2) + "\n")
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
