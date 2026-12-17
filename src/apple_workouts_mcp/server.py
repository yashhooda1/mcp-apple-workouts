"""apple-workouts-mcp server — the Apple Watch counterpart to mcp-garmin.

Tools (least-privilege):
  read   — list_activities, assess_fitness, list_scheduled, sync_status,
           calendar_subscription,
           preview_workout, list_marathons, pick_random_marathon,\n           list_texas_races, build_meal_grocery_plan
  write  — create_workout, create_strength_workout, unschedule_workout,
           clear_scheduled
  plan   — create_training_plan, create_marathon_plan, create_road_race_plan,\n           create_hs_track_plan

Writes go to the workout feed (see feed.py), never to a cloud account. HoodaRun
on the iPhone turns the feed into WorkoutKit workouts and schedules them onto
the Watch. Strava is read-only and optional.

On a hosted server with accounts (accounts.py) every tool acts on the feed of
whoever signed in to the connector making the call; `store()` resolves that
from the request. Strava belongs to the server owner only.

Every plan-building tool schedules two strength/core sessions a week and
returns nutrition and recovery guidance alongside the schedule.
"""
from __future__ import annotations

import os
from typing import Optional

from mcp.server.fastmcp import FastMCP
from pydantic import ValidationError

from . import completed, reschedule, review
from . import profile as runner_profile
from .apple import compile_any, parse_spec, step_count
from .feed import FeedStore
from .fitness import summarize_fitness
from .plans import TrainingPlan, feed_item, preview_plan, push_plan
from .strength import StrengthSpec
from .workouts import WorkoutSpec


def _transport_security():
    """Host-header policy for the HTTP transports.

    FastMCP defaults to DNS-rebinding protection that only accepts
    `Host: localhost/127.0.0.1`, which is right for a server on a laptop and
    answers every request to a hosted one (`<app>.up.railway.app`) with
    `421 Invalid Host header` — before the bearer/OAuth gate's caller ever
    reaches a tool. A deployed server sits behind that gate and a TLS proxy,
    so the check is switched off there. Local stdio/loopback use keeps the
    SDK default.
    """
    if os.environ.get("TRANSPORT", "stdio") not in ("sse", "streamable-http"):
        return None
    loopback = os.environ.get("HOST", "0.0.0.0") in ("127.0.0.1", "localhost", "::1")
    if loopback and not os.environ.get("PUBLIC_BASE_URL"):
        return None
    try:
        from mcp.server.transport_security import TransportSecuritySettings
    except ImportError:   # SDK older than the host check
        return None
    return TransportSecuritySettings(enable_dns_rebinding_protection=False)


_security = _transport_security()
mcp = FastMCP("apple-workouts-mcp",
              **({"transport_security": _security} if _security else {}))


def _request_scope() -> dict:
    """ASGI scope of the HTTP request behind the current tool call ({} on stdio).

    The streamable-HTTP transport hands each message its own request, so this
    is the caller of *this* call even when a session outlives one request.
    """
    try:
        request = mcp.get_context().request_context.request
    except (LookupError, ValueError, AttributeError):
        return {}
    return getattr(request, "scope", None) or {}


def store() -> FeedStore:
    """The caller's feed: their own on a server with accounts, else the default."""
    from .http_auth import SCOPE_STORE

    return _request_scope().get(SCOPE_STORE) or FeedStore()


def _identity():
    from .http_auth import SCOPE_IDENTITY

    return _request_scope().get(SCOPE_IDENTITY)


def _require_owner_strava() -> None:
    """Strava is one account — the owner's. Never show it to anyone else."""
    who = _identity()
    if who is not None and not who.is_owner:
        raise ValueError(
            "Strava history is connected for the server owner only. Tell me your "
            "current weekly mileage (current_weekly_miles) and a recent race time "
            "instead.")


def _summary(w: dict) -> dict:
    return reschedule.brief(w)   # includes planned_date when the workout was moved


# --------------------------------------------------------------------------- #
# read
# --------------------------------------------------------------------------- #
@mcp.tool()
def list_activities(days: int = 30, limit: int = 30) -> list:
    """Recent activities from Strava (read-only): id, name, type, start, distance, HR."""
    from .strava import list_activities as strava_list

    _require_owner_strava()
    return strava_list(days=days, limit=limit)


