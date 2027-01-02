"""Import Clockify time entries into ActivityWatch.

Clockify is a popular free time tracking tool with a REST API.
This tool fetches your time entries via the API and imports them
into ActivityWatch so you can combine Clockify history with AW data.

API docs: https://docs.clockify.me/
"""

import json
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Iterator, NoReturn, Optional

import requests
import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

app = typer.Typer(help="Import Clockify time entries into ActivityWatch")
console = Console()

API_URL = "https://{}.clockify.me/api/v1"
PAGE_SIZE = 1000
# A device of its own, so that the history never hides what ActivityWatch records.
HOST = "clockify"
# The Activity page shows a device only if it has a bucket of both types.
ENTRIES = (f"aw-import-clockify-window_{HOST}", "currentwindow")
ACTIVE = (f"aw-import-clockify-afk_{HOST}", "afkstatus")
CHUNK = 1000


class Region(str, Enum):
    """Where the workspace's data is stored; each region has its own address."""

    GLOBAL = "global"
    EU = "eu"
    US = "us"
    UK = "uk"
    AU = "au"


API_HOSTS = {
    Region.GLOBAL: "api",
    Region.EU: "euc1",
    Region.US: "use2",
    Region.UK: "euw2",
    Region.AU: "apse2",
}


class ClockifyClient:
    """Minimal Clockify API client."""

    def __init__(self, api_key: str, region: Region = Region.GLOBAL) -> None:
        self.url = API_URL.format(API_HOSTS[region])
        self.session = requests.Session()
        self.session.headers.update({"X-Api-Key": api_key})

    def _get(self, path: str, params: Optional[dict] = None) -> requests.Response:
        resp = self.session.get(f"{self.url}{path}", params=params or {}, timeout=60)
        resp.raise_for_status()
        return resp

    def _get_all(self, path: str, params: Optional[dict] = None) -> Iterator[dict]:
        """Yield the items of every page."""
        page = 1
        while True:
            resp = self._get(path, {**(params or {}), "page": page, "page-size": PAGE_SIZE})
            batch = resp.json() or []
            yield from batch
            # Clockify may send fewer items per page than asked, so a short page
            # is the last one only if the header doesn't say otherwise.
            last = resp.headers.get("Last-Page", str(len(batch) < PAGE_SIZE))
            if not batch or last.lower() == "true":
                return
            page += 1

    def get_user(self) -> dict:
        return self._get("/user").json()

    def get_workspaces(self) -> list[dict]:
        return self._get("/workspaces").json()

    def get_projects(self, workspace_id: str) -> dict[str, str]:
        """Return {projectId: projectName}, archived projects included."""
        path = f"/workspaces/{workspace_id}/projects"
        return {p["id"]: p["name"] for p in self._get_all(path)}

    def get_tags(self, workspace_id: str, archived: bool = False) -> dict[str, str]:
        """Return {tagId: tagName} of either the current or the archived tags."""
        path = f"/workspaces/{workspace_id}/tags"
        params = {"archived": str(archived).lower()}
        return {t["id"]: t["name"] for t in self._get_all(path, params)}

    def get_time_entries(
        self,
        workspace_id: str,
        user_id: str,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> list[dict]:
        params = {k: v for k, v in (("start", start), ("end", end)) if v}
        path = f"/workspaces/{workspace_id}/user/{user_id}/time-entries"
        return list(self._get_all(path, params))


def _parse_clockify_dt(s: str) -> datetime:
    """Parse Clockify ISO 8601 datetime to UTC datetime.

    Clockify returns strings like '2024-01-15T09:30:00Z'.
    """
    # Python <3.11: fromisoformat doesn't handle trailing Z
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def _format_duration(seconds: float) -> str:
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m"
    return f"{m}m {s}s"


def build_events(
    entries: list[dict],
    projects: dict[str, str],
    tags: dict[str, str],
) -> list[dict]:
    """Convert Clockify time entries to AW event dicts.

    Each event has:
      timestamp: UTC ISO datetime string
      duration:  float seconds
      data:      {app, title, billable, tags, type, clockify_id}

    The project is the "app", because the Activity page sums up by app and title.
    """
    events = []
    for entry in entries:
        interval = entry.get("timeInterval", {})
        start_str = interval.get("start")
        end_str = interval.get("end")

        # Skip running timers (no end) or malformed entries
        if not start_str or not end_str:
            continue

        try:
            start = _parse_clockify_dt(start_str)
            end = _parse_clockify_dt(end_str)
        except (ValueError, KeyError):
            continue

        duration = (end - start).total_seconds()
        if duration <= 0:
            continue

        project_id = entry.get("projectId") or ""
        tag_ids = entry.get("tagIds") or []

        events.append(
            {
                "timestamp": start.isoformat(),
                "duration": duration,
                "data": {
                    "app": projects.get(project_id, project_id) or "(no project)",
                    "title": entry.get("description") or "(no description)",
                    "billable": bool(entry.get("billable", False)),
                    "tags": ", ".join(tags.get(tid, tid) for tid in tag_ids),
                    "type": entry.get("type") or "REGULAR",
                    "clockify_id": entry["id"],
                },
            }
        )
    return events


def _start(event: dict) -> datetime:
    return datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))


