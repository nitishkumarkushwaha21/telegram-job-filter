# SDE-1 interview questions

Thirty questions about this repository, with answers you can say out loud. They assume you have read the code in `app/` and the architecture section of [README.md](README.md).

How to use them: answer in this order — what the code does, why it is shaped that way, what breaks if you change it. Name the module. Interviewers at SDE-1 level care more about clear tradeoffs than about memorizing every regex.

---

## 1. What problem does this project solve?

**Answer:** People who follow Telegram referral channels get long alert posts that mix several jobs, salary formats, and apply links. Scrolling and matching “batch 2026, engineering, CTC above 10 LPA, posted in the last two days” by hand does not scale across channels.

This app collects those messages with the user’s own Telegram login, stores the raw text, splits each post into structured listings, and renders a local dashboard that applies those filters. A second path indexes and downloads media from a different channel list. Data stays in `data/jobs.db` and `downloads/`. The app does not forward or repost messages.

---

## 2. How can a Python program read Telegram channels?

**Answer:** Telegram’s Bot API only sees chats a bot was added to, and only messages sent after the bot joined. Job channels here are groups the user already reads in the official app, including history.

The project uses Telethon, which speaks MTProto as a user client. `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` from [my.telegram.org/apps](https://my.telegram.org/apps) identify the application. The first `TelegramClient.start()` asks for the phone number, login code, and 2FA password, then writes a `*.session` file. After that, `iter_messages` reads history and `events.NewMessage` receives live updates for peers the account can already open.

The account must already be in the chat. `resolve_channel` looks up `@username`, a numeric id, or an exact dialog title. It does not join channels or bypass Telegram’s permissions.

---

## 3. Walk through “Fetch new jobs” from the button to the database.

**Answer:**

1. The dashboard JavaScript sends `POST /api/fetch?channel=<key>&limit=100`.
2. `api_fetch` in `app/web.py` clamps `limit` to 1–500 and calls `run_fetch`.
3. `collector_service.run_fetch` takes a `threading.Lock`. If a fetch or the watcher is already running, it returns an error and the route responds with HTTP 409.
4. Otherwise it sets `_fetch_task_running` and calls `asyncio.run(fetch_channels(...))`.
5. `fetch_channels` builds a `TelegramClient` with the shared session, calls `client.start()`, and for each selected channel runs `collect_channel`.
6. `collect_channel` resolves the chat, then `iter_messages(channel, limit=backfill)`.
7. Each message goes through `save_message`: coarse `parse_job`, `insert_post`, `parse_post_listings`, `replace_listings_for_post`.
8. The client disconnects in a `finally` block. The route returns `{ok, saved, total}`. The page reloads and `GET /` reads listings back through the filter functions.

---

## 4. Why are `posts` and `listings` two tables?

**Answer:** A Telegram message and a job opening are different grains. One message can contain four numbered referrals. The dashboard wants one card per opening, with company, batch, and an apply link. The collector wants one durable copy of the original text.

`posts` stores the message once, keyed by `(channel_id, message_id)`, plus coarse fields from `parser.py`. `listings` stores one row per parsed block, with a foreign key `post_id` and `ON DELETE CASCADE`. When the message is seen again, `replace_listings_for_post` deletes that post’s listings and inserts the newly parsed ones. The raw text remains, so `app.reparse` can rebuild cards after the regexes change without calling Telegram.

If everything lived in one table, either multi-job posts would be a single unsearchable blob, or re-parsing would risk losing the original message.

---

## 5. Explain the important SQLite constraints.

**Answer:**

- `posts`: `UNIQUE(channel_id, message_id)` so the same Telegram message cannot be inserted twice.
- `listings`: `FOREIGN KEY(post_id) REFERENCES posts(id) ON DELETE CASCADE`. Listings are derived. There is no unique key on a listing, because the writer always deletes and reinserts the set for a post.
- `media_items`: `UNIQUE(channel_key, message_id)` so a rescan upserts instead of duplicating files.
- Indexes on `posted_at`, `posts.channel_key`, `listings.post_id`, and media `channel_key` / `kind` match the access pattern: load one channel, sort by time, join listings to posts, filter media by type.

`connect()` runs `CREATE TABLE IF NOT EXISTS` and the index statements on every open, so a fresh machine creates the schema on first use.

---

## 6. What happens if the same message is fetched twice?

**Answer:** `insert_post` uses `INSERT OR IGNORE`. On a conflict `rowcount` is not 1, so the function selects the existing id, optionally backfills `channel_key` if it was missing, and returns that id. `save_message` still calls `replace_listings_for_post`, so the structured cards are refreshed from the current parser. The function returns `True` whenever a post id exists.

That means the “Backfill saved” / “Fetched N new posts” number counts messages that were processed, including ones that were already stored. A candidate should be able to point at `save_message` and say the counter is “handled”, not “inserted for the first time”.

Empty messages with no media return `False` and are skipped.

---

## 7. Why does filtering happen in Python instead of in SQL?

**Answer:** `fetch_listings` loads rows for one `channel_key`, ordered by `posted_at`. `matches_listing` then applies recency, batch membership, role substring, and an OR between CTC and stipend. Batch years are a JSON list. The pay rule is “CTC max strictly greater than X **or** stipend max strictly greater than Y”, and each predicate can be disabled from the query string.

That logic is easier to read and to unit-test as Python than as a SQL expression full of `json_each` and nullable comparisons. The data set is one person’s channels, so loading a channel into memory is cheap.

The tradeoff is real: every dashboard request reads all listings for that channel, then throws most of them away. At a much larger scale you would push recency and channel into the `WHERE` clause, store batch years in a side table, and keep only the odd predicates in Python.

---

## 8. Explain the pay, batch, and role rules precisely.

**Answer:** From `app/filters.py`:

- **Recency.** `posted_at` is parsed as ISO-8601. Naive timestamps are treated as UTC. The listing is kept when `posted_at >= now(UTC) - N days`. A missing or unparseable time fails the check.
- **Batch.** `matches_batch` is `target_year in batch_years`. The years were parsed from a line like `Batch - 2025 / 2026` into a list of integers. An empty list fails when the batch filter is on.
- **Role.** `matches_role` is true when any keyword is a substring of the lowercased role. Keywords are ordered so longer phrases such as `sde intern` are listed before `sde` in the default set, but the check is `any(...)`, so order does not change a boolean match. It would matter if you returned the first hit as a label.
- **Pay.** If `require_pay` is true, the listing passes when `ctc_max_lpa > min_ctc_lpa` or `stipend_max_monthly > min_stipend_monthly`. Equality does not pass. `None` does not pass. A 10 LPA role is hidden when the threshold is 10.

An extra role box in the UI is handled in `web.py`: if the user typed a string, that string must appear in the role, and `require_role` is turned off so the keyword list is not applied on top.

---

## 9. How does one post become several job cards?

**Answer:** `split_listings` in `app/listing_parser.py`:

1. If the text contains a numbered marker like `1) Company -`, it splits with a lookahead `(?=\n\d+\)\s*Company\s*-)` so the marker stays with the following block. Blocks that do not contain `Company -` are dropped. A leading alert line is stripped by `ALERT_LINE_RE`.
2. Otherwise, if there are bare `Company -` lines, it splits on those.
3. Otherwise the whole message is one block.

`parse_listing_block` then reads `Company`, `Role`, `Batch`, `Location`, CTC or stipend, the Requirements and Responsibilities sections, and the first URL and email, preferring the “How to Apply” / “Apply Link” tail. `parse_post_listings` maps that function over every block. All blocks share the parent message’s `posted_at` and `message_id`.

---

## 10. Why are there two parsers?

**Answer:** They serve two generations of the data model.

`app/parser.py` (`parse_job`) is a conservative, template-agnostic pass. It looks for salary-like numbers, years of experience, a role hint from a fixed list, a city from a fixed list, and every URL. Those fields are columns on `posts`. The comment in that file says the raw text is kept so the parser can be upgraded without recollecting.

`app/listing_parser.py` understands the actual referral template (`Company -`, `CTC - 12-18 LPA`, `Stipend - 1 Lakh/month`). Its output is what the dashboard filters and displays.

The dashboard does not read `posts.salary_max_lpa` for the pay filter. It reads `listings.ctc_max_lpa` and `listings.stipend_max_monthly`. A strong answer mentions that the coarse columns can drift from the listing columns, and that `reparse` rebuilds only listings.

---

## 11. What does `python -m app.reparse` do?

**Answer:** It loads every row from `posts` (`id`, `message_id`, `posted_at`, `text`), runs `parse_post_listings` on the stored text, and calls `replace_listings_for_post`. If a default channel exists, it first stamps `channel_key` onto posts that have none, so older rows show up under the first tab.

No Telegram connection is opened. That is the point of keeping `posts.text`. After you fix a regex, you reparse locally. Listings that the new parser no longer emits are removed, because replace deletes the old set first. Coarse columns on `posts` are left as they were at insert time.

---

## 12. How are private groups resolved when there is no `@username`?

**Answer:** `resolve_channel` tries `client.get_entity(target)` first. That works for `@username`, a public link, and many numeric ids. On `ValueError` or `TypeError` it scans `iter_dialogs()` and keeps entities whose display name equals the target, case-insensitive, after strip.

One match is returned. Several matches raise an error telling you to put a numeric chat id in `channels.json`, because two groups can share a title. Zero matches raise an error that lists the accepted forms: `@username`, numeric id, or the exact title from your chat list.

The user must already have the dialog. The scan does not search global Telegram.

---

## 13. Why can’t fetch and watch run at the same time?

**Answer:** Both use the same Telethon session name (`TELEGRAM_SESSION`, default `job_filter_session`). A session file contains the authorization key, and Telethon stores it in SQLite. Two processes updating that file, or two clients receiving updates for one key, conflict: you get “database is locked” or a dropped authorization.

`collector_service` tracks two kinds of work. In-process fetch, media scan, and media download set `_fetch_task_running`. Watch is a `subprocess.Popen` of `python -m app.collector --watch`, tracked in `_watch_proc`. `get_status` treats the watcher as running while `poll()` is `None`. `_busy_error` rejects a new start when either flag is set, and the HTTP layer turns that into 409.

The UI copy tells the user to wait. That is an operational constraint of one user session, not an accident of the button layout.

---

## 14. Why is the watcher a subprocess?

**Answer:** Watch mode calls `client.run_until_disconnected()`, which blocks until the connection ends. The dashboard request that started it must return immediately so the browser can show “Stop watching”.

A background thread inside Uvicorn could do that, but it would share the process with request workers and with `asyncio.run` loops created for fetch. Telethon clients are bound to the loop they were started on. A dedicated process gives the watcher its own interpreter, its own event loop, and a PID the parent can `terminate()` or `kill()`. On Windows the child is started with `CREATE_NEW_PROCESS_GROUP` so the parent can signal that group.

`stop_watch` calls `terminate()`, waits up to 10 seconds, then `kill()`. Fetch stays in-process because it is bounded: connect, read N messages, disconnect, return JSON.

---

## 15. What race does the lock in `collector_service` prevent?

**Answer:** The fetch routes are synchronous `def` functions. FastAPI runs them in a thread pool. Two clicks, or a fetch click and a media scan click, can enter `run_fetch` and `run_media_scan` on two threads.

The check-then-set of `_fetch_task_running` is not atomic by itself. Both threads can observe “not busy” and both call `asyncio.run` on the same session. The `with _lock:` block makes “read status, mark busy” one critical section. The flag is cleared in `finally`, including when Telethon raises.

The watcher start uses the same lock so it cannot spawn while a fetch flag is true, and a fetch cannot start while it is deciding to spawn.

This is a single-process lock. It does not coordinate with a collector you started yourself in another terminal. That external process still holds the session, and the in-app client will fail when it tries to open the session file.

---

## 16. Why do the fetch routes call `asyncio.run` instead of being `async def`?

**Answer:** Uvicorn already has a running event loop. `asyncio.run` creates a new loop, runs the coroutine, and closes the loop. Calling it from an `async def` endpoint raises “asyncio.run() cannot be called from a running event loop”.

A sync endpoint is executed in a worker thread, which has no running loop, so `asyncio.run(fetch_channels(...))` is legal there. Telethon’s client is created and closed inside that temporary loop.

The cost is that the worker thread is blocked for the whole backfill. That is acceptable for a local single-user app. A production service would use one long-lived client on the main loop, or a queue and a worker process, and would not block a web worker on Telegram I/O.

---

## 17. When does this API return 409, and why that status?

**Answer:** 409 Conflict means the request is understood but conflicts with the current state of the resource. Here the conflicting state is “the Telegram session is already checked out”.

`/api/fetch`, `/api/watch/start`, `/api/watch/stop`, `/api/media/scan`, and `/api/media/download` return 409 when `ok` is false. Typical reasons: a fetch is running, the watcher is running, or stop was called when no watcher exists. The body is `{ok: false, error: "..."}`. Success is 200 with `{ok: true, ...}`.

404 is used when the media channel or file does not exist. 400 is used when an open-folder path escapes the downloads root. 500 is used when the HTML pages have no channel config at all.

Using 409 instead of 500 lets the frontend show the error string without treating a busy session as a crash.

---

## 18. How does the dashboard choose default filters versus the user’s filters?

**Answer:** `channels.json` stores `target_batch`, `min_ctc_lpa`, `min_stipend_monthly`, `default_days`, `max_days`, and `role_keywords` per channel. `GET /` looks at the query string.

`use_defaults` is true when none of `days`, `batch`, `require_pay`, `require_role`, `require_batch`, or `role` is present. In that case the page uses the channel preset and turns batch, role, and pay filters on. If any of those keys is present, each control is read from the query. `days` is clamped to `1 .. max_days`.

Checkboxes need care because an unchecked box is omitted from the query. `qbool` treats missing values as true when the form is using defaults, and reads `1/true/yes/on` otherwise. The template must submit an explicit value when a box is unchecked, or a missing key would look like “default on”. The helper `_query_present` is what distinguishes “user opened the tab” from “user submitted the form”.

Switching channel tabs loads a different `ChannelConfig`, so the same batch number can mean different defaults on different tabs.

---

## 19. How are batch years stored, and what are the edge cases?

**Answer:** `_parse_batch_years` splits the raw “Batch - …” line on `/`, `,`, `&`, and whitespace, and keeps tokens that are four-digit years (`20xx` or any 4-digit number). Duplicates are removed and the list is sorted. `batch_years_to_json` stores `json.dumps(years)` in a `TEXT` column. `batch_years_from_json` parses it back and returns `[]` on null, invalid JSON, or bad types.

Edge cases an interviewer may poke at:

- `Batch - 2026 passouts` still yields `[2026]` because the year token matches.
- `2026-2027` does not split on `-`, so a range written with a hyphen can be missed. The splitter only breaks on `/,&` and whitespace.
- A listing with no batch line fails `require_batch`.
- Filtering is membership, not “closest year”. Target 2026 does not match a listing that only says 2025.

---

## 20. Which indexes matter, and which queries use them?

**Answer:**

- `idx_posts_channel_key` supports `fetch_listings`, which joins `listings` to `posts` and filters `p.channel_key = ?`.
- `idx_listings_posted_at` and `idx_listings_post_id` support the sort and the join.
- `idx_media_channel`, `idx_media_kind`, and `idx_media_posted_at` support the media grid.

`UNIQUE(channel_id, message_id)` is an index as well as a constraint. `insert_post` and `get_post_id` look up by that pair.

SQLite will only use an index when the planner thinks it is cheaper. For a few thousand personal rows, a full scan is still fast. The indexes document the intended access path and protect you if one channel grows. A candidate should not claim the pay filter uses `idx_posts_salary`: the dashboard filters CTC on the listing objects in Python, and that salary index is on the coarse `posts` columns.

---

## 21. How does the schema change without Alembic or migrations?

**Answer:** `SCHEMA` is applied with `CREATE TABLE IF NOT EXISTS` and `CREATE INDEX IF NOT EXISTS` every time `connect()` runs. That creates missing tables and indexes. It does not add a column to a table that already exists, because `CREATE TABLE IF NOT EXISTS` is a no-op when the table is present.

`channel_key` was added later. `_ensure_column` runs `PRAGMA table_info(posts)` and, if the name is absent, `ALTER TABLE posts ADD COLUMN channel_key TEXT`. The index on that column is created afterward. Startup also calls `backfill_channel_keys` so old rows are tagged with the default channel and show up in the first tab.

This is fine for additive, nullable columns on a local file. It does not handle renames, type changes, or backfills that need application logic beyond a single `UPDATE`. Those would need an explicit migration.

---

## 22. How is the media pipeline different from the job pipeline?

**Answer:**

| | Jobs | Media |
|--|------|--------|
| Config | `channels.json` | `media_channels.json` |
| Entry | `app.collector` | `app.media` |
| What is kept | Message text and parsed listings | Attachment metadata and a local file |
| Table | `posts`, `listings` | `media_items` |
| Telegram calls | `iter_messages`, `NewMessage` | `iter_messages` to index, later `get_messages` + `download_media` |
| Idempotency | `INSERT OR IGNORE` on the message, replace listings | `ON CONFLICT` upsert; skip files that are already complete |

They share the session, the single-flight lock, and `resolve_channel`. They do not share parsing. A video caption is stored on `media_items.caption` and is never passed to `parse_post_listings`. Link-preview cards (`MessageMediaWebPage`) are ignored so a message that only contains a URL is not treated as a downloadable file.

Scan and download are separate steps so you can see the catalog before pulling potentially large videos.

---

## 23. How are download filenames made safe?

**Answer:** `sanitize_filename` replaces characters in `[<>:"/\\|?*]` and ASCII control characters with `_`, strips trailing dots and spaces, caps the length at 180, and falls back to `"file"`. The stored name is `{YYYY-MM-DD}_{message_id}_{original}`.

That matters on Windows, where those characters are illegal, and it prevents a Telegram filename of `..\..\something` from escaping the channel directory when the name is joined under `downloads/<channel_key>/`. The date and message id keep two files that share an original name from overwriting each other.

The upsert preserves `filename` when `status` is already `downloaded`, so a later scan does not rename a file that is already on disk.

---

## 24. How does file download serving avoid path traversal?

**Answer:** `GET /api/media/file/{item_id}` loads the row, requires `status == downloaded` and a `local_path`, resolves that path, and resolves `DOWNLOADS_DIR`. `Path.is_relative_to` rejects a path outside the downloads root, including one that uses `..`. Missing files return 404. The response is a `FileResponse` with the stored filename and MIME type.

`POST /api/media/open-folder` builds `DOWNLOADS_DIR / channel_key`, resolves it, and applies the same `is_relative_to` check before `os.startfile`. A `key` containing `..` cannot open an arbitrary directory.

Both checks use the resolved path, so symlinks that point outside the root also fail the relative check. The server binds to `127.0.0.1`, which limits who can request the route, but the path check is still required because the path is data that originated outside the process.

---

## 25. When is a downloaded file treated as complete?

**Answer:** `file_is_complete` returns true when `local_path` is a non-empty file. If Telegram reported a size, the file must be at least 98% of that size. The tolerance exists because the byte count Telethon reports and the size on disk can differ slightly. A clearly truncated file fails the check, is deleted at the start of the next attempt (`unlink` when the partial file is incomplete), and is downloaded again.

If `download_media` returns a path that still fails this check, the code raises and `mark_media_error` stores the message. The usual cause is protected content: Telegram lets you see the message and refuses the file. The UI shows `error` and `error_text` instead of pretending the file exists.

Already-complete files increment `skipped` and, if the row was not marked downloaded, get repaired with `mark_media_downloaded`.

---

## 26. How does download progress reach the browser?

**Answer:** Telethon’s `download_media(..., progress_callback=progress)` calls back with bytes received and total. The callback throttles updates to about four per second (`0.25s`), always lets the final byte count through, and builds a dict: message, filename, item id, index, total files, received, complete, percent.

That dict is handed to `on_progress`, which is `_set_progress` in the collector service. It stores the dict in a module-level `_progress` and copies the message into `last_message`. `GET /api/status` returns it. The media page polls that endpoint and renders the line.

The throttle matters because a large video would otherwise update the status on every chunk and spend more time in Python than on the socket. Progress lives in process memory. A restart clears it. It is not written to SQLite.

---

## 27. What is the session file, and how should you treat it?

**Answer:** `TelegramClient(SESSION, API_ID, API_HASH)` creates `<SESSION>.session` (and sometimes a `-journal` file) in the working directory. It is a small SQLite database holding the auth key and related MTProto state. Anyone who has that file plus the API id and hash can act as the logged-in user until the session is revoked in Telegram’s settings.

Operational rules:

- Do not commit it. It belongs next to `.env` in gitignore.
- Do not log its contents.
- One live client at a time, which is why the app has the busy lock.
- Deleting it forces a new phone login. It does not delete `jobs.db`.
- `api_hash` is an application secret. The session is a user secret. Both are sensitive, for different reasons.

The dashboard itself has no user accounts because it listens on localhost. The sensitive boundary is the session file and the Telegram account, not the job list.

---

## 28. What do the npm scripts actually run?

**Answer:** `package.json` does not implement the app in JavaScript. `npm run dev` runs `node scripts/run.cjs app.web`. `run.cjs` looks for `.venv/Scripts/python.exe` on Windows or `.venv/bin/python` elsewhere, falls back to `python` / `python3`, and spawns `python -m <module>` with the remaining arguments and `stdio: inherit`. The child exit code becomes the Node exit code.

`npm run stop` runs `scripts/kill-port.cjs 8000`, which parses `netstat -ano` for `LISTENING` on that port and `taskkill`s those PIDs (or `lsof` and `kill` on Unix). `collect`, `watch`, and `reparse` are the same launcher with different modules.

This exists so a person who thinks in `npm run dev` can start a Python app without activating the virtualenv by hand. Node is not on the request path.

---

## 29. Where would you add a “location contains Bangalore” filter?

**Answer:** Follow the existing filter shape so the change stays consistent.

1. **Predicate.** Add something like `matches_location(location, query)` in `app/filters.py`, next to `matches_role`. Keep it pure: no database, no FastAPI.
2. **Call site.** Thread a `location` argument through `matches_listing`, and pass it from the loop in `app/web.py` where `require_pay` and `role` are already applied.
3. **HTTP.** Add a query parameter on `GET /`, include it in the `use_defaults` key list, and put the current value in the template context.
4. **UI.** Add an input on `dashboard.html` that submits with the other filter controls and is preserved when switching recency pills.
5. **Config, only if it should be a channel default.** Add a field on `ChannelConfig` and in `channels.json`. A free-text box does not need a config field.
6. **Do not re-collect.** `location` is already a column on `listings`, filled by `LOCATION_RE`. Old rows that parsed a location keep working. Rows that failed to parse need a parser tweak plus `python -m app.reparse`.

Mention the test you would want: a listing with `Location - Bengaluru` does not match the substring `bangalore` unless you normalize aliases. The coarse parser in `parser.py` maps both words, but the listing parser stores the raw location line. The dashboard should use the listing field, so alias handling belongs in the new predicate or in `listing_parser`.

---

## 30. What are the main limitations, and what would you change first?

**Answer:** Speak about limits that are visible in the code, then one change with a reason.

**Limits**

- Parsing is regexes for one channel template. A different layout becomes a listing with null company, role, or pay, and then disappears when those filters are on.
- The fetch counter reports processed messages, including refreshes.
- Filtering loads every listing for the channel on each page view.
- One Telethon session means no parallel fetch and watch, and a collector started outside the app is invisible to the lock.
- “Today” and recency use UTC, so late evening IST can fall on the next UTC date.
- `open-folder` depends on Windows `os.startfile`.
- There is no automated test suite around `split_listings`, `matches_pay`, or the path check.
- The web process blocks a worker thread for the entire Telegram call.

**First change I would make**

Add tests for the pure functions before changing architecture. `split_listings`, `_parse_comp`, `matches_listing`, `sanitize_filename`, and `file_is_complete` have no I/O. A table of real anonymized posts versus expected cards would lock the parser in place. After that, the highest-value product change is a small alias and format layer (Bengaluru/Bangalore, hyphenated batch ranges) plus reparse, because missed fields silently hide jobs behind the pay and batch filters.

A larger redesign — a job queue, one long-lived Telethon client, SQL-side filtering — is justified only if this stops being a single local user. For the current design, correctness of the parser and an explicit busy session matter more than throughput.

---

## Quick map if the interviewer says “open the file”

| They ask about | Open |
|----------------|------|
| Login, backfill, live updates | `app/collector.py` |
| Busy lock, watcher process | `app/collector_service.py` |
| Routes and filter wiring | `app/web.py` |
| Pay, batch, recency | `app/filters.py` |
| Splitting a post | `app/listing_parser.py` |
| Coarse salary and role hints | `app/parser.py` |
| Tables, upsert, media status | `app/db.py` |
| Downloads and protected content | `app/media.py` |
| Channel presets | `channels.json`, `app/channels.py` |
| Rebuild without Telegram | `app/reparse.py` |