MIN_WATCH_RUNS = 3   # fewer than this in the window isn't a training history


def _watch_runs(weeks: int) -> list:
    return [r for r in completed.recent(store(), weeks * 7 + 7) if r["type"] == "Run"]


def _snapshot(weeks: int = 8):
    """Recent training, from the runner's own watch when HoodaRun reports it,
    otherwise from Strava (which only the server owner has)."""
    snap, _ = _snapshot_with_source(weeks)
    return snap


def _snapshot_with_source(weeks: int = 8):
    runs = _watch_runs(weeks)
    if len(runs) >= MIN_WATCH_RUNS:
        return summarize_fitness(runs, weeks=weeks), "watch"
    who = _identity()
    if who is not None and not who.is_owner:
        raise ValueError(
            "There's no training history for this account yet. Turn on \"Share "
            "completed workouts\" in HoodaRun › Claude plans and sync, or tell me your "
            "current weekly mileage (current_weekly_miles) and a recent race time. "
            "Strava is connected for the server owner only.")
    from .strava import StravaNotConfigured
    from .strava import list_activities as strava_list

    try:
        rows = strava_list(days=weeks * 7 + 7, limit=400)
    except StravaNotConfigured:
        raise ValueError(
            "There isn't enough training history to read yet: HoodaRun has reported "
            f"{len(runs)} run(s) in this window and Strava isn't connected. Turn on "
            "\"Share completed workouts\" in HoodaRun › Claude plans and sync, or pass "
            "current_weekly_miles.")
    return summarize_fitness(rows, weeks=weeks), "strava"


def _measured_weekly_miles() -> Optional[float]:
    """Average weekly running miles over the last 4 weeks, when the watch has
    reported enough to trust (runs in at least 3 of them)."""
    runs = _watch_runs(4)
    if len(runs) < MIN_WATCH_RUNS:
        return None
    snap = summarize_fitness(runs, weeks=4)
    if sum(1 for m in snap.weekly_miles if m > 0) < 3:
        return None
    return round(snap.avg_weekly_miles, 1)


@mcp.tool()
def assess_fitness(goal_time: Optional[str] = None, race_date: Optional[str] = None,
                   weeks_of_history: int = 8,
                   current_weekly_miles: Optional[float] = None) -> dict:
    """Read-only: summarise recent training and size the gap to a marathon goal.

    Uses the runner's own completed workouts when HoodaRun reports them (see
    list_completed), otherwise the server owner's Strava. `source` says which.

    With `goal_time` ('3:15:00') and `race_date` ('2027-04-19') also returns what
    the goal asks for, what a safe ramp reaches, and — when those disagree — the
    goal this runway does support.
    """
    from .fitness import assess_gap

    snap, source = _snapshot_with_source(weeks_of_history)
    out = {"source": source, "fitness": snap.as_dict()}
    if goal_time and race_date:
        out["assessment"] = assess_gap(
            snap, goal_time, race_date, current_weekly_miles=current_weekly_miles
        ).as_dict()
    return out


@mcp.tool()
def list_scheduled(start_date: Optional[str] = None,
                   end_date: Optional[str] = None) -> dict:
    """Workouts in the feed (optionally within [start_date, end_date]), each marked
    with whether HoodaRun has confirmed it's scheduled on the Watch."""
    s = store()
    status = s.status() or {}
    on_watch = {x.get("id"): x for x in status.get("scheduled", [])}
    rows = []
    for w in s.between(start_date, end_date):
        row = _summary(w)
        hit = on_watch.get(w["id"])
        row["on_watch"] = bool(hit and hit.get("rev") == w["rev"])
        rows.append(row)
    return {"feed": str(s.feed_path), "count": len(rows), "workouts": rows,
            "last_app_sync": status.get("synced_at")}