def _key(event: dict) -> tuple:
    return _start(event), round(event["duration"]), json.dumps(event["data"], sort_keys=True)


def active_periods(events: list[dict]) -> list[dict]:
    """The time spent working (no breaks, holidays or time off), each moment once, as "not away" events."""
    periods: list[list[datetime]] = []
    for event in sorted(events, key=_start):
        if event["data"]["type"] != "REGULAR":
            continue
        start = _start(event)
        end = start + timedelta(seconds=event["duration"])
        if periods and start <= periods[-1][1]:
            periods[-1][1] = max(periods[-1][1], end)
        else:
            periods.append([start, end])
    return [
        {
            "timestamp": start.isoformat(),
            "duration": (end - start).total_seconds(),
            "data": {"status": "not-afk"},
        }
        for start, end in periods
    ]


class Bucket:
    def __init__(self, aw_host: str, name: str, bucket_type: str) -> None:
        self.url = f"{aw_host.rstrip('/')}/api/0/buckets/{name}"
        body = {"client": "aw-import-clockify", "type": bucket_type, "hostname": HOST}
        resp = requests.post(self.url, json=body, timeout=10)
        if resp.status_code != 304:  # 304: the bucket exists
            resp.raise_for_status()

    def events(self) -> list[dict]:
        resp = requests.get(f"{self.url}/events", params={"limit": -1}, timeout=300)
        resp.raise_for_status()
        return resp.json()

    def add(self, events: list[dict]) -> None:
        for i in range(0, len(events), CHUNK):
            requests.post(
                f"{self.url}/events", json=events[i : i + CHUNK], timeout=300
            ).raise_for_status()

    def delete(self, events: list[dict]) -> None:
        for event in events:
            requests.delete(f"{self.url}/events/{event['id']}", timeout=10).raise_for_status()


def _push_to_aw(events: list[dict], aw_host: str) -> tuple[int, int]:
    """Store the entries, and return how many were new and how many had changed."""
    bucket = Bucket(aw_host, *ENTRIES)
    stored = bucket.events()
    have = set(map(_key, stored))
    current = {_key(e): e for e in events}
    ids = {e["data"]["clockify_id"] for e in events}
    missing = [e for key, e in current.items() if key not in have]
    outdated = [
        e for e in stored if e["data"].get("clockify_id") in ids and _key(e) not in current
    ]
    # Add first: if this stops halfway, the next import removes what is outdated.
    bucket.add(missing)
    bucket.delete(outdated)

    active = Bucket(aw_host, *ACTIVE)
    wanted = active_periods(bucket.events())
    wanted_keys = set(map(_key, wanted))
    stored = active.events()
    have = set(map(_key, stored))
    active.add([e for e in wanted if _key(e) not in have])
    active.delete([e for e in stored if _key(e) not in wanted_keys])
    changed = {e["data"]["clockify_id"] for e in outdated}
    new = [e for e in missing if e["data"]["clockify_id"] not in changed]
    return len(new), len(changed)


def _fail(message: str) -> NoReturn:
    console.print(f"[red]{escape(message)}[/red]")
    raise typer.Exit(1)


def _fail_clockify(error: requests.RequestException) -> NoReturn:
    status = error.response.status_code if error.response is not None else None
    if status == 401:
        _fail(
            "Clockify refused the API key. Create one in Clockify's profile settings. If "
            "your workspace is stored in a region of its own, add --region, such as --region eu."
        )
    if status == 403:
        _fail(
            "Clockify doesn't let this API key read that workspace. The command workspaces "
            "lists yours; choose one with --workspace-id. If it is stored in a region of its "
            "own, add --region, too."
        )
    if status == 429:
        _fail(
            "Clockify allows no more requests for now. On its free plan that is 30 an hour, "
            "so try again in an hour. Nothing was imported."
        )
    _fail(f"Clockify could not be read: {error}")


