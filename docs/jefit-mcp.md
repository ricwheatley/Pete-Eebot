# JEFIT Open Training API guide

Use the Open Training API to read workout history, manage routines and build a script or Model Context Protocol (MCP) server.

> **Beta · JEFIT Elite required.** JEFIT checks your subscription on every request, including reads. Tokens stop working immediately if Elite lapses. Check the [official guide](https://www.jefit.com/my-jefit/settings/api-tokens/guide) for changes to the API.

**Base URL** · `https://www.jefit.com/api/v2`

**Quick links** · [Manage tokens](https://www.jefit.com/my-jefit/settings/api-tokens) · [Endpoint reference](#9-endpoint-reference) · [Response fields](#11-response-fields)

## Contents

1. [Authentication](#1-authentication)
2. [Errors and rate limits](#2-errors-and-rate-limits)
3. [Exercise IDs](#3-exercise-ids)
4. [Record types and set fields](#4-record-types-and-set-fields)
5. [Finding and creating exercises](#5-finding-and-creating-exercises)
6. [Selecting and expanding fields](#6-selecting-and-expanding-fields)
7. [Workout and routine examples](#7-workout-and-routine-examples)
8. [Supersets](#8-supersets)
9. [Endpoint reference](#9-endpoint-reference)
10. [Global and local IDs](#10-global-and-local-ids)
11. [Response fields](#11-response-fields)
12. [Known limits and data loss risks](#12-known-limits-and-data-loss-risks)
13. [MCP server design](#13-mcp-server-design)

## 1. Authentication

Create a [personal access token](https://www.jefit.com/my-jefit/settings/api-tokens). The server identifies the account from the bearer token. You do not need to supply a user ID.

- **Read-only** allows retrieval. Writes using `POST`, `PUT`, `PATCH` or `DELETE` return `403`.
- **Read + write** also allows changes and deletions on your account.

Keep the token in an environment variable. The following Bash example uses `JEFIT_TOKEN`.

```bash

curl https://www.jefit.com/api/v2/user/routines \
  -H "Authorization: Bearer ${JEFIT_TOKEN}" \
```

## 2. Errors and rate limits

Check the response body’s `error` field. Three different failures return `403`.

| HTTP | Error | Action |
| --- | --- | --- |
| 403 | `entitlement_required` | Restore Elite access before retrying. |
| 403 | `insufficient_scope` | Use a read/write token for an intended write. |
| 403 | `forbidden_resource` | Check resource ownership and IDs in the client. |
| 401 | `invalid_token` | Replace the invalid, expired or revoked token. |
| 400 | `destructive_write_refused` | The edit would empty a session or log. Supply the rows to keep or omit the field. |

### Error response formats

A single error can include `param` and `metadata`. A `400` can return a single object, an `errors` array or an empty body. For sessions, logs, days and day exercises, an empty `400` means validation failed. Correct the request before retrying.

```json
{
  "error": "entitlement_required",
  "message": "..."
}
```

```json
{
  "error": "destructive_write_refused",
  "message": "...",
  "param": "data.log_sets"
}
```

```json
{
  "errors": [
    {
      "error": "invalid_param",
      "message": "...",
      "param": "name"
    }
  ]
}
```

### Retries and limits

- **429** — Wait at least the number of seconds in `Retry-After`. JEFIT rejects the request before writing anything.
- **5xx** — Retry at most once. Never retry a `POST` automatically because the first request may have succeeded.
- **Writes** — Each token allows 60 per minute and 2,000 per day. Check for loops if you hit either limit.
- **Reads** — The account rate limit applies. There is no separate per-token cap.

## 3. Exercise IDs

Keep the entire `id` string. The library exercise `d_000000000012` and the custom exercise `u_000000000012` are distinct. Use the global `data.id` for writes. Some reads return local IDs for custom exercises. See [Global and local IDs](#10-global-and-local-ids).

## 4. Record types and set fields

An exercise uses `input_format` and a log uses `record_type`. Both use the same values. When creating an exercise, sending `record_type` leaves the default `weight_and_reps` in place.

| Record type | Applicable fields |
| --- | --- |
| `weight_and_reps` | `weight`, `reps` |
| `reps` | `reps`, `only` |
| `reps_and_duration` | `reps`, `duration` |
| `duration` | `duration`, `only` |
| `cardio` | `duration`, `distance` |

Read `applicable_set_fields` on each `day_exercise`. Stored defaults can make a timed exercise look like a weighted set. Only `duration` applies in this example.

```json
{
  "exercise_id": 100154,
  "applicable_set_fields": [
    "duration"
  ],
  "sets": [
    {
      "weight_lbs": 10,
      "reps": 8,
      "duration": 7200
    }
  ]
}
```

An empty list means no fields apply. A missing list means JEFIT could not resolve the exercise. Stored values remain available for compatibility.

## 5. Finding and creating exercises

`/v2/exercises` lists the library and accepts only `select`, `sort`, `ids`, `limit` and `offset`. There is no name-search parameter. Anything else is rejected with a `400` naming the parameter, so you will find out immediately rather than receiving an unfiltered list that looks like a search result.

Always send `limit`. There is no default and no maximum — omit it and you get the entire library, media urls included, in one response. That is a large payload to hold in a context window.

Page through the library and match names yourself, cache the `ids` you care about, or create a custom exercise when nothing fits. Creating is not idempotent — two identical POSTs give you two exercises with two different `ids`. Look the name up in your own custom exercises first (`GET /v2/user/exercises` returns all of them), and never retry a create that may have landed: a duplicate is removable with `DELETE /v2/exercises/{id}`, but the removal is permanent and you have to notice it happened.

A create needs name and `body_parts`. List the main body part first. It must be one of abs, back, biceps, chest, forearms, glutes, shoulders, triceps, `upper_legs`, `lower_legs` or cardio. other/misc is not accepted as the main body part. If `body_parts` is missing or its first item is not one of these, the create answers `400` with an `invalid_param` error whose param is `data.body_parts`. A missing or blank name gets the same error with param: `data.name`.

## 6. Selecting and expanding fields

`GET /v2/routines/{id}` and `GET /v2/user/current-routine` ignore `select` and `expand` entirely. They run a fixed query and always arrive complete — days, their `day_exercises` and their sets — for library and user routines alike. Trying to trim one is a no-op, not a syntax error.

Every other read honours both. `GET /v2/user/routines` and `GET /v2/days/{id}` default to `id`-only stubs for their nested collections, so ask for what you need: `/v2/days/{id}?expand=day.day_exercise.sets`. `expand` adds nesting, `select` trims, and both take a comma-separated dotted path.

```text
GET /api/v2/days/u_000000000045?expand=day.day_exercise.sets
GET /api/v2/days/u_000000000045?select=name,day_exercise.id
```

The path is a chain of resource names. Singular and plural both resolve, so `day.day_exercise` and `days.day_exercises` are the same request, and what comes back is always keyed in the plural: `days[].day_exercises[]`.

Start an `expand` path with the resource you requested to retain its own fields. These examples apply to reads that support expansion.

```text
?expand=day.day_exercise           -> { days: [...] }          and NOTHING else
?expand=routine.day.day_exercise   -> { id, name, ..., days: [...] }
?expand=routine                    -> { id, name, ... } with no days
?select=name&expand=day            -> { name, days: [...] }
```

The first line is a valid request that returns the collection and nothing else — no `id`, no name. Add the head resource to the front of the path, or name the fields you want with `select`.

A `routine` links to `day` and `user`. A `day` links to `day_exercise`, which links to `sets` and `interval`.

An unrecognised segment is ignored, not rejected. A typo returns a `200` with the collection simply absent, which looks exactly like an empty routine. If a collection you expected is missing, suspect the path before you suspect the data.

## 7. Workout and routine examples

### Read workouts and routines

```text
GET  /api/v2/user/routines
GET  /api/v2/user/current-routine
GET  /api/v2/user/sessions?startDate=&endDate=   # sessions WITH their logs
GET  /api/v2/user/exercises/{exercise_id}/logs?start_date=&end_date=   # one exercise
GET  /api/v2/logs/{log_id}
```

Session results include nested logs. For a single exercise, supply its global ID, including for custom exercises. The exercise history filters `start_date` and `end_date` are exclusive Unix timestamps in seconds. Omitting `start_date` retrieves the full history up to the end bound.

### Write request format

Wrap each write payload in `data` and send `Content-Type: application/json`. A flat body can create a default `New Routine` or `New Day`, or cause a `500` for day exercises. Without the header, `POST /v2/days/{id}/day_exercises`, `PATCH /v2/days/{id}` and `PATCH /v2/day_exercises/{id}` can return `500`. Other endpoints may return `400` or ignore the payload.

Writes are restricted to your own account — the owner comes from the token, and a write against anything you do not own returns `forbidden_resource`. Reads addressed by `id` (a routine, a day, a `day_exercise`) are not owner-filtered, because routines are shareable. An `id` you were given resolves. Nothing lets you enumerate another account.

### Create a custom exercise

```text
# create a custom exercise if the library has nothing suitable
# (the field is input_format; record_type here is ignored and you get weight_and_reps)
POST /api/v2/exercises
     { "data": { "name": "Sled Push", "body_parts": ["upper_legs"],
                 "input_format": "duration" } }                            -> u_...
```

### Build a routine and add one exercise per request

```text
# build the plan
POST /api/v2/user/routines
     { "data": { "name": "Upper/Lower", "days_per_week": 4 } }              -> routine id
POST /api/v2/routines/{id}/days
     { "data": { "name": "Upper", "index": 0 } }                            -> day id
POST /api/v2/days/{id}/day_exercises
     { "data": { "exercise": { "id": "d_000000000002" },
                 "sets": [{ "type": "default", "weight_lbs": 135,
                            "reps": 8, "rest_time": 90 }] } }
```

### Link two exercises

```text
# superset two slots - all three rules are in section 8: the leader is the slot that runs first
# (lowest index) and points at itself; members have equal set counts; linking does NOT change
# rest, so send rest_time on each (0 on all but the last for a straight superset).
# URL = global id, superset.id = leader's local_id
PATCH /api/v2/day_exercises/{leader id}
     { "data": { "superset": { "id": "<leader local_id>" }, "rest_time": 0 } }
# last member: its between-rounds rest - keep its current value unless the user wants another
PATCH /api/v2/day_exercises/{follower id}
     { "data": { "superset": { "id": "<leader local_id>" }, "rest_time": 90 } }
```

### Log a completed workout

```text
# log what actually happened: create the session, then attach logs
# a personal access token only: an AI app connected through JEFIT sign-in gets 403 workout_write_app_only
# the day is identified by its LOCAL id here - send numeric_day_id, not the day's "u_..." id
POST /api/v2/sessions
     { "data": { "numeric_day_id": 1749013476, "date": 1789664165 } }       -> session id
# {id} below is the id the session create returned, not its local_id
POST /api/v2/sessions/{id}/logs
     { "data": { "exercise_id": "d_000000000002", "date": 1789664165,
                 "log_sets": [{ "index": 0, "type": "default",
                                "weight": 135, "reps": 8, "interval": 90 }] } }
```

### Set defaults and replacements

New day exercises use your saved defaults for omitted set count, reps, and rest. Explicit values take precedence, and an explicit sets or `number_of_reps` list determines the count. A single `number_of_reps` value sent with a count applies to every set. Without saved preferences, the defaults are 3 sets, 8 reps, and 60 seconds. A set added by `PATCH` inherits omitted fields from the last existing set.

> **Replacement warning** — `PATCH /v2/day_exercises/{id}` replaces the whole set list. The array you send is the set count afterwards — a shorter array deletes the surplus. A day exercise keeps at least one set, so `sets: []`, `number_of_reps: []` and `count: 0` get a `400` that names the problem. Read the `day_exercise`, change what you mean to change, and send the sets it should end up with.

Growing the list is a single call. Sets that already exist take the values you send, and a set the `PATCH` adds takes the fields you give it, with any you leave out copied from the last existing set. An empty {} leaves an existing set as it is.

Set `is_default` deliberately on every set. JEFIT preserves explicit values, including those copied from a previous read.

- `false` keeps the prescribed values fixed.
- `true` replaces the planned values with those logged for the preceding set once it is complete.

If omitted on a new set, the flag defaults to `false` when you supply weight, duration for a timed exercise, or a value different from the previous set. Otherwise it defaults to `true`. On an existing set, changing weight, reps or duration resets an omitted flag to `false`. Otherwise it retains its previous value.

## 8. Supersets

### Group membership

`superset` takes `{ "id": "<the group leader's local_id>" }` — the leader's `local_id`, not its `id` — and the leader has to point at itself as well as the followers pointing at it. Read `numeric_superset` back: every member of a group shares it. Sending the number as `numeric_superset` works too. A value that names no exercise in the same day is refused with a `400`, and 0 clears the group.

### Rest between exercises

Set `rest_time` on every member. Linking exercises preserves existing rest periods, including saved defaults. For three exercises performed back to back, set the first two to `0` and put the between-round rest on the third. A 10–15 second pause for equipment changes is also valid. Confirm before changing an existing pause.

A top-level `rest_time` sets the rest on every set. `{ "data": { "rest_time": 0 } }` updates the `day_exercise` and each of its sets. A `rest_time` inside sets wins for that one set.

### Matching set counts

Every member needs the same number of sets. Rounds pair one for one, so a three-set leader against a four-set follower has nothing to pair with in round four and that set simply never runs. A warm-up set counts as a set here, so one warm-up plus three working sets is a four-set member.

### Example with three rounds

```text
# leader: rest 0 on every set, and it points at ITSELF
# the URL takes the GLOBAL id; "superset" takes that same slot's LOCAL id
PATCH /api/v2/day_exercises/u_007894839167
     { "data": { "rest_time": 0,
                 "superset": { "id": "u_001776789097" },
                 "sets": [{ "weight_lbs": 115, "reps": 12, "rest_time": 0 },
                          { "weight_lbs": 115, "reps": 12, "rest_time": 0 },
                          { "weight_lbs": 115, "reps": 12, "rest_time": 0 }] } }

# follower: same set count, and it carries the between-rounds rest
PATCH /api/v2/day_exercises/u_007894839004
     { "data": { "rest_time": 90,
                 "superset": { "id": "u_001776789097" },
                 "sets": [{ "weight_lbs": 25, "reps": 8, "rest_time": 90 },
                          { "weight_lbs": 25, "reps": 8, "rest_time": 90 },
                          { "weight_lbs": 25, "reps": 8, "rest_time": 90 }] } }
```

Order is a separate write. The group field does not decide who leads — index does, and it is its own `PATCH`. If the intended leader is not already first in the day, move it — and re-send the group tag afterwards so it names the new first member's `local_id`. A tag that names a member which is no longer first still reads as a group, but the head it points at is not the one that runs first.

Verify all three conditions after writing.

- All members share the same `numeric_superset`.
- Each non-final member has the intended rest on every set.
- All members have the same number of sets.

## 9. Endpoint reference

The following routes are available to personal access tokens. Paths start at `https://www.jefit.com`.

### Exercises

| Path | Methods | Usage |
| --- | --- | --- |
| `/api/v2/exercises` | `GET`, `POST` | List the library. Always send `limit`. Create a custom exercise with `POST`. |
| `/api/v2/user/exercises` | `GET` | List all your custom exercises. |
| `/api/v2/exercises/{id}` | `GET`, `DELETE` | Fetch an exercise or delete your own custom exercise. |

### Routines

| Path | Methods | Usage |
| --- | --- | --- |
| `/api/v2/user/routines` | `GET`, `POST` | List or create your routines. |
| `/api/v2/user/current-routine` | `GET`, `PUT` | Read or switch the active routine. |
| `/api/v2/routines` | `GET`, `POST` | List or create routines. |
| `/api/v2/routines/{id}` | `GET`, `PATCH`, `DELETE` | Read, edit or delete a routine. |
| `/api/v2/routines/{id}/days` | `GET`, `POST` | List or add days. |

To switch routines, send `{ "data": { "routine_id": "u_..." } }` with `PUT`. Only your own routines qualify. Success returns `204`. Apps pick up the change on the next sync unless a phone settings change syncs first. Switching to or from an Adaptive Plan leaves periodisation unchanged and does not trigger pending regeneration.

### Days and exercises

| Path | Methods | Usage |
| --- | --- | --- |
| `/api/v2/days/{id}` | `GET`, `PATCH`, `DELETE` | Read, edit or delete a day. |
| `/api/v2/days/{id}/day_exercises` | `GET`, `POST` | List or add exercises on a day. |
| `/api/v2/day_exercises/{id}` | `GET`, `PATCH`, `DELETE` | Read, edit or remove an exercise slot. |

For [supersets](#8-supersets), set `rest_time` on every member and preserve any intentional pauses.

### Sessions and logs

| Path | Methods | Usage |
| --- | --- | --- |
| `/api/v2/sessions` | `POST` | Start a session. |
| `/api/v2/sessions/{id}/logs` | `POST` | Attach a log using the global session ID. |
| `/api/v2/user/sessions` | `GET` | Filter by date range with `startDate` and `endDate`. Includes logs. |
| `/api/v2/user/exercises/{id}/logs` | `GET` | Filter one exercise by `start_date` and `end_date`. |
| `/api/v2/user/sessions/{local_id}` | `GET`, `PUT`, `DELETE` | Read, replace or delete a session using its local ID. |
| `/api/v2/logs/{log_id}` | `GET`, `PATCH`, `DELETE` | Read, edit or delete a log. |

**Workout writes require a personal access token.** Connected AI apps cannot write workout history through JEFIT sign-in.

### Progress

| Path | Methods | Usage |
| --- | --- | --- |
| `/api/v2/progressive-overload/setting` | `GET` | When `periodization_enabled` is active, the app sets weight and reps from the phase. |
| `/api/v2/benchmarks?chart=` | `GET` | Leaderboard charts use `1` for streak, `3` for points and `4` for community points. |

### Body stats

| Path | Methods | Usage |
| --- | --- | --- |
| `/api/v2/user/body-stats/history` | `GET` | Date range and goal row in member units (`unit_system`, `length_unit`). |
| `/api/v2/user/body-stats` | `POST` | One entry per calendar date. Duplicates return `409`. |
| `/api/v2/body-stats/{id}` | `PATCH` | Only supplied fields change. |

### Training notes

| Path | Methods | Usage |
| --- | --- | --- |
| `/api/v2/user/notes?start_date=&end_date=` | `GET` | Use `YYYY-MM-DD` over at most 366 days. Optional `exercise_id`. |
| `/api/v2/user/notes` | `PUT` | Supply `date`, `exercise_id` and `note`. Replaces text for that date and exercise. No emoji or backslashes. |
| `/api/v2/user/notes/{id}` | `DELETE` | The first app to sync deletes the note. |

Injury notes and audio cues are unavailable.

### Deletion and success codes

> **Permanent deletion** — Deletes reach your own training content and nothing else. There is no undo — no trash and no restore — so confirm with the user before removing anything you did not just create yourself. Deleting a routine takes its days and their exercises with it, and deleting a day takes its exercises.

Treat any `2xx` as success. Routine and day deletions return `200`. Day exercise, custom exercise, log and note deletions return `204`. A token cannot delete your account or create or revoke tokens.

## 10. Global and local IDs

| Field | Example | Meaning |
| --- | --- | --- |
| `id` | `"u_003922327403"` | Global ID used in most resource URLs. |
| `local_id` | `"u_000000000006"` | Prefixed ID within your account. |
| `numeric_local_id` | `6` | Unencoded local ID. |

A library routine has no `local_id` — it is `null` until you copy the routine and get your own. Library days and `day_exercises` do carry one.

The prefix says which table the row lives in: `d_` is ours (the exercise library, the pre-built routines), `u_` is yours. Two rows can share a number and differ only by prefix, so never pass a bare integer where a prefixed `id` belongs.

### Session and log IDs

Sessions, logs and sets do not follow this. They carry an integer `local_id`, and that integer is what the URL takes — hence `/v2/user/sessions/{local_id}` with a number, next to `/v2/routines/{id}` with `u_000000000123`. A log additionally carries `session_id` (global) beside `local_session_id` (yours). The two session routes take different numbers: `/v2/sessions/{id}/logs` wants the `id` the create returned, while `/v2/user/sessions/{local_id}` wants the local one. And on a session write, the day is its `numeric_day_id` (the day's local `id`) — sending the day's `u_` `id` stores a number nothing matches, so the session links to no day.

### Custom exercise IDs

Always write a custom exercise by its global `id`, but expect its local `id` back on some reads. This is the sharpest edge in the API, so read it twice:

```text
the exercise itself     id:          "u_000023628601"   <- fetch AND write with this
                        local_id:    "u_000000000001"
a log you write         exercise_id: "u_000023628601"   <- the id
GET /v2/logs/{id}       exercise_id: "u_000000000001"   <- the local_id
GET /v2/user/sessions   exercise_id: "u_000023628601"   <- the id
on a day_exercise       exercise_id: 1, is_system_exercise: false
```

These examples identify the same exercise. Use the global ID for `/v2/exercises/{id}` and when writing `exercise_id`. A local ID can resolve to the wrong exercise or return `404`. Unknown IDs and other users’ custom exercises also return `404`. Library exercises have identical global and local IDs, which can mask this bug.

Do not compute the mapping — ask for it. One call gives you both `ids` for the whole library plus every custom exercise you own, and you can cache it:

```text
GET /api/v2/exercises?select=id,local_id,name&limit=2000
```

```jsonl
{ "id": "u_000023628601", "local_id": "u_000000000001", "name": "Daffy" }
{ "id": "d_000000000002", "local_id": "d_000000000002", "name": "Bench Press" }
```

Build `local_id` → `id` from that once per session and look up whatever a log or a `day_exercise` hands you. Never construct an `id` by padding a number yourself: the width is not part of the contract, and for a `day_exercise` you would also have to guess the prefix from `is_system_exercise`.

## 11. Response fields

Most successful reads wrap their result in `data`. Benchmarks return four top-level fields. Some routine responses include additional metadata alongside `data`.

### Exercise

```text
id, local_id, numeric_local_id, name, description, body_parts[],
equipment[], input_format, type, difficulty, mechanics, unilateral,
nicknames[], tips, average_time, popularity, double_entered_weight,
sys_exercise_map_id, numeric_user_id, user,
media { image_urls[], gif_url, long_video_urls[],
        short_video_urls[], thumbnail_urls[] }
```

`popularity` and `double_entered_weight` return strings of digits. Only a single custom exercise fetched by ID includes `equipment_detail[]`.

Custom exercises have null values for `type`, `mechanics`, `difficulty`, `tips`, `nicknames` and `popularity`. Library exercises have null values for `user` and `numeric_user_id`.

### Routine, day, exercise slot and set

For endpoints that support `expand`, request nested collections explicitly. The two fixed-query routine endpoints always include them.

```text
routine       id, local_id, numeric_local_id, public_id, code, name,
              description, day_indexing_style, focus, difficulty, tags[],
              elite, supports_autoplay, contains_audio_tip, banner_url,
              popularity_rating, rating, number_of_ratings, views,
              downloads, review_status, public, last_updated, body_parts[],
              equipment_tag, main_body_part, main_equipment, day_count,
              days_per_week, days[], user

day           id, local_id, numeric_local_id, name, day_of_week, index,
              rest_day, estimated_duration, week, sort_order, user_id,
              day_exercises[]

day_exercise  id, local_id, numeric_local_id, body_part, rest_time,
              number_of_reps[], count, index, user_id, is_system_exercise,
              exercise_id, superset, numeric_superset,
              interval_time_enabled, interval { time, unit }, sets[]

set           id, local_id, user_id, day_exercise_id,
              numeric_day_exercise_id, index, type, weight_lbs, reps,
              rest_time, duration, is_default
```

`day_count` and `days_per_week` are the same field, and neither is a count. Both read one user-declared column that defaults to 0 and is never recomputed when days are added or removed, so a routine with ten days can report 0. Count `days[]` yourself.

Do not join a set to its `day_exercise` by `day_exercise_id` — it means a different thing per prefix. On your own `u_` routine it holds the parent's `local_id`. On a library `d_` routine it holds the parent's `id`. Match on the wrong one and you get nothing, silently. Sets already arrive nested under their `day_exercise`, so read them there. The same flip applies to a set's `local_id`, `user_id` and `is_default`, which are `null` on library sets.

### Session with nested logs

The ellipsis stands for the individual sets described below.

```text
{ "id": 1, "local_id": 1, "user_id": 123, "date": 1700000000,
  "edit_time": 1700000000, "day_id": "u_000000000045", "numeric_day_id": 45,
  "total_time": 3600, "workout_time": 3000, "rest_time": 600,
  "wasted_time": 0, "exercise_count": 5, "total_weight": 10000,
  "records_broken": 2, "mode": "traditional", "calories": 0,
  "avg_heart_rate": null, "unit_system": "imperial", "exertion": null,
  "logs": [ { "local_id": 1, "exercise_id": "d_000000000002",
              "session_id": 1, "local_session_id": 1, "date": 1700000000,
              "day_exercise_id": "u_000000000078", "day_item_id": 78,
              "record_type": "weight_and_reps", "superset": null,
              "is_system_exercise": true, "unit_system": "imperial",
              "cardio_local_id": null, "autoplay_generated": 0,
              "record": 225.0, "log_sets": [ ... ] } ] }
```

### Logged sets

Every `log_set` contains `local_id`, `exercise_log_id`, `index`, `type` and `date`. Set types include `default`, `drop`, `warm-up` and `failure`. Inapplicable fields are omitted.

| Record type | Applicable fields |
| --- | --- |
| `weight_and_reps` | `weight`, `reps`, `interval` |
| `reps` | `reps`, `interval` |
| `duration` | `duration` |
| `reps_and_duration` | `reps`, `duration` |
| `cardio` | `duration`, `calories`, `distance`, `speed`, `laps` |

`interval` is rest in seconds and is `null` when it was never recorded. record appears on a log only for `weight_and_reps` and reps. Note that a set uses `weight_lbs` while a `log_set` uses weight — both pounds.

### Leaderboard and routine metadata

`GET /v2/benchmarks?chart=` returns its own shape, and unwrapped: `has_more`, `in_top_benchmarks`, a `current_benchmark` object and a `benchmarks[]` leaderboard of `primary_value`, `secondary_value`, rank for you and your friends (members you follow who follow you back). Your own row also carries `user_id`, username, avatar. A friend's row never does, so a friend is a rank and a score, not a name.

For `GET /v2/routines/{id}`, check the top-level `unit_system` for the routine owner’s units and `access.permissions` for `view` and `edit` before writing. Both `GET /v2/user/routines` and `GET /v2/routines` include a top-level `total_count`.

## 12. Known limits and data loss risks

- **Progress** — Progress-index (NSPI) figures are not exposed yet. `/v2/benchmarks` is the social leaderboard, not your progress index.

- **Missing logs** — A log whose custom exercise was later deleted is omitted from `/v2/user/sessions` rather than marked. A session can therefore report fewer exercises than it contained.

- **Weight units** — weight is always in pounds, on both read and write, whatever units the account displays. Convert at your edges, not in the payload.

- **Session replacement** — To correct a session you can either overwrite it with `PUT /v2/user/sessions/{local_id}` — note a shorter logs array drops the surplus, so the overwrite is itself destructive — or remove it outright with `DELETE /v2/user/sessions/{local_id}`. Deleting a session takes its logs with it and also clears the progressive-overload data derived from those dates.

- **Custom exercise deletion** — Removing an exercise hides all its past logs from `/v2/user/sessions`. Check for training history before deleting duplicates.

- **Token management** — Token management itself is not token-reachable: you cannot mint or revoke a token using a token. Use this settings area.

- **Cached reads** — A successful delete can still be followed by a `200` read for a short period while caches settle. Do not retry the delete — it worked.

- **Token scope** — The token-create response echoes the scope it stored, so you can confirm what you made. A `null` scope means full own-account access, not “no access”.

## 13. MCP server design

Suggested tools for a server built on this API include the following.

| Purpose | Tools |
| --- | --- |
| Exercises | `search_exercises`, `create_custom_exercise` |
| Routine queries | `list_routines`, `get_routine`, `get_current_routine` |
| Programme changes | `create_plan`, `add_day`, `update_day_exercise`, `superset_group` |
| Workouts | `log_workout`, `get_sessions`, `get_session` |

A `superset_group` tool can take exercise slots in execution order and coordinate grouping, ordering, rest and equal set counts in one tool call. Default the pause between members to zero. Verify the [superset rules](#8-supersets) because invalid combinations can fail silently.

> **Token security** — Keep the token in your MCP server's environment, never in a prompt or a tool argument — it is a password to your training account and it is revocable from the tokens page if it leaks.

### Reporting issues to JEFIT

Email <support@jefit.com> with feedback. For failed calls, remove the `Authorization` header and any sensitive data before sharing the request and response. Revoke exposed tokens immediately. TestFlight and Google Play beta users can also post under **Discover → Beta Feedback**. All beta members can read that tab, so keep requests and tokens out of posts.