@mcp.tool()
def list_completed(days: int = 14) -> dict:
    """Workouts the runner actually did in the last `days`, as HoodaRun read
    them from Health: date, type, miles, minutes, pace, heart rate.

    Empty until the runner turns on "Share completed workouts" in HoodaRun ›
    Claude plans and the app syncs. For how a week compared with the plan, use
    review_week.
    """
    if not 1 <= days <= 400:
        raise ValueError("days must be between 1 and 400")
    s = store()
    rows = completed.recent(s, days)
    out = {"days": days, "count": len(rows),
           "workouts": [completed.view(r) for r in reversed(rows)]}
    if not completed.load(s):
        out["note"] = ("HoodaRun hasn't reported any completed workouts. In the app: "
                       "Claude plans › Share completed workouts, then sync.")
    return out


@mcp.tool()
def sync_status() -> dict:
    """What HoodaRun last reported: when it synced, what's on the Watch, what's
    waiting for a free slot (WorkoutKit caps scheduled workouts), and errors."""
    s = store()
    status = s.status()
    if status is None:
        return {"feed": str(s.feed_path), "status": None,
                "note": "HoodaRun hasn't synced yet — open the app on the iPhone."}
    return {"feed": str(s.feed_path), **status}


@mcp.tool()
def calendar_subscription() -> dict:
    """How to see published workouts in Apple Calendar: the webcal:// URL to
    subscribe to (remote server with CALENDAR_TOKEN set), or the iPhone option
    (HoodaRun writes events to a "HoodaRun" calendar when it syncs)."""
    who = _identity()
    base = os.environ.get("PUBLIC_BASE_URL")
    token = who.calendar_token if who is not None else os.environ.get("CALENDAR_TOKEN")
    iphone = ("On the iPhone, turn on HoodaRun › Claude plans › Add to Apple Calendar to "
              "get editable events in a 'HoodaRun' calendar each time it syncs. Use one "
              "option or the other, not both, to avoid duplicate events.")
    if not (base and token):
        return {"subscription_url": None, "iphone": iphone,
                "note": "Set PUBLIC_BASE_URL and CALENDAR_TOKEN on the remote server to "
                        "enable a subscribable calendar feed."}
    https = f"{base.rstrip('/')}/calendar/{token}.ics"
    return {"subscription_url": "webcal://" + https.split("://", 1)[1], "https_url": https,
            "how": "Calendar on Mac: File › New Calendar Subscription. iPhone: Settings › "
                   "Apps › Calendar › Calendar Accounts › Add Account › Other › "
                   "Add Subscribed Calendar.",
            "note": "Read-only. Treat the URL like a password; rotate CALENDAR_TOKEN if "
                    "it leaks. Apple refreshes subscriptions periodically, not instantly.",
            "iphone": iphone}


@mcp.tool()
def preview_workout(spec: dict) -> dict:
    """Compile a workout or strength spec and return the exact WorkoutKit-shaped
    JSON HoodaRun would receive, without publishing anything."""
    parsed = parse_spec(spec)
    w = compile_any(parsed)
    return {"name": parsed.name, "steps": step_count(w), "workout": w}


# --------------------------------------------------------------------------- #
# write
# --------------------------------------------------------------------------- #
def _publish_one(spec, schedule_date: str, time: Optional[str]) -> dict:
    s = store()
    if time is None:   # fall back to the runner's usual time for this kind of session
        saved = runner_profile.load(s)
        strength = isinstance(spec, StrengthSpec)
        time = (saved.strength_time if strength else None) or saved.workout_time
    item = feed_item(schedule_date, spec, time=time)
    stored = s.upsert([item])[0]
    return {**_summary(stored), "published": True,
            "note": "HoodaRun schedules it on the Watch at its next sync."}


@mcp.tool()
def create_workout(spec: WorkoutSpec, schedule_date: str,
                   time: Optional[str] = None) -> dict:
    """Create a structured workout and schedule it for a date.

    schedule_date is 'YYYY-MM-DD'; time is optional 24h 'HH:MM'. The same name on
    the same date overwrites instead of duplicating. Targets: 'hr:2' (HR zone),
    'pace:6:35-6:55' (min/mi window, running/walking/hiking) or 'speed:17-19'
    (mph window, cycling); durations '15:00', '1mi', '400m', '100yd', 'open'.
    spec.activity defaults to 'running'; HoodaRun also schedules walking, hiking,
    cycling, swimming (location 'pool' or 'open_water'), elliptical,
    cross_training, stair_climbing and rowing. Set spec.location='indoor' for
    treadmill runs and trainer rides. Use create_strength_workout for strength.
    """
    return _publish_one(spec, schedule_date, time)


