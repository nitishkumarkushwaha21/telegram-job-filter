# Telegram Job Filter

A local app that reads Telegram referral channels you already belong to, splits messy posts into job cards, and shows only the ones that match your profile.

On my portfolio: [nitish-kumar-portfolio-six.vercel.app](https://nitish-kumar-portfolio-six.vercel.app/)

**Stack:** Python, Telethon (MTProto user API), FastAPI, SQLite, Jinja2.

Referral channels often bundle several jobs into one numbered post. The Bot API cannot read the history of those chats unless a bot is added and then waits for new messages. This app signs in as your own account, backfills history, and keeps watching. Nothing is forwarded or reposted. Messages, listings, and downloaded files stay on your machine.

## What I built

- Historical backfill and a live watcher on the same save path
- One Telegram post split into several job cards, with the raw text kept so listings can be rebuilt without calling Telegram again
- Filters applied when the dashboard is read (batch year, role keywords, CTC or stipend, recency), so a rule change does not require another crawl
- A single-flight lock so only one Telethon client uses the session file; a second fetch, watch, or download returns HTTP 409
- Media downloads whose paths must stay inside `downloads/`

Design notes and 30 interview-style questions grounded in this code are in [`questions.md`](questions.md).

## Not in this repository

`.env`, `*.session`, `data/jobs.db`, and `downloads/` stay on your machine. The session file is a logged-in Telegram account. The channel lists you actually use live in `channels.json` and `media_channels.json`, which are gitignored. Copy the example files to get started.

Licensed under [MIT](LICENSE).

## What you get

- Historical backfill and live collection from several job channels
- One Telegram post split into several job cards (a numbered “4 referrals” post becomes 4 listings)
- Structured fields: company, role, batch years, CTC, stipend, location, apply URL, apply email, requirements, responsibilities
- Per-channel filters: batch year, engineering role keywords, pay threshold, recency (2 / 7 / 14 days)
- A dashboard with channel tabs, apply buttons, and fetch / watch controls
- A media tab that indexes and downloads files from a separate channel list

## How this is possible

Telegram exposes two different APIs.

| API | Who it is | What it can read |
|-----|-----------|------------------|
| Bot API | A bot token from BotFather | Only chats the bot was added to, and only messages sent after the bot joined |
| MTProto user API | A normal user account | The same chats, history, and media that the logged-in user can already see in the Telegram app |

This project uses the user API through [Telethon](https://docs.telethon.dev/). Telethon speaks Telegram’s MTProto protocol. The credentials come from [my.telegram.org/apps](https://my.telegram.org/apps) (`api_id` and `api_hash`). Those values identify the *application*, not a bot. The first run asks for your phone number, the login code Telegram sends you, and a 2FA password if you have one. Telethon then writes a local `*.session` file. That file holds the authorization key, so later runs stay logged in.

After that, reading a channel is the same operation the official client performs when you open the chat:

1. `get_entity` / a dialog search resolves `@username`, a numeric chat id, or an exact private-group title into a Telegram peer.
2. `iter_messages(channel, limit=N)` pages backwards through history you are allowed to see.
3. `events.NewMessage` keeps a long-lived connection open and delivers new messages as Telegram pushes updates.
4. `download_media` fetches a file the same way the Telegram app would save it.

The account must already be a member of the channel or group. The app does not join chats, scrape the public web, or bypass Telegram’s access checks. If a channel has protected content, Telegram can refuse a download; those items are stored with status `error` instead of being treated as success.

One session can be used by one live client at a time. Fetch, watch, media scan, and media download all share `TELEGRAM_SESSION`, so the dashboard refuses to start a second Telegram client while another is running (HTTP 409).

Use this only for channels your account is allowed to read, and follow Telegram’s terms and the channel’s rules. The session file is equivalent to being logged in. Keep it private and out of git.

## Architecture

The process is a pipeline with two products (job listings and media files) sharing one Telegram login and one SQLite database.

```mermaid
flowchart LR
    subgraph telegram [Telegram]
        JobChats[Job channels]
        MediaChats[Media channels]
    end

    subgraph app [This process]
        Collector[app.collector]
        Media[app.media]
        PostParser[app.parser]
        ListingParser[app.listing_parser]
        DB[(SQLite jobs.db)]
        Filters[app.filters]
        Web[app.web FastAPI]
        Service[app.collector_service]
    end

    Config[channels.json and .env]
    MediaConfig[media_channels.json]
    Disk[downloads/]

    Config --> Collector
    Config --> Web
    MediaConfig --> Media
    JobChats --> Collector
    MediaChats --> Media
    Collector --> PostParser
    Collector --> ListingParser
    PostParser --> DB
    ListingParser --> DB
    Media --> DB
    Media --> Disk
    DB --> Filters
    Filters --> Web
    Web --> Service
    Service --> Collector
    Service --> Media
    User[Browser] --> Web
```

### Layers

| Layer | Module | Responsibility |
|-------|--------|----------------|
| Configuration | `app/config.py`, `channels.json`, `media_channels.json`, `.env` | API credentials, paths, per-channel filter defaults |
| Ingestion | `app/collector.py` | Telethon login, history backfill, live `NewMessage` handler |
| Coarse parse | `app/parser.py` | Best-effort salary, experience, role, location, links stored on the raw post |
| Listing parse | `app/listing_parser.py` | Split a post into blocks and extract company, role, batch, CTC, stipend, apply links |
| Media | `app/media.py` | Classify attachments, index them, download files to disk |
| Storage | `app/db.py` | Schema, inserts, listing replacement, media status |
| Matching | `app/filters.py` | Recency, batch, role keyword, and pay rules applied at read time |
| Orchestration | `app/collector_service.py` | Single-flight lock, in-process fetch, subprocess watcher |
| UI | `app/web.py`, `app/templates/`, `app/static/` | Dashboard, media page, JSON control API |

Job channels and media channels are separate config files on purpose. A video caption must not be parsed as a job, and a referral post must not be queued as a download.

### Job ingestion

```mermaid
sequenceDiagram
    participant UI as Dashboard
    participant API as FastAPI
    participant Svc as collector_service
    participant TG as Telethon
    participant Parse as listing_parser
    participant DB as SQLite

    UI->>API: POST /api/fetch?channel=jobs&limit=100
    API->>Svc: run_fetch
    Svc->>Svc: acquire lock, reject if busy
    Svc->>TG: client.start and iter_messages
    loop each message
        TG-->>Svc: Message
        Svc->>Parse: parse_job and parse_post_listings
        Parse-->>DB: INSERT post, replace listings
    end
    Svc-->>API: saved counts
    API-->>UI: JSON then page reload
```

`save_message` does four things for every non-empty message:

1. `parse_job` extracts coarse fields (salary range, years of experience, a role hint, a location hint, all URLs) onto the `posts` row.
2. `insert_post` writes the raw text. `UNIQUE(channel_id, message_id)` makes a repeat fetch update the existing row instead of duplicating it.
3. `parse_post_listings` splits the text into one or more listing blocks.
4. `replace_listings_for_post` deletes that post’s old listings and inserts the new ones. Re-fetching a message refreshes the cards after a parser change, and `python -m app.reparse` can do the same from stored text without calling Telegram again.

Watch mode is the same save path, driven by `events.NewMessage` instead of `iter_messages`. The dashboard starts it as a child process:

```text
python -m app.collector --backfill 50 --watch
```

A subprocess gets its own event loop and its own Telethon client. The web process only stores the PID and can terminate it. Fetch and media work run inside the web process via `asyncio.run`, because those calls are finite. A watcher has to stay connected, so it should not block a request thread for the life of the process.

### Why fetch endpoints are synchronous

FastAPI already runs an event loop for HTTP. `asyncio.run` cannot be called from a coroutine that is already inside a running loop. The fetch, scan, and download routes are plain `def` endpoints. FastAPI runs those in a worker thread, and that thread creates a short-lived event loop for Telethon, then closes it. The UI polls `GET /api/status` while the work runs.

The `threading.Lock` around the “is something already running?” check matters because two worker threads can hit `/api/fetch` at the same time. Without the lock, both could pass the busy check and open two clients on the same session file.

### Listing parse

Referral channels in this project post a repeating template:

```text
1) Company - Example
Role - SDE Intern
Batch - 2025 / 2026
CTC - 12-18 LPA
Location - Bangalore
...
How to Apply: https://...
```

`split_listings` cuts the post on numbered `N) Company -` markers, then on bare `Company -` lines. Each block is parsed with anchored regexes (`^Company\s*-`, `^Role\s*-`, `^CTC\s*-`, and so on). Batch years are pulled out as integers and stored as a JSON array. Compensation is either CTC in LPA or a monthly stipend (including “N Lakh/month”, converted to rupees). The first URL and the first email in the apply section become the apply actions on the card.

Posts that do not match the template are still stored as a single listing with whatever fields could be read. The raw block is kept so a later parser improvement can be replayed with `app.reparse`.

### Filter pipeline

Filters run when the dashboard is rendered, not when the message is saved. Storage keeps the full history. The query string decides what the current view shows.

```mermaid
flowchart TD
    Load[Load listings for the active channel key]
    RoleQ{Extra role search box?}
    Recency{Posted within N days?}
    Batch{Target year in batch_years?}
    Role{Role contains a keyword?}
    Pay{CTC max greater than threshold OR stipend max greater than threshold?}
    Card[Show card]

    Load --> RoleQ
    RoleQ -->|no match| Hide[Drop]
    RoleQ -->|ok| Recency
    Recency -->|no| Hide
    Recency -->|yes| Batch
    Batch -->|no| Hide
    Batch -->|yes| Role
    Role -->|no| Hide
    Role -->|yes| Pay
    Pay -->|no| Hide
    Pay -->|yes| Card
```

Each check can be turned off in the UI (`require_batch`, `require_role`, `require_pay`). Recency stays on. When a listing has a parsed CTC or stipend, pay uses a strict greater-than comparison: CTC must be above `min_ctc_lpa`, or stipend must be above `min_stipend_monthly`. A listing with no numeric pay (`unlisted`, or a line such as `CTC - Competitive`) passes the pay filter. Only a parsed amount below the threshold is dropped. Default presets come from that channel’s entry in `channels.json` (batch 2026, CTC above 10 LPA or stipend above ₹50,000/month, last 2 days, engineering keywords). Opening a tab with no query string applies those defaults. Changing a control puts the choice in the query string.

### Media path

```mermaid
sequenceDiagram
    participant UI as Media page
    participant Svc as collector_service
    participant TG as Telethon
    participant DB as media_items
    participant Disk as downloads/channel_key

    UI->>Svc: POST /api/media/scan
    Svc->>TG: iter_messages
    TG-->>DB: upsert kind, filename, size, caption
    UI->>Svc: POST /api/media/download
    Svc->>DB: rows not already complete on disk
    loop each pending file
        Svc->>TG: get_messages + download_media
        TG-->>Disk: file bytes
        Svc->>DB: status downloaded or error
    end
```

`classify_media` ignores link previews (`MessageMediaWebPage`) and buckets real attachments into `video`, `photo`, `pdf`, or `other`. Filenames are prefixed with the message date and id, and characters that are illegal on Windows are stripped. A file counts as complete when it exists, is non-empty, and is at least 98% of the size Telegram reported (the tolerance covers small metadata differences). Protected or missing messages are marked `error` with the exception text.

Opening a downloaded file goes through `GET /api/media/file/{id}`. The handler resolves the path and allows it only when it sits inside `DOWNLOADS_PATH`.

### Data model

```mermaid
erDiagram
    posts ||--o{ listings : "split into"
    posts {
        int id PK
        text channel_id
        text channel_key
        int message_id
        text posted_at
        text text
        text raw_json
        real salary_min_lpa
        real salary_max_lpa
        text role
        text location
    }
    listings {
        int id PK
        int post_id FK
        int message_id
        text company
        text role
        text batch_years
        text comp_type
        real ctc_max_lpa
        real stipend_max_monthly
        text apply_url
        text apply_email
        text raw_text
    }
    media_items {
        int id PK
        text channel_key
        int message_id
        text kind
        text filename
        text local_path
        text status
    }
```

`posts` is the immutable-ish archive of what Telegram sent. `listings` is the derived, replaceable view the dashboard reads. `media_items` is an independent table: job text and channel files do not share rows.

Constraints and indexes that matter:

- `UNIQUE(channel_id, message_id)` on `posts` — one row per Telegram message
- `UNIQUE(channel_key, message_id)` on `media_items` — scan is an upsert
- `idx_listings_posted_at`, `idx_posts_channel_key` — the dashboard always filters by channel and sorts by time
- `channel_key` was added after the first schema via `_ensure_column`, so existing databases gain the column on startup without a migration tool

`batch_years` is a JSON string such as `[2025, 2026]` because SQLite has no native integer-array type and a listing can match more than one graduating batch.

### Process and session model

```mermaid
flowchart TB
    Browser[Browser on 127.0.0.1:8000]
    Uvicorn[uvicorn app.web]
    Lock[threading.Lock single flight]
    Fetch[asyncio.run fetch or media]
    Watch[subprocess app.collector --watch]
    Session[job_filter_session file]
    DB[(data/jobs.db)]

    Browser --> Uvicorn
    Uvicorn --> Lock
    Lock --> Fetch
    Lock --> Watch
    Fetch --> Session
    Watch --> Session
    Fetch --> DB
    Watch --> DB
    Uvicorn --> DB
```

Only one of Fetch or Watch may hold the session. The status endpoint reports `fetch_running`, `watch_running`, the watcher PID, the last status line, and download progress (filename, index, bytes, percent).

### HTTP API

| Method | Path | Behavior |
|--------|------|----------|
| GET | `/` | Job dashboard for `?channel=` |
| GET | `/media` | Media browser for `?channel=&kind=` |
| POST | `/api/fetch` | Backfill one channel or all (`limit` capped at 500) |
| POST | `/api/watch/start` | Spawn the watcher (`backfill` capped at 500) |
| POST | `/api/watch/stop` | Terminate the watcher process |
| GET | `/api/status` | Busy flag, message, download progress |
| POST | `/api/media/scan` | Index recent media (`limit` capped at 5000) |
| POST | `/api/media/download` | Download by channel, kind, or item id |
| GET | `/api/media/file/{id}` | Stream a file that is already on disk |
| POST | `/api/media/open-folder` | Open the channel download folder (Windows `os.startfile`) |

A busy session returns **409 Conflict** with `{"ok": false, "error": "..."}`. Unknown media channels return 404. A file outside the downloads root returns 400 or 404.

## Requirements

- Python 3.10+ (the code uses `list[str]`, `int | None`, and `Path.is_relative_to`)
- A Telegram account that already has access to the channels
- API credentials from [https://my.telegram.org/apps](https://my.telegram.org/apps)
- Node.js is optional. It is only used by `npm run dev` to locate the virtualenv and start Python

Python dependencies (`requirements.txt`):

- `telethon` — MTProto client
- `python-dotenv` — `.env` loading
- `fastapi` + `uvicorn` — dashboard and control API
- `jinja2` — HTML templates

## Installation

From the project root:

```bash
python -m venv .venv
```

**Windows:**

```powershell
.venv\Scripts\activate
pip install -r requirements.txt
```

**Linux/macOS:**

```bash
source .venv/bin/activate
pip install -r requirements.txt
```

## Configuration

### 1. `.env`

Copy `.env.example` to `.env`:

```env
TELEGRAM_API_ID=123456
TELEGRAM_API_HASH=your_api_hash
TELEGRAM_SESSION=job_filter_session
DATABASE_PATH=data/jobs.db
DOWNLOADS_PATH=downloads
```

Optional global defaults. The dashboard prefers the per-channel values in `channels.json`:

```env
TARGET_BATCH=2026
MIN_CTC_LPA=10
MIN_STIPEND_MONTHLY=50000
DEFAULT_DAYS=2
MAX_DAYS=14
ROLE_KEYWORDS=sde,software engineer,backend engineer,...
```

`TELEGRAM_CHANNEL` is a legacy fallback used only when `channels.json` has no entries.

`DOWNLOADS_PATH` is where media files are saved (default `downloads/`). Each media channel gets a subdirectory, for example `downloads/lectures/`.

### 2. `channels.json`

Each object is one dashboard tab, one Telegram target, and that tab’s default filters:

```json
{
  "channels": [
    {
      "key": "jobs",
      "name": "Job referrals",
      "telegram": "@your_jobs_channel",
      "target_batch": 2026,
      "min_ctc_lpa": 10,
      "min_stipend_monthly": 50000,
      "default_days": 2,
      "max_days": 14,
      "role_keywords": ["sde", "software engineer", "backend engineer"]
    }
  ]
}
```

| Field | Meaning |
|-------|---------|
| `key` | Stable id used in URLs and `--channel` |
| `name` | Label on the tab |
| `telegram` | `@username`, exact chat title, or numeric id |
| `telegram_id` | Optional numeric id, used to map live updates back to a channel |
| `target_batch` | Graduating year that must appear in the listing |
| `min_ctc_lpa` | CTC must be strictly greater than this |
| `min_stipend_monthly` | Stipend must be strictly greater than this, in ₹/month |
| `default_days` | Recency applied when the tab is opened |
| `max_days` | Upper bound for the recency control |
| `role_keywords` | Substrings matched against the parsed role |

To add a channel, copy a block, change `key`, `name`, and `telegram`, restart the dashboard, and run a backfill.

### 3. `media_channels.json`

Kept separate so media captions are never parsed as jobs:

```json
{
  "channels": [
    {
      "key": "lectures",
      "name": "Lecture channel",
      "telegram": "@your_media_channel"
    }
  ]
}
```

`telegram` is the exact title, an `@username`, or a numeric chat id.

## Quick start

1. Copy `.env.example` to `.env` and fill in the API id and hash.
2. Copy `channels.example.json` to `channels.json` and `media_channels.example.json` to `media_channels.json`. Put in channels you already follow.
3. Activate the virtual environment.
4. Log in once and collect history:

   ```bash
   python -m app.collector --backfill 500
   ```

   The first run asks for your phone number in international format (`+91...`), the login code, and a 2FA password if enabled. A `.session` file is written in the project directory.

5. Start the dashboard:

   ```bash
   python -m app.web
   ```

   Or, if Node.js is installed:

   ```bash
   npm run dev
   ```

6. Open [http://127.0.0.1:8000](http://127.0.0.1:8000).

## Running the app

| Command | What it does |
|---------|----------------|
| `npm run dev` | Start the dashboard, preferring `.venv` |
| `npm run stop` | Free port 8000 |
| `npm run collect` | Backfill the last 500 messages from every job channel |
| `npm run watch` | Backfill 50, then keep watching |
| `npm run reparse` | Rebuild listings from stored post text |
| `python -m app.web` | Dashboard at http://127.0.0.1:8000 |
| `python -m app.collector --backfill 500` | Last 500 messages, all channels |
| `python -m app.collector --backfill 100 --channel jobs` | One channel |
| `python -m app.collector --watch` | Live updates until Ctrl+C |
| `python -m app.collector --backfill 50 --watch` | Recent posts, then live updates |
| `python -m app.media --scan 500` | Index media from the last 500 messages |
| `python -m app.media --download` | Download indexed files that are not complete on disk |
| `python -m app.media --download --kind video` | Videos only |
| `python -m app.reparse` | Rebuild listings after a parser change |

### Daily use

Start the dashboard (`npm run dev` or `python -m app.web`), then:

- **Fetch new jobs** pulls about the latest 100 posts for the active channel
- The refresh icon on a tab fetches that channel even if it is not the one you are viewing
- **Watch all channels** starts the background collector
- **Stop watching** terminates that process

Fetch and watch share one session, so they cannot run together. The same rule applies to media scan and download.

You can also run the collector in a second terminal and leave the dashboard as a read-only UI:

```powershell
# Terminal 1
python -m app.web

# Terminal 2
python -m app.collector --backfill 50 --watch
```

If Terminal 2 already holds the session, the dashboard fetch button will get a 409 until that process exits.

### Windows helper scripts

Run these from the project root with the virtual environment activated.

| Script | Command |
|--------|---------|
| `scripts\run_dashboard.bat` | `python -m app.web` |
| `scripts\run_backfill.bat` | `python -m app.collector --backfill 1000` |
| `scripts\run_watch.bat` | `python -m app.collector --watch` |

Shell equivalents live next to them (`run_dashboard.sh`, `run_backfill.sh`, `run_watch.sh`).

## Using the dashboard

[http://127.0.0.1:8000](http://127.0.0.1:8000)

Each tab is one `channels.json` entry. Switching tabs loads that channel’s listings and its default filters.

- **Recency pills** — 2 days, 7 days, or `max_days` (usually 14)
- **Batch year** — the listing’s batch list must include this year
- **Engineering roles** — role text must contain one of the channel keywords
- **Pay** — a parsed CTC above the channel minimum, or a parsed stipend above the channel minimum. Listings with no numeric pay still show
- **Role keyword** — optional extra substring on the role field. When this box is filled, it replaces the keyword list for that search
- **Reset to channel defaults** — drop the query string and restore the preset

Each card shows company, role, batch, pay, location, and an apply link or mailto button. **View details** expands the raw listing text.

The header counts are: listings stored for this channel, listings matching the current filters, and listings posted today (UTC date).

### Media tab

Open the media channel in the top nav, or go to [http://127.0.0.1:8000/media](http://127.0.0.1:8000/media).

- **Scan last 500** indexes attachments and does not download bytes yet
- **Download all** / **Download videos** fetches pending files into `downloads/<channel_key>/`
- Type pills filter the grid: All, Videos, PDFs, Photos, Other
- **Download** on a card fetches that one item
- **Open file** streams a file already marked `downloaded`
- **Open folder** opens the destination directory in Explorer on Windows

The page polls `/api/status` and shows filename and percent while a download is in progress. Scan and download use the same single-flight lock as job fetch.

## Project structure

```
telegram-job-filter/
├── app/
│   ├── collector.py          # Telethon backfill and live watch
│   ├── collector_service.py  # Lock, in-process jobs, watcher subprocess
│   ├── media.py              # Scan, classify, download
│   ├── listing_parser.py     # Split posts and extract listing fields
│   ├── parser.py             # Coarse fields stored on the raw post
│   ├── filters.py            # Batch, role, pay, recency
│   ├── channels.py           # channels.json loader
│   ├── db.py                 # Schema and queries
│   ├── web.py                # FastAPI routes
│   ├── reparse.py            # Rebuild listings from stored text
│   ├── config.py             # .env and paths
│   ├── templates/            # dashboard.html, media.html
│   └── static/               # style.css
├── tests/test_comp.py        # Compensation parse and pay-filter tests
├── channels.example.json     # Copy to channels.json
├── media_channels.example.json
├── scripts/                  # npm launcher, port killer, shell helpers
├── requirements.txt
├── package.json
├── .env.example
├── questions.md              # 30 SDE-1 questions with answers
├── LICENSE
└── README.md
```

`channels.json`, `media_channels.json`, `.env`, `*.session`, `data/jobs.db`, and `downloads/` are created locally and are not in git.

## Design choices worth knowing

- **Collect everything, filter on read.** A stricter parser or a looser salary rule should not require another Telegram crawl. Raw text is the source of truth; listings are a cache of the current parser.
- **Replace listings, do not patch them.** Deleting and reinserting a post’s cards is simpler than diffing blocks when the split rules change.
- **Personal scale.** One user, a handful of channels, and a local SQLite file. Filtering in Python is clear and fast enough. The same rules would move into SQL or a search index if the table grew to millions of rows.
- **Single session, explicit busy state.** Telegram will not reliably share one auth key across two concurrent clients. The lock and the 409 response make that constraint visible in the UI.
- **No accounts on the dashboard.** The server binds to `127.0.0.1`. It is a local tool, so there is no login wall in front of the job list.

## Limits

- Salary and role extraction are regexes aimed at one posting template. Unusual layouts land in `raw_text` with empty structured fields. They pass the pay filter when no amount was parsed, and they fail the role filter when a keyword is required and no role was read.
- The “fetched N posts” count includes messages that were refreshed, not only rows that were new, because a repeat save still returns the existing post id and rewrites listings.
- `open-folder` uses `os.startfile`, which is Windows-specific.
- Time comparisons use UTC. “Today” is the UTC date, which can differ from a local evening in India.
- Compensation parsing is covered by `python -m unittest tests.test_comp`. There is no background scheduler. Collection runs when you click fetch, start watch, or run the CLI.
