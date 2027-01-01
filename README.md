# aw-import-clockify

> **Nobody has tried this importer with a real Clockify account.** It reads the format that Clockify documents, at the right times. But the entries appear only on ActivityWatch's Timeline page, not on the Activity page, and importing twice stores everything twice.

Import [Clockify](https://clockify.me/) time entries into [ActivityWatch](https://activitywatch.net/).

Clockify is a popular free time tracker. This tool migrates your historical Clockify data into ActivityWatch using the Clockify REST API, so you can view all your time data in one place.

## What Gets Imported

Each Clockify time entry becomes an ActivityWatch event with:
- **title** — entry description
- **project** — project name (or "No project")
- **billable** — whether the entry is billable
- **tags** — comma-separated tag names

All events land in a single bucket: `aw-import-clockify`.

## Installation

```bash
uv tool install git+https://github.com/TimeToBuildBob/aw-import-clockify
```

Or with pip:
```bash
pip install git+https://github.com/TimeToBuildBob/aw-import-clockify
```

## Setup

1. Get your Clockify API key from [clockify.me/user/settings](https://clockify.me/user/settings)
2. Set it as an environment variable (or pass via `--api-key`):

```bash
export CLOCKIFY_API_KEY="your-api-key-here"
```

## Usage

### List your workspaces

```bash
aw-import-clockify workspaces
```

### Preview entries before importing

```bash
# Preview all entries (last 20 shown)
aw-import-clockify preview

# Preview from a specific date range
aw-import-clockify preview --start 2024-01-01T00:00:00Z --end 2024-12-31T23:59:59Z

# Preview from a specific workspace
aw-import-clockify preview --workspace-id 60123abc456def789012345
```

### Import into ActivityWatch

Make sure ActivityWatch is running, then:

```bash
# Import all entries (with confirmation prompt)
aw-import-clockify import-data

# Import without confirmation
aw-import-clockify import-data --yes

# Import a specific date range
aw-import-clockify import-data --start 2024-01-01T00:00:00Z --yes

# Import to a non-default AW host
aw-import-clockify import-data --aw-host http://localhost:5600 --yes
```

## How It Works

1. Fetches all time entries from Clockify's API (paginated, up to 1000 per page)
2. Resolves project and tag names for each entry
3. Creates an ActivityWatch bucket `aw-import-clockify`
4. Inserts all events in batches

Running timers (entries without an end time) are automatically skipped.

## Related Tools

Part of the ActivityWatch data portability hub:

- [aw-import-toggl](https://github.com/TimeToBuildBob/aw-import-toggl) — Import from Toggl Track
- [aw-import-rescuetime](https://github.com/TimeToBuildBob/aw-import-rescuetime) — Import from RescueTime
- [aw-import-manictime](https://github.com/TimeToBuildBob/aw-import-manictime) — Import from ManicTime
- **aw-import-clockify** — Import from Clockify ← you are here

## License

MIT