@mcp.tool()
def create_strength_workout(spec: StrengthSpec, schedule_date: str,
                            time: Optional[str] = None) -> dict:
    """Create a guided strength/core workout and schedule it for a date.

    Each exercise takes `reps` (an open set you end with the Action button) or
    `hold` ('45s', timed), plus sets and rest_s. Each set shows on the Watch by
    name, e.g. 'Romanian Deadlift · 8 reps', with a timed rest between sets.
    """
    return _publish_one(spec, schedule_date, time)


@mcp.tool()
def unschedule_workout(workout_id: str) -> dict:
    """Remove one workout from the feed by id; HoodaRun removes it from the Watch
    at its next sync."""
    gone = store().remove([workout_id])
    return {"removed": [_summary(w) for w in gone], "found": bool(gone)}


@mcp.tool()
def move_workout(workout_id: str, new_date: str, time: Optional[str] = None) -> dict:
    """Move one scheduled workout to another day ("move Tuesday's intervals to
    Thursday"). Get the id from list_scheduled.

    new_date is YYYY-MM-DD; time ('HH:MM', 24h) optionally changes the start
    time too. The workout keeps its id, so its Apple Calendar event moves
    rather than being duplicated and the Watch is updated at HoodaRun's next
    sync. The move sticks if the plan is published again. The reply lists
    anything else already on that day.
    """
    return reschedule.move(store(), workout_id, new_date, time)


@mcp.tool()
def swap_workouts(first_workout_id: str, second_workout_id: str) -> dict:
    """Trade the days of two scheduled workouts ("swap my long run and
    Saturday's easy run"). Ids come from list_scheduled."""
    return reschedule.swap(store(), first_workout_id, second_workout_id)


@mcp.tool()
def shift_plan(days: int, start_date: Optional[str] = None, end_date: Optional[str] = None,
               plan: Optional[str] = None, move_race: bool = False,
               dry_run: bool = True) -> dict:
    """Slide a stretch of the schedule later (days > 0) or earlier (days < 0).

    Moves every workout dated start_date (default today) through end_date
    (default: everything after). `plan` limits it to plans whose name contains
    that text. Defaults to dry_run=True; call again with dry_run=False to commit.

    Race-day sessions stay where they are unless move_race=True. Read the
    reply before committing: `now_on_or_after_race_day` lists sessions that
    would overrun a race that didn't move, and `doubled_days` lists days left
    with two runs.

    Which tool for what:
      * the race was postponed, or training starts a week late with the race
        moving too -> shift_plan(days=7, move_race=True)
      * a few days of travel -> shift_plan over just that stretch with
        end_date, or move_workout for single sessions
      * time off (illness, injury) before a race that has NOT moved -> don't
        shift: clear_scheduled the missed days and keep the rest, so the
        taper still lands before race day.
    """
    return reschedule.shift(store(), days, start_date, end_date, plan, move_race, dry_run)


@mcp.tool()
def review_week(week_of: Optional[str] = None) -> dict:
    """How the week went: planned sessions against what the runner actually did.

    Covers the Monday-Sunday week containing `week_of` (YYYY-MM-DD; default
    this week — for "how did last week go" pass any date in last week). Each
    planned session is done, cut short (under 80% of its distance), missed,
    or upcoming, with the real miles, pace and heart rate beside it; runs that
    weren't in the plan are listed as unplanned. `reading` gives a cautious
    verdict and, when the week fell well short, a suggested adjust_plan call.

    Needs completed workouts from HoodaRun (see list_completed). It knows a
    workout happened and how far it went, not whether the reps were on pace —
    ask the runner how the hard sessions felt.
    """
    return review.review_week(store(), week_of)