def _load(
    api_key: str,
    region: Region,
    workspace_id: Optional[str],
    start: Optional[str],
    end: Optional[str],
) -> list[dict]:
    """Fetch the time entries of one workspace as ActivityWatch events."""
    client = ClockifyClient(api_key, region)
    try:
        user_id = client.get_user()["id"]
        if workspace_id is None:
            found = client.get_workspaces()
            if not found:
                _fail("This Clockify account has no workspace.")
            workspace_id = found[0]["id"]
            console.print(f"Workspace: [bold]{escape(found[0]['name'])}[/bold]")
            if len(found) > 1:
                console.print(
                    f"You have {len(found)} workspaces. To use another one, see the command "
                    "[bold]workspaces[/bold] and add --workspace-id."
                )
        console.print("[dim]Fetching projects, tags and time entries...[/dim]")
        projects = client.get_projects(workspace_id)
        entries = client.get_time_entries(workspace_id, user_id, start=start, end=end)
        tags = client.get_tags(workspace_id)
        used = {tid for entry in entries for tid in entry.get("tagIds") or []}
        if used - tags.keys():
            tags.update(client.get_tags(workspace_id, archived=True))
    except requests.RequestException as e:
        _fail_clockify(e)
    return build_events(entries, projects, tags)


API_KEY = typer.Option(..., envvar="CLOCKIFY_API_KEY", help="Clockify API key")
REGION = typer.Option(
    Region.GLOBAL, envvar="CLOCKIFY_REGION", help="Region of the workspace, if it has one"
)


@app.command()
def workspaces(
    api_key: str = API_KEY,
    region: Region = REGION,
) -> None:
    """List available Clockify workspaces and their IDs."""
    try:
        ws_list = ClockifyClient(api_key, region).get_workspaces()
    except requests.RequestException as e:
        _fail_clockify(e)

    table = Table(title="Clockify Workspaces")
    table.add_column("ID", style="dim")
    table.add_column("Name", style="bold")
    for ws in ws_list:
        table.add_row(ws["id"], escape(ws["name"]))
    console.print(table)


@app.command()
def preview(
    api_key: str = API_KEY,
    region: Region = REGION,
    workspace_id: Optional[str] = typer.Option(
        None, help="Workspace ID (the first one if omitted)"
    ),
    start: Optional[str] = typer.Option(
        None, help="Start filter (ISO 8601, e.g. 2024-01-01T00:00:00Z)"
    ),
    end: Optional[str] = typer.Option(None, help="End filter (ISO 8601)"),
    limit: int = typer.Option(20, help="Max entries to show"),
) -> None:
    """Preview Clockify time entries without importing."""
    events = _load(api_key, region, workspace_id, start, end)

    console.print(f"\nFound [bold]{len(events)}[/bold] importable time entries.\n")

    table = Table(title=f"Preview (first {min(limit, len(events))})")
    table.add_column("Date", style="cyan")
    table.add_column("Duration", style="green")
    table.add_column("Project", style="yellow")
    table.add_column("Title")
    table.add_column("Tags", style="blue")

    for ev in events[:limit]:
        ts = _start(ev).astimezone()
        table.add_row(
            ts.strftime("%Y-%m-%d %H:%M"),
            _format_duration(ev["duration"]),
            escape(ev["data"]["app"]),
            escape(ev["data"]["title"]),
            escape(ev["data"]["tags"]),
        )

    console.print(table)


@app.command()
def import_data(
    api_key: str = API_KEY,
    region: Region = REGION,
    workspace_id: Optional[str] = typer.Option(
        None, help="Workspace ID (the first one if omitted)"
    ),
    start: Optional[str] = typer.Option(
        None, help="Start filter (ISO 8601, e.g. 2024-01-01T00:00:00Z)"
    ),
    end: Optional[str] = typer.Option(None, help="End filter (ISO 8601)"),
    aw_host: str = typer.Option(
        "http://localhost:5600", help="ActivityWatch server URL"
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt"),
) -> None:
    """Import Clockify time entries into ActivityWatch."""
    events = _load(api_key, region, workspace_id, start, end)

    if not events:
        console.print("[yellow]No time entries found. Nothing to import.[/yellow]")
        raise typer.Exit()

    console.print(
        f"\nReady to import [bold]{len(events)}[/bold] time entries into ActivityWatch."
    )

    if not yes:
        typer.confirm("Proceed with import?", abort=True)

    try:
        new, changed = _push_to_aw(events, aw_host)
    except requests.ConnectionError:
        _fail(f"Cannot connect to ActivityWatch at {aw_host}. Is it running?")
    except requests.RequestException as e:
        _fail(f"The import failed: {e}")

    days = [_start(e).astimezone() for e in events]
    console.print(
        f"[green]{len(events)} time entries, {new} of them new and {changed} changed.[/green]"
    )
    console.print(
        f'In ActivityWatch, click Activity, choose the device "{HOST}", and go to a day '
        f"between {min(days):%Y-%m-%d} and {max(days):%Y-%m-%d}."
    )
