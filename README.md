# apple-workouts-mcp

[![ci](https://github.com/yashhooda1/mcp-apple-workouts/actions/workflows/ci.yml/badge.svg)](https://github.com/yashhooda1/mcp-apple-workouts/actions/workflows/ci.yml)
[![python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![license: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

An [MCP](https://modelcontextprotocol.io) server that lets Claude, OpenAI Agents, ChatGPT (where custom MCP is available), or any MCP
client **build structured runs, strength sessions and multi-week training
plans and put them on your Apple Watch** — the Apple counterpart to
[mcp-garmin](https://github.com/yashhooda1/mcp-garmin).

```
"Put a 3×2mi tempo at 6:15–6:25 on Tuesday, Strength B on Thursday,
 and a 12-miler with the last 3 at half-marathon pace on Sunday."
   →  built, published, scheduled on the Watch by HoodaRun.
```

## HoodaRun Web — browser athlete studio

HoodaRun now has a responsive **web dashboard** in the same MCP server,
accessible from a Mac, PC, iPad or phone. No JavaScript build pipeline or
third-party frontend service is required. The browser app can preview and
publish structured running sessions and multiweek plans, strength workouts,
plant-based meal/grocery lists, a Texas race calendar, and inspect the real
workout feed and iPhone sync status.

```bash
pip install -e ".[dev]"
TRANSPORT=streamable-http HOST=127.0.0.1 PORT=8000 apple-workouts-mcp
# Open http://127.0.0.1:8000/app
```

For remote hosting, use **HTTPS**, set `MCP_AUTH_TOKEN` and persistent
`WORKOUT_FEED_DIR` storage. The website's **Connect server** field accepts
that same token without saving it in browser storage. The public page has
no workout data; every browser API action is authenticated and protected.
Plans always require preview and a separate deliberate publish action.

See **[Website setup and deployment](docs/hoodarun-web.md)** for the routes,
screens, and security limitations.

**Important:** a website cannot call WorkoutKit or HealthKit on your Apple
Watch. HoodaRun on your paired **iPhone remains necessary** to turn the
shared JSON feed into scheduled Apple Watch workouts. Publishing to the feed
is not the same as confirming a workout on the Watch.

## Siri AI / Apple Intelligence / Shortcuts

HoodaRun also exposes typed **Siri AI / Apple Shortcuts** actions through
Apple's **App Intents**, with a safe private bridge to the same workout feed
used by Claude and OpenAI MCP tools. **Siri is not a native generic MCP
client**: App Intents are the supported Apple integration path.

Features include next-workout lookup (local iCloud or CloudKit), requesting
an iPhone-to-Watch sync, previewing and confirming new easy runs or
interval sessions (including standing vs jogging rest), querying Texas
races and getting simple plant-based meal ideas.

Add `ios/HoodaRun/HoodaRunSiriIntents.swift` to the HoodaRun iPhone app
target. For actions that reach the Python server, configure HTTPS plus
`MCP_AUTH_TOKEN` under HoodaRun's existing Remote Server settings.
Voice-created workouts require an explicit confirmation before they are
published. The new `POST /api/siri` endpoint is protected by the same
bearer-token middleware as MCP and the feed.

**[Read the Siri AI integration guide](docs/siri-ai.md)** for setup,
supported phrases, and the iOS 27/watchOS 27 hardware testing limitations.

## How it reaches the Watch

Apple has no cloud API that writes to a Watch. Structured workouts get there
through **WorkoutKit**, which only runs on the iPhone. So the work is split:

```
AI MCP client ──MCP──▶ apple-workouts-mcp ──writes──▶ workouts.json
                                                   │  (iCloud Drive, or GET /feed.json)
                                                   ▼
                                  HoodaRun (iPhone) ── WorkoutKit ──▶ Apple Watch
                                                   │
                         status.json ◀──writes─────┘  (what actually landed)
```

- The server compiles each workout into JSON that maps **1:1 onto WorkoutKit**
  (`CustomWorkout` → warmup / `IntervalBlock`s / cooldown, `HeartRateZoneAlert`,
  `SpeedRangeAlert`, time / distance / open goals).
- **HoodaRun** reads the feed, schedules new or changed workouts with
  `WorkoutScheduler`, removes ones that left the feed, and writes `status.json`
  back — so `list_scheduled` can tell you what's really on your wrist.
- Completed runs reach Strava through Strava's own Apple Health sync; the server
  reads them back (read-only, your own Strava API app) for fitness assessment.

Nothing third-party sits in the middle: iCloud Drive for local use, or your own
HTTP host.

## Quick start (Mac + iCloud Drive)

```bash
git clone https://github.com/yashhooda1/mcp-apple-workouts
cd mcp-apple-workouts
pip install -e ".[dev]"
pytest -q                     # offline: compiles workouts + feed round-trips
```

Add to Claude Desktop's MCP config (see `examples/claude_desktop_config.json`):

```json
{ "mcpServers": { "apple-workouts": { "command": "apple-workouts-mcp" } } }
```

On a Mac the feed defaults to **iCloud Drive › HoodaRun › MCP**
(`WORKOUT_FEED_DIR` overrides). In HoodaRun: **Settings › Claude plans ›
Choose feed folder…** and pick that folder once. HoodaRun syncs on launch and
from **Sync now**.

### OpenAI / ChatGPT + advanced runner tools

The server speaks standard MCP, so it works with more than Claude. This
branch adds **OpenAI Agents SDK (local stdio)** and **OpenAI Responses API
(remote HTTP)** examples. ChatGPT custom MCP connections depend on your
workspace and supported authentication or a Secure MCP Tunnel; a local
`stdio` server cannot be plugged straight into ChatGPT on the web.

See **[OpenAI/ChatGPT setup and security](docs/openai-chatgpt.md)** for the
working example commands, authentication caveats, and watchOS limitations.

Additional planning tools cover an **adult mile**, **5K**, **10K** and
**half marathon** for any goal time (defaults: sub-5, sub-17, sub-35,
sub-1:20) and the existing **marathon** generator. Road plans
use your current mileage and optional recent time-trial benchmark rather than
assuming a stretch goal already equals current fitness. Under 18 miles a week
they switch to a **base tier** for newer or returning runners: one lighter
quality session a week on 3–4 days (5 mi/week minimum; 10 for a half).
**Results come back.** With *Share completed workouts* switched on in
HoodaRun (off by default), the app reports each finished workout's time,
distance, heart rate and climb from Health — no routes. The server then
measures your weekly mileage and recent training from your own watch, with no
Strava connection needed, and uses it when you don't pass a number.

Then the plan can respond: `review_week` lines the week's sessions up against
what you ran, and `adjust_plan` eases the next week back in after illness or
a rough patch, scales volume, or shifts workout paces — in place, so calendar
events and Watch workouts update rather than duplicate.

Plans are laid out on **your** week. Save a profile once
(`update_runner_profile`: weekly mileage, a recent race, which days you run,
your long-run and workout days, start times for runs and for strength) and the
road and marathon generators use it for anything you don't pass — instead of
assuming Tuesday/Thursday workouts and a Sunday long run.

Anything without a generator — ultras, trail, cross country — Claude can
write session by session with `create_training_plan`.

```text
create_road_race_plan(distance="5k", goal_time="16:59",
    current_weekly_miles=35, benchmark_time="18:15",
    benchmark_distance="5k", weeks=16, dry_run=True)
build_meal_grocery_plan(diet="lacto_vegetarian", training_load="high")
list_texas_races(area="Austin", distance="5K")
```

The meal planner returns seven quick-cook menus, grocery categories and
plant-based B12/iron guidance. The race calendar uses published 2026–27
organizer dates and URLs for Austin, Dallas/Fort Worth and Houston; it does
not pretend to fetch live registration inventory or infer future annual dates.

### Optional: Strava history

1. Create an API app at https://www.strava.com/settings/api (callback domain
   `localhost`) and set `STRAVA_CLIENT_ID` / `STRAVA_CLIENT_SECRET`.
2. Run `apple-workouts-strava-auth` once. The rotating refresh token is saved to
   `STRAVA_TOKENS` (default `~/.hooda-workouts/strava_tokens.json`, mode 600).

Without Strava, pass `current_weekly_miles` to the plan tools.

## Remote (claude.ai custom connector)

Deploy with the `Dockerfile` / `railway.toml`, attach a volume at `/data`, set
`MCP_AUTH_TOKEN` (`openssl rand -hex 32`). Put it on a domain you own
([custom-domain.md](docs/custom-domain.md)); Apple-side setup (CloudKit, Sign in
with Apple, TestFlight) is in [apple-developer-setup.md](docs/apple-developer-setup.md).
The same bearer token gates all three routes:

| Route | Who | |
|---|---|---|
| `POST /mcp` | Claude | MCP streamable HTTP |
| `GET /feed.json` | HoodaRun | the workout feed |
| `POST /status` | HoodaRun | what's scheduled on the Watch |
| `GET /calendar.ics` | any client with the token | the feed as an iCalendar |

In HoodaRun use **Remote server (HTTP)** with your `https://` host and token
(stored in the Keychain).

**Claude and ChatGPT connectors (OAuth).** Set `PUBLIC_BASE_URL` to the
server's https origin and the server also becomes its own OAuth 2.1
authorization server (discovery, dynamic client registration, PKCE S256,
rotating refresh tokens). Add `https://<host>/mcp` as a custom connector in
Claude or ChatGPT and sign in with your server password
(`OAUTH_OWNER_PASSWORD`, default `MCP_AUTH_TOKEN`). The static token keeps
working for HoodaRun and Claude Desktop.

**Apple Calendar.** Set `CALENDAR_TOKEN` and subscribe to
`webcal://<host>/calendar/<CALENDAR_TOKEN>.ics`, or turn on **Add to Apple
Calendar** in HoodaRun to get editable events each sync. Pick one. See
**[Calendar and connectors](docs/calendar-and-connectors.md)**.

**More than one runner.** Set `SIGNUP_INVITE_CODE` and people you give the
code to can create their own account — email and password, or Sign in with
Apple once its keys are set. Each gets a separate feed, calendar link and
HoodaRun app token; nobody can reach anyone else's. See
**[Accounts](docs/accounts.md)**.

## Tools

| Tool | Access | Description |
|---|---|---|
| `list_activities` | read | Recent Strava activities |
| `assess_fitness` | read | Summarise recent training; size the gap to a goal time |
| `list_scheduled` | read | Feed workouts, each flagged `on_watch` from HoodaRun's report |
| `list_completed` | read | Workouts actually done, as HoodaRun read them from Health: miles, pace, heart rate |
| `sync_status` | read | Last HoodaRun sync: scheduled, pending, errors |
| `get_runner_profile` | read | Saved mileage, recent race, run days, long-run and quality days, start times |
| `update_runner_profile` | write | Save any of those once so plans stop asking |
| `calendar_subscription` | read | Apple Calendar subscription URL and setup |
| `preview_workout` | read | The exact WorkoutKit-shaped JSON for a spec |
| `list_marathons` / `pick_random_marathon` | read | International marathon catalogue |\n| `list_texas_races` | read | Organizer-linked dated Texas road races (Austin/DFW/Houston) |\n| `build_meal_grocery_plan` | read | Seven-day plant-based meals + consolidated groceries |
| `create_workout` | write | Structured run on a date (optional time, indoor/outdoor) |
| `create_strength_workout` | write | Guided strength/core session on a date |
| `unschedule_workout` | write | Remove one workout by id |
| `clear_scheduled` | write | Remove a date range (dry-run first) |
| `move_workout` | write | Move one workout to another day (and optionally time); the calendar event and Watch workout move with it |
| `swap_workouts` | write | Trade the days of two workouts |
| `shift_plan` | write | Slide a stretch of the schedule later or earlier; race day stays unless asked (dry-run by default) |
| `review_week` | read | Planned sessions against what was actually run: done, cut short, missed, unplanned |
| `adjust_plan` | write | Ease back after time off, scale volume, or shift workout paces for upcoming sessions (dry-run by default) |
| `create_training_plan` | plan | Publish a plan you wrote — runs and lifts, by date |
| `create_marathon_plan` | plan | Any marathon, including sub-3, scaled to available fitness |\n| `create_road_race_plan` | plan | Mile, 5K, 10K or half plan for any goal; base tier for runners under 18 mi/week (dry-run by default) |
| `create_hs_track_plan` | plan | High-school 800 / 1600 / 3200 / 5K blocks |

Every generated plan schedules **two strength/core sessions a week** and returns
per-week nutrition, hydration and recovery guidance.

## Workout spec

Same schema as mcp-garmin, so prompts and plans port unchanged:

```json
{"name": "4x1mi threshold", "location": "outdoor", "steps": [
  {"kind": "warmup", "duration": "15:00", "target": "hr:2"},
  {"repeat": 4, "steps": [
    {"kind": "run", "duration": "1mi", "target": "pace:6:35-6:55"},
    {"kind": "recovery", "duration": "2:30", "target": "hr:2"}]},
  {"kind": "cooldown", "duration": "10:00", "target": "hr:2"}]}
```

- **Durations:** `"15:00"`, `"90s"`, `"1mi"`, `"400m"`, `"1km"`, `"open"` (lap button)
- **Targets:** `"hr:2"` → `HeartRateZoneAlert`, `"pace:M:SS-M:SS"` (per mile) →
  `SpeedRangeAlert`, or none
- **Strength:** `{"name": …, "exercises": [{"category": "PLANK", "exercise":
  "SIDE_PLANK", "sets": 3, "hold": "30s", "rest_s": 30}]}` — rep sets are open
  steps you end with the Action button; holds and rest are timed

## Things WorkoutKit decides, not us

- **Scheduled-workout cap.** WorkoutKit only holds
  `WorkoutScheduler.maxAllowedScheduledWorkoutCount` workouts at once (shared
  with anything HoodaRun schedules itself). HoodaRun fills free slots with the
  soonest sessions and reports the rest as `pending`; each sync rolls forward,
  so open the app every few days during a long block.
- **One warmup and one cooldown.** A leading `warmup` and trailing `cooldown`
  become WorkoutKit's; everything else becomes interval blocks, in order.
- **Strength** is scheduled as Traditional Strength Training, falling back to
  Functional Strength if the Watch doesn't support it as a custom workout.

## Building on the web (yashhooda.ai + CloudKit)

The **HoodaRun** section on yashhooda.ai is a workout builder that saves to the
visitor's own **private CloudKit database** after they sign in with their Apple
ID (CloudKit JS). HoodaRun reads those records alongside the MCP feed, schedules
them with the same code path, and writes `scheduledRev` back so the site shows
**On Watch**. Web workouts use the identical `hooda.workouts.custom/v1` JSON.

One-time setup in [CloudKit Console](https://icloud.developer.apple.com)
(also step 3 of [apple-developer-setup.md](docs/apple-developer-setup.md)):

1. Container `iCloud.ai.yashhooda.HoodaRun` (or change `containerID` in
   `CloudKitPlanStore.swift` and `CK.container` in the site section to match
   HoodaRun's real container). Add it under HoodaRun › Signing & Capabilities ›
   iCloud › CloudKit.
2. Record type `PlannedWorkout` with String fields `date`, `time`, `name`,
   `sport`, `workoutJSON`, `rev`, `source`, `scheduledRev`, and Date/Time
   `syncedAt`.
3. Indexes: `date` Queryable + Sortable, `recordName` Queryable.
4. Deploy the schema to Production.
5. API Access › new **web API token**, sign-in callback/allowed origin
   `https://yashhooda.ai`. Paste it into `CK.apiToken` in the site section;
   until then the builder runs in preview mode (build + copy JSON, no sign-in).

## Apple Watch Ultra 4 / watchOS 27 notes

WorkoutKit schedules **via the iPhone companion**, not from a Python process
running on the Watch. The JSON schema is watch-model neutral. Ultra 4/watchOS
27 are target devices, **not hardware verified in this repository**; a paired
iPhone, signed HoodaRun app and actual device tests are required.

The local server never directly reads Apple Health or touches a watch without
the app syncing. Published feed items may remain pending due to WorkoutKit's
schedule cap. See [platform details](docs/openai-chatgpt.md#apple-watch-compatibility--limitations).

## HoodaRun integration

Add the files in `ios/HoodaRun/` to the HoodaRun target (iOS 18+ /
watchOS 11+, WorkoutKit, CloudKit). They mirror `HoodaRun/MCP/` in the
HoodaRun repo; the main ones:

- `MCPPlanSync.swift` — feed models, JSON → `CustomWorkout`, the sync actor
- `CloudKitPlanStore.swift` — reads/marks workouts saved from yashhooda.ai
- `MCPSyncSettingsView.swift` — source picker + **Sync now**

Then two insertions in the app:

```swift
// In HoodaRun's settings list:
NavigationLink("Claude plans") { MCPSyncSettingsView() }

// In the App struct, sync whenever HoodaRun comes to the foreground:
@Environment(\.scenePhase) private var scenePhase
// ...on the root WindowGroup content:
.onChange(of: scenePhase) { _, phase in
    if phase == .active { Task { await MCPPlanSync.shared.syncAndRecord() } }
}
```

The sync only ever removes workouts it scheduled itself (tracked by id), so
workouts made in HoodaRun's own builder are never touched.

## License

MIT