@mcp.tool()
def adjust_plan(action: str, start_date: Optional[str] = None, days: Optional[int] = None,
                plan: Optional[str] = None, factor: Optional[float] = None,
                seconds_per_mile: Optional[int] = None, dry_run: bool = True) -> dict:
    """Change upcoming sessions because of how training is actually going.

    action:
      * 'ease'   — coming back from illness, time off or a rough week. Quality
        sessions become easy runs and every run is shortened by `factor`
        (default 0.8; 0.4-1.0). Default window: the next 7 days.
      * 'scale'  — more or less volume: easy and long runs are multiplied by
        `factor` (0.5-1.15); workouts keep their structure.
      * 'repace' — quality-session pace targets move by `seconds_per_mile`
        (positive = slower, up to +60; negative = faster, down to -20), e.g.
        after a race shows the paces are off. Default window: the rest of the
        plan.

    Starts at start_date (default today) and covers `days`. `plan` limits it
    to plans whose name contains that text. dry_run=True (the default) shows
    exactly what would change; call again with dry_run=False to commit.

    Sessions keep their id, so calendar events and Watch workouts update in
    place. Strength and race day are never changed. Publishing the plan again
    restores the generated sessions. Missed runs are not made up: to come back
    from a gap, ease the next week rather than cramming.
    """
    return review.adjust(store(), action, start_date, days, plan, factor,
                         seconds_per_mile, dry_run)


@mcp.tool()
def clear_scheduled(start_date: str, end_date: str, dry_run: bool = True) -> dict:
    """Remove every feed workout in [start_date, end_date] inclusive.

    Destructive. Defaults to dry_run=True — call again with dry_run=False to commit.
    Only touches workouts this server published; workouts made in HoodaRun's own
    builder are never removed.
    """
    s = store()
    hits = s.between(start_date, end_date)
    if dry_run or not hits:
        return {"range": [start_date, end_date], "found": len(hits), "dry_run": dry_run,
                "would_remove": [_summary(w) for w in hits]}
    gone = s.remove([w["id"] for w in hits])
    return {"range": [start_date, end_date], "removed": len(gone),
            "items": [_summary(w) for w in gone]}


# --------------------------------------------------------------------------- #
# plan
# --------------------------------------------------------------------------- #
@mcp.tool()
def create_training_plan(name: str, items: list, time: Optional[str] = None,
                         replace: bool = True, dry_run: bool = False) -> dict:
    """Publish a multi-week plan you wrote yourself.

    `items` is a list of {"date": "YYYY-MM-DD", "spec": <WorkoutSpec or
    StrengthSpec>} — a spec with `exercises` is strength, otherwise running.
    Re-pushing the same plan name updates it in place, and (replace=True) drops
    sessions from the earlier push that are no longer in the plan.
    dry_run=True validates and reports without publishing.
    """
    plan = TrainingPlan(name=name,
                        items=[(it["date"], parse_spec(it["spec"])) for it in items])
    s = store()
    saved = runner_profile.load(s)
    time = time or saved.workout_time
    if dry_run:
        return {"plan": name, "dry_run": True,
                "sessions": preview_plan(plan, time, saved.strength_time)}
    return {"plan": name, **push_plan(s, plan, replace=replace, time=time,
                                      strength_time=saved.strength_time)}


def _finish(plan, report, replace: bool, dry_run: bool, time: Optional[str],
            saved=None, used: Optional[dict] = None) -> dict:
    """Lay the plan on the runner's days and times, then preview or publish."""
    s = store()
    saved = saved or runner_profile.load(s)
    plan, layout = runner_profile.arrange_week(plan, saved)
    time = time or saved.workout_time
    report = dict(report)
    if layout:
        report["week_layout"] = layout
    if used:
        report["from_profile"] = used
    if dry_run:
        return {"plan": plan.name, "dry_run": True,
                "sessions": preview_plan(plan, time, saved.strength_time), "report": report}
    return {"plan": plan.name,
            **push_plan(s, plan, replace=replace, time=time,
                        strength_time=saved.strength_time),
            "report": report}


# --------------------------------------------------------------------------- #
# runner profile
# --------------------------------------------------------------------------- #
def _profile_view(saved) -> dict:
    return {"profile": saved.model_dump(exclude_none=True), "not_set": saved.missing()}


