# Apple Developer setup checklist

Everything in this repository that needs a paid Apple Developer Program
membership is already written and tested; it stays switched off until it is
given the identifiers and keys below. Nothing here changes code — it is
dashboard work in Apple's portals, Railway, DNS and Xcode.

Do the steps in order: the domain comes first because Apple's Sign in with
Apple configuration and every connector/calendar URL are tied to it.

Names used below (change them consistently if HoodaRun uses different ones):

| Thing | Value used here |
|---|---|
| Server host | `mcp.yashhooda.ai` |
| HoodaRun bundle ID / App ID | `ai.yashhooda.HoodaRun` (must match Xcode exactly) |
| CloudKit container | `iCloud.ai.yashhooda.HoodaRun` (matches `CloudKitPlanStore.swift`) |
| Sign in with Apple Services ID | `ai.yashhooda.hoodarun.web` |

---

## 0. Custom domain for the server

See [custom-domain.md](custom-domain.md). Finish it before step 3 so the
Services ID is registered against the permanent host, not the Railway one.

- [ ] `https://mcp.yashhooda.ai/healthz` answers over HTTPS
- [ ] `PUBLIC_BASE_URL=https://mcp.yashhooda.ai` in Railway Variables

## 1. Membership details

In [developer.apple.com/account](https://developer.apple.com/account) ›
**Membership details**:

- [ ] Note the **Team ID** (10 characters) — it becomes `APPLE_TEAM_ID`
- [ ] Accept any pending agreements (Program License Agreement; and in App
      Store Connect › Business, the Free Apps agreement)

## 2. App ID for HoodaRun

**Certificates, Identifiers & Profiles › Identifiers › + › App IDs › App**:

- [ ] Bundle ID (explicit): `ai.yashhooda.HoodaRun`
- [ ] Capabilities: **HealthKit**, **iCloud** (include CloudKit support),
      **Sign In with Apple** (needed as the primary App ID for the web
      Services ID in step 4, even though the iPhone app itself doesn't use it)
- [ ] If the Watch app is a separate target, register its App ID too
      (`ai.yashhooda.HoodaRun.watchkitapp`) with HealthKit

Letting Xcode's automatic signing create these is fine — just check the
capabilities afterwards.

## 3. CloudKit (web builder on yashhooda.ai → Watch)

Until this is done the HoodaRun section on yashhooda.ai runs in preview mode
(build + copy JSON, no sign-in).

**Identifiers › iCloud Containers › +**:

- [ ] Create `iCloud.ai.yashhooda.HoodaRun` and assign it to the App ID's
      iCloud capability (step 2)

In [CloudKit Console](https://icloud.developer.apple.com), that container,
**Development** environment:

- [ ] Record type `PlannedWorkout` with String fields `date`, `time`, `name`,
      `sport`, `workoutJSON`, `rev`, `source`, `scheduledRev`, and Date/Time
      field `syncedAt`
- [ ] Indexes: `date` Queryable + Sortable; `recordName` Queryable
- [ ] **Deploy Schema Changes…** to Production (TestFlight and App Store builds
      only ever talk to Production)
- [ ] **Tokens & Keys › API Tokens › +** — a web API token with sign-in
      callback / allowed origin `https://yashhooda.ai`
- [ ] Paste the token into `CK.apiToken` in the site's HoodaRun section, and
      make sure its CloudKit JS config uses `environment: 'production'`

## 4. Sign in with Apple (server accounts)

The server's `/oauth/apple/*` routes turn on only when all four `APPLE_*`
variables are set. It proves identity only — no iCloud or calendar access.

**Identifiers › + › Services IDs**:

- [ ] Identifier `ai.yashhooda.hoodarun.web`, description "HoodaRun web sign-in"
- [ ] Enable **Sign In with Apple › Configure**:
  - Primary App ID: `ai.yashhooda.HoodaRun`
  - Domains and Subdomains: `mcp.yashhooda.ai` (no scheme, no path)
  - Return URLs: `https://mcp.yashhooda.ai/oauth/apple/callback`

**Keys › +**:

- [ ] Name "HoodaRun Sign in with Apple", enable **Sign in with Apple**,
      configure it with the primary App ID above
- [ ] Download the `.p8` (Apple lets you download it **once**) and note the
      **Key ID**

Railway › service › **Variables**:

| Variable | Value |
|---|---|
| `APPLE_CLIENT_ID` | `ai.yashhooda.hoodarun.web` (the Services ID, not the App ID) |
| `APPLE_TEAM_ID` | Team ID from step 1 |
| `APPLE_KEY_ID` | Key ID from this step |
| `APPLE_PRIVATE_KEY` | full `.p8` contents; newlines may be written as `\n` |

- [ ] Redeploy, open `https://mcp.yashhooda.ai/oauth/apple/start` and sign in
      with an Apple ID; a first-time sign-in should ask for the invite code
- [ ] Store the `.p8` somewhere safe outside the repo (a password manager);
      never commit it

Apple's private-relay addresses (`…@privaterelay.appleid.com`) only need the
"Email Communication" setup if the server ever sends mail. It doesn't today
(see `accounts.py`), so skip it.

## 5. HoodaRun build, signing and TestFlight

In Xcode, HoodaRun target › **Signing & Capabilities** (and the Watch target
where noted):

- [ ] Team: your developer team; automatic signing on
- [ ] **HealthKit** (iPhone and Watch) — WorkoutKit scheduling and
      `MCPCompletedSync`
- [ ] **iCloud › CloudKit**, container `iCloud.ai.yashhooda.HoodaRun`
- [ ] Add the six files from `ios/HoodaRun/` to the target if they aren't
      there yet, plus the two insertions shown in the README
- [ ] Info.plist strings:
  - `NSHealthShareUsageDescription` — reading completed runs
  - `NSHealthUpdateUsageDescription` — if HoodaRun writes workouts
  - `NSCalendarsFullAccessUsageDescription` — `MCPCalendarSync`

App Intents (Siri) need no capability.

App Store Connect:

- [ ] **Apps › +** — new app with bundle ID `ai.yashhooda.HoodaRun`
- [ ] Product › Archive › Distribute › TestFlight; install on the iPhone
      paired with the Ultra 4
- [ ] On-device checks the README lists as unverified: a Claude-built plan
      schedules on the Watch, a web-builder workout shows **On Watch**,
      a finished run appears in `completed.json` / `POST /completed`

## 6. Before App Store review

- [ ] **Privacy policy URL** (required for HealthKit apps), e.g.
      `https://yashhooda.ai/hoodarun/privacy`. It should say the server stores,
      per account: email and password hash or Apple account id; the runner
      profile (weekly miles, recent race, run days, preferred times); planned
      workouts; and completed workouts from Health (type, start/end, distance,
      duration, heart rate, elevation), kept only in that runner's folder,
      never shared between accounts, capped in age and count
- [ ] **App Privacy** labels in App Store Connect matching the above: Health &
      Fitness data and Contact Info (email), linked to the user, not used for
      tracking
- [ ] Review notes: a demo account (or invite code) on `mcp.yashhooda.ai`, and
      a line explaining that plans come from the user's own MCP server
- [ ] Guideline 5.1.1(v): an app that lets people create accounts must let
      them delete the account themselves. Covered by the account page's
      **Delete account** (PR #18, [accounts.md](accounts.md#deleting-an-account)),
      linked from HoodaRun › Claude plans; check it works on the live server