@mcp.tool()
def get_runner_profile() -> dict:
    """The runner's saved profile: weekly mileage, a recent race time, which
    days they run, where the hard sessions and the long run go, and their usual
    start times. Plan tools use it for anything you don't pass explicitly, so
    check it before asking the runner questions it already answers. `not_set`
    lists what a plan would still have to ask for or assume."""
    return _profile_view(runner_profile.load(store()))


@mcp.tool()
def update_runner_profile(weekly_miles: Optional[float] = None,
                          recent_race_distance: Optional[str] = None,
                          recent_race_time: Optional[str] = None,
                          recent_race_date: Optional[str] = None,
                          run_days: Optional[list] = None,
                          quality_days: Optional[list] = None,
                          long_run_day: Optional[str] = None,
                          workout_time: Optional[str] = None,
                          strength_time: Optional[str] = None,
                          clear: Optional[list] = None) -> dict:
    """Save what the runner tells you about themselves, so plans stop asking.

    Only the fields you pass change. Days are names ('sat', 'Saturday');
    times are 24h 'HH:MM'. A recent race needs distance (mile, 5k, 10k, half,
    marathon) and time, ideally its date. quality_days takes up to two days,
    the long run day must be a different day, and all of them must be in
    run_days when run_days is set. `clear` blanks fields by name, e.g.
    clear=['quality_days'].

    Example: "I run Mon/Tue/Thu/Sat/Sun, long run Saturday, workouts Tuesday
    and Thursday at 5:45am, lifting at 6pm, about 32 miles a week, ran a 21:40
    5K on Oct 3" -> weekly_miles=32, run_days=['mon','tue','thu','sat','sun'],
    long_run_day='sat', quality_days=['tue','thu'], workout_time='05:45',
    strength_time='18:00', recent_race_distance='5k', recent_race_time='21:40',
    recent_race_date='2026-10-03'.

    Already-published plans don't move; publish the plan again to lay it out
    on new days.
    """
    changes = {"weekly_miles": weekly_miles, "run_days": run_days,
               "quality_days": quality_days, "long_run_day": long_run_day,
               "workout_time": workout_time, "strength_time": strength_time}
    s = store()
    if recent_race_distance or recent_race_time or recent_race_date:
        old = runner_profile.load(s).recent_race
        race = old.model_dump() if old else {}
        race.update({k: v for k, v in (("distance", recent_race_distance),
                                       ("time", recent_race_time),
                                       ("date", recent_race_date)) if v})
        if not race.get("distance") or not race.get("time"):
            raise ValueError("a recent race needs both recent_race_distance and "
                             "recent_race_time")
        if recent_race_time and not recent_race_date and old and old.time != recent_race_time:
            race["date"] = None   # a new result: don't keep the old race's date
        changes["recent_race"] = race
    try:
        saved = runner_profile.update(s, changes, clear)
    except ValidationError as exc:
        raise ValueError("; ".join(e["msg"].removeprefix("Value error, ")
                                   for e in exc.errors()))
    return {"saved": True, **_profile_view(saved)}


@mcp.tool()
def create_marathon_plan(race_name: str, race_date: str, goal_time: str,
                         current_weekly_miles: Optional[float] = None,
                         days_per_week: Optional[int] = None,
                         start_date: Optional[str] = None,
                         heat_penalty_s_per_mile: float = 0.0,
                         use_strava_history: bool = True,
                         force_goal: bool = False, time: Optional[str] = None,
                         replace: bool = True, dry_run: bool = True) -> dict:
    """Build a marathon block for ANY race and ANY goal, scaled to current fitness.

    Reads recent Strava history (unless `use_strava_history=False` or
    `current_weekly_miles` is supplied), compares it to what the goal asks for,
    and ramps from where the runner actually is — 8%/week ceiling,
    3-up-1-down, 3-week taper, ending on race day. If the goal doesn't fit the
    runway, the plan targets the goal that does and says so; `force_goal=True`
    overrides. Two strength sessions a week; weekly fuelling/recovery guidance
    in the report. dry_run=True validates without publishing.
    
    Mileage, days per week, start times and the long-run and quality days come
    from the saved runner profile when not passed (see get_runner_profile).
    """
    from plans.marathon import DAY_TEMPLATES, build_marathon_plan

    saved = runner_profile.load(store())
    used = {}
    snap = history = None
    if current_weekly_miles is None and len(_watch_runs(8)) >= MIN_WATCH_RUNS:
        snap, history = _snapshot_with_source()          # their own recorded runs
    elif current_weekly_miles is None and saved.weekly_miles is not None:
        current_weekly_miles = used["current_weekly_miles"] = saved.weekly_miles
    if days_per_week is None:
        days_per_week = 5
        if saved.run_days and len(saved.run_days) in DAY_TEMPLATES:
            days_per_week = used["days_per_week"] = len(saved.run_days)
    if snap is None and use_strava_history and current_weekly_miles is None:
        snap, history = _snapshot_with_source()
    plan, report = build_marathon_plan(
        race_name=race_name, race_date=race_date, goal_time=goal_time,
        snapshot=snap, current_weekly_miles=current_weekly_miles,
        days_per_week=days_per_week, start_date=start_date,
        heat_penalty=heat_penalty_s_per_mile, force_goal=force_goal,
    )
    if history:
        report["history_source"] = history
    return _finish(plan, report, replace, dry_run, time, saved, used)


@mcp.tool()
def create_road_race_plan(distance: str, goal_time: Optional[str] = None,
                          weeks: int = 16, start_date: Optional[str] = None,
                          race_date: Optional[str] = None,
                          current_weekly_miles: Optional[float] = None,
                          days_per_week: Optional[int] = None,
                          benchmark_time: Optional[str] = None,
                          benchmark_distance: Optional[str] = None,
                          heat_penalty_s_per_mile: float = 0.0,
                          time: Optional[str] = None,
                          replace: bool = True, dry_run: bool = True) -> dict:
    """Adult mile, 5K, 10K or half-marathon training block for any goal time.

    Example: distance='10k', goal_time='44:59', benchmark_time='22:10',
    benchmark_distance='5k', current_weekly_miles=28. Without goal_time the
    target is the barrier (sub-5 mile, sub-17 5K, sub-35 10K, sub-1:20 half).
    Marathon training uses create_marathon_plan.

    current_weekly_miles picks the tier: 18+ gets two quality sessions a week
    on 4-7 days; 5 to under 18 gets the base tier for newer or returning
    runners — one lighter quality session, 3-4 days — and days_per_week is
    trimmed to fit (a half needs at least 10). Schedules strength alongside
    runs; training paces use a measured benchmark when supplied. dry_run=True
    previews before any Watch feed changes. Requires 8-30 weeks and a Monday
    start.

    Anything left out comes from the saved runner profile (get_runner_profile):
    weekly mileage, days per week, a recent race as the benchmark, start times,
    and which days carry the hard sessions and the long run. The reply's
    report.from_profile and report.week_layout say what was used. With no
    mileage passed or saved, this asks for it rather than guessing.
    """
    from .road import DISTANCES, build_road_plan

    saved = runner_profile.load(store())
    used = {}
    measured = None
    if current_weekly_miles is None:
        measured = _measured_weekly_miles()   # what they've actually run beats what's saved
        if measured is not None and measured >= 5:
            current_weekly_miles = measured
        elif saved.weekly_miles is not None:
            current_weekly_miles = used["current_weekly_miles"] = saved.weekly_miles
            measured = None
        else:
            raise ValueError(
                "I need the runner's current weekly mileage: pass current_weekly_miles, "
                "save it once with update_runner_profile(weekly_miles=...), or turn on "
                "\"Share completed workouts\" in HoodaRun so it can be measured.")
    if days_per_week is None:
        days_per_week = 5
        if saved.run_days:
            days_per_week = used["days_per_week"] = min(7, len(saved.run_days))
    if benchmark_time is None and benchmark_distance is None:
        recent = saved.benchmark()
        if recent and recent[1] in DISTANCES:   # a marathon time can't set these paces
            benchmark_time, benchmark_distance = recent
            used["benchmark"] = f"{recent[0]} {recent[1]}"
    plan, report = build_road_plan(
        distance=distance, goal_time=goal_time, weeks=weeks,
        start_date=start_date, race_date=race_date,
        current_weekly_miles=current_weekly_miles,
        days_per_week=days_per_week, benchmark_time=benchmark_time,
        benchmark_distance=benchmark_distance,
        heat_penalty_s_per_mile=heat_penalty_s_per_mile,
    )
    if measured is not None:
        report["from_watch"] = {"current_weekly_miles": measured,
                                "basis": "average of the last 4 weeks of recorded runs"}
    return _finish(plan, report, replace, dry_run, time, saved, used)


@mcp.tool()
def create_hs_track_plan(event: str = "1600", goal_time: Optional[str] = None,
                         weeks: int = 16, start_date: Optional[str] = None,
                         current_pr: Optional[str] = None,
                         current_weekly_miles: float = 0.0,
                         training_age: str = "developing",
                         meet_days: Optional[list] = None, time: Optional[str] = None,
                         replace: bool = True, dry_run: bool = True) -> dict:
    """Build a high-school track block: 800 / 1600 / 3200 / 5k.

    `goal_time` defaults to the barrier — sub-2:00 800, sub-4:30 1600, sub-10:00
    3200, sub-15:00 5K. With `current_pr` the report sizes the gap honestly.
    `training_age` ('new' | 'developing' | 'experienced') sets a hard mileage
    ceiling; Sunday is always rest; no doubles; nutrition guidance is
    adequacy-only. Take it to the athlete's school coach before running it.
    dry_run=True validates without publishing.
    """
    from plans.track_hs import build_track_plan

    plan, report = build_track_plan(
        event=event, goal_time=goal_time, weeks=weeks, start_date=start_date,
        current_pr=current_pr, current_weekly_miles=current_weekly_miles,
        training_age=training_age, meet_days=meet_days,
    )
    return _finish(plan, report, replace, dry_run, time)


@mcp.tool()
def list_marathons(min_weeks_out: int = 0, max_weeks_out: int = 104) -> list:
    """Marathons in the catalogue whose next running falls inside the window.
    Dates come from each race's scheduling rule — confirm with the organiser."""
    from plans.races import list_races

    return list_races(min_weeks_out, max_weeks_out)


@mcp.tool()
def pick_random_marathon(min_weeks_out: int = 16, max_weeks_out: int = 104,
                         seed: Optional[int] = None) -> dict:
    """Pick a marathon at random from the catalogue — the 'surprise me' path."""
    from plans.races import random_race

    return random_race(min_weeks_out, max_weeks_out, seed=seed) or {
        "error": "no races in that window"
    }


@mcp.tool()
def build_meal_grocery_plan(diet: str = "lacto_vegetarian",
                            training_load: str = "high", servings: int = 1,
                            long_run_day: str = "Sunday") -> dict:
    """Seven easy-cook plant-forward runner menus with consolidated groceries.

    diet='vegan', 'lacto_vegetarian' or 'vegetarian'. Returns shopping
    suggestions only: does NOT purchase or access any grocery account.
    Meals emphasize carbs around quality days, accessible protein and B12.
    """
    from .nutrition import meal_plan

    return meal_plan(diet=diet, training_load=training_load, servings=servings,
                     long_run_day=long_run_day)


@mcp.tool()
def list_texas_races(area: Optional[str] = None, distance: Optional[str] = None,
                     after: Optional[str] = None,
                     include_unscheduled: bool = True) -> dict:
    """Curated Texas race calendar: Austin, Dallas/Fort Worth or Houston.

    Includes real organizer URLs and published 2026/27 dates only. Does NOT
    hallucinate next year's dates from a recurring weekend assumption.
    Filter by area and race distance ('5K', '10K', 'half marathon', etc.).
    """
    from .texas_races import texas_race_calendar

    return texas_race_calendar(area=area, distance=distance, after=after,
                               include_unscheduled=include_unscheduled)


# --------------------------------------------------------------------------- #
# entrypoint
# --------------------------------------------------------------------------- #
def main() -> None:
    transport = os.environ.get("TRANSPORT", "stdio")
    if transport in ("sse", "streamable-http"):
        from .http_auth import serve_http

        host = os.environ.get("HOST", "0.0.0.0")
        port = int(os.environ.get("PORT", "8000"))
        serve_http(mcp, transport, host, port, os.environ.get("MCP_AUTH_TOKEN"),
                   store=store())
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
