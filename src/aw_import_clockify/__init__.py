"""Import Clockify time entries into ActivityWatch.

Clockify is a popular free time tracking tool with a REST API.
This tool fetches your time entries via the API and imports them
into ActivityWatch so you can combine Clockify history with AW data.

API docs: https://clockify.me/developers-api
"""

from datetime import datetime, timezone
from typing import Optional

import requests
import typer
from rich.console import Console
from rich.table import Table

app = typer.Typer(help="Import Clockify time entries into ActivityWatch")
console = Console()

CLOCKIFY_API = "https://api.clockify.me/api/v1"
BUCKET_ID = "aw-import-clockify"
PAGE_SIZE = 1000  # max allowed by Clockify API


class ClockifyClient:
    """Minimal Clockify API client."""

    def __init__(self, api_key: str) -> None:
        self.session = requests.Session()
        self.session.headers.update({"X-Api-Key": api_key})

    def _get(self, path: str, params: Optional[dict] = None) -> object:
        resp = self.session.get(f"{CLOCKIFY_API}{path}", params=params or {})
        resp.raise_for_status()
        return resp.json()

    def get_user(self) -> dict:
        return self._get("/user")  # type: ignore[return-value]

    def get_workspaces(self) -> list[dict]:
        return self._get("/workspaces")  # type: ignore[return-value]

    def get_projects(self, workspace_id: str) -> dict[str, str]:
        """Return {projectId: projectName} mapping."""
        result = {}
        page = 1
        while True:
            batch = self._get(
                f"/workspaces/{workspace_id}/projects",
                {"page": page, "page-size": PAGE_SIZE},
            )
            batch = batch or []  # type: ignore[operator]
            for p in batch:  # type: ignore[union-attr]
                result[p["id"]] = p["name"]
            if len(batch) < PAGE_SIZE:  # type: ignore[arg-type]
                break
            page += 1
        return result

    def get_tags(self, workspace_id: str) -> dict[str, str]:
        """Return {tagId: tagName} mapping."""
        result = {}
        page = 1
        while True:
            batch = self._get(
                f"/workspaces/{workspace_id}/tags",
                {"page": page, "page-size": PAGE_SIZE},
            )
            batch = batch or []  # type: ignore[operator]
            for t in batch:  # type: ignore[union-attr]
                result[t["id"]] = t["name"]
            if len(batch) < PAGE_SIZE:  # type: ignore[arg-type]
                break
            page += 1
        return result

    def get_time_entries(
        self,
        workspace_id: str,
        user_id: str,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> list[dict]:
        """Fetch all time entries (paginated)."""
        entries = []
        page = 1
        while True:
            params: dict = {"page": page, "page-size": PAGE_SIZE}
            if start:
                params["start"] = start
            if end:
                params["end"] = end
            batch = self._get(
                f"/workspaces/{workspace_id}/user/{user_id}/time-entries",
                params,
            )
            batch = batch or []  # type: ignore[operator]
            entries.extend(batch)  # type: ignore[union-attr]
            if len(batch) < PAGE_SIZE:  # type: ignore[arg-type]
                break
            page += 1
        return entries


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
      data:      {title, project, billable, tags}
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
                    "title": entry.get("description") or "",
                    "project": projects.get(project_id, "No project"),
                    "billable": bool(entry.get("billable", False)),
                    "tags": ", ".join(tags.get(tid, tid) for tid in tag_ids),
                },
            }
        )
    return events


def _push_to_aw(events: list[dict], aw_host: str) -> None:
    """Create AW bucket and insert events."""
    base = aw_host.rstrip("/")
    # Create bucket (idempotent — AW returns 200 or 304 if already exists)
    requests.post(
        f"{base}/api/0/buckets/{BUCKET_ID}",
        json={
            "id": BUCKET_ID,
            "type": "app.active",
            "client": "aw-import-clockify",
            "hostname": "import",
        },
        timeout=10,
    ).raise_for_status()

    # Insert in batches of 1000
    batch_size = 1000
    for i in range(0, len(events), batch_size):
        requests.post(
            f"{base}/api/0/buckets/{BUCKET_ID}/events",
            json=events[i : i + batch_size],
            timeout=30,
        ).raise_for_status()


def _resolve_workspace(
    api_key: str, workspace_id: Optional[str]
) -> tuple["ClockifyClient", str, str]:
    """Initialize client, resolve workspace ID and user ID."""
    client = ClockifyClient(api_key)

    try:
        user = client.get_user()
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code == 401:
            console.print("[red]Invalid API key. Get yours at clockify.me/user/settings[/red]")
        else:
            console.print(f"[red]API error: {e}[/red]")
        raise typer.Exit(1)

    user_id: str = user["id"]

    if workspace_id is None:
        ws_list = client.get_workspaces()
        if not ws_list:
            console.print("[red]No workspaces found.[/red]")
            raise typer.Exit(1)
        workspace_id = ws_list[0]["id"]
        console.print(
            f"Using workspace: [bold]{ws_list[0]['name']}[/bold] ({workspace_id})"
        )

    return client, workspace_id, user_id


@app.command()
def workspaces(
    api_key: str = typer.Option(
        ..., envvar="CLOCKIFY_API_KEY", help="Clockify API key"
    ),
) -> None:
    """List available Clockify workspaces and their IDs."""
    client = ClockifyClient(api_key)
    try:
        ws_list = client.get_workspaces()
    except requests.HTTPError:
        console.print("[red]Failed to fetch workspaces. Check your API key.[/red]")
        raise typer.Exit(1)

    table = Table(title="Clockify Workspaces")
    table.add_column("ID", style="dim")
    table.add_column("Name", style="bold")
    for ws in ws_list:
        table.add_row(ws["id"], ws["name"])
    console.print(table)


@app.command()
def preview(
    api_key: str = typer.Option(
        ..., envvar="CLOCKIFY_API_KEY", help="Clockify API key"
    ),
    workspace_id: Optional[str] = typer.Option(
        None, help="Workspace ID (auto-detected if omitted)"
    ),
    start: Optional[str] = typer.Option(
        None, help="Start filter (ISO 8601, e.g. 2024-01-01T00:00:00Z)"
    ),
    end: Optional[str] = typer.Option(None, help="End filter (ISO 8601)"),
    limit: int = typer.Option(20, help="Max entries to show"),
) -> None:
    """Preview Clockify time entries without importing."""
    client, wid, uid = _resolve_workspace(api_key, workspace_id)

    console.print("[dim]Fetching projects and tags...[/dim]")
    projects = client.get_projects(wid)
    tags = client.get_tags(wid)

    console.print("[dim]Fetching time entries...[/dim]")
    entries = client.get_time_entries(wid, uid, start=start, end=end)
    events = build_events(entries, projects, tags)

    console.print(f"\nFound [bold]{len(events)}[/bold] importable time entries.\n")

    table = Table(title=f"Preview (first {min(limit, len(events))})")
    table.add_column("Date", style="cyan")
    table.add_column("Duration", style="green")
    table.add_column("Project", style="yellow")
    table.add_column("Title")
    table.add_column("Tags", style="blue")

    for ev in events[:limit]:
        ts = datetime.fromisoformat(ev["timestamp"])
        table.add_row(
            ts.strftime("%Y-%m-%d %H:%M"),
            _format_duration(ev["duration"]),
            ev["data"]["project"],
            ev["data"]["title"] or "[dim](no description)[/dim]",
            ev["data"]["tags"] or "",
        )

    console.print(table)


@app.command()
def import_data(
    api_key: str = typer.Option(
        ..., envvar="CLOCKIFY_API_KEY", help="Clockify API key"
    ),
    workspace_id: Optional[str] = typer.Option(
        None, help="Workspace ID (auto-detected if omitted)"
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
    client, wid, uid = _resolve_workspace(api_key, workspace_id)

    console.print("[dim]Fetching projects and tags...[/dim]")
    projects = client.get_projects(wid)
    tags = client.get_tags(wid)

    console.print("[dim]Fetching time entries...[/dim]")
    entries = client.get_time_entries(wid, uid, start=start, end=end)
    events = build_events(entries, projects, tags)

    if not events:
        console.print("[yellow]No time entries found. Nothing to import.[/yellow]")
        raise typer.Exit()

    console.print(
        f"\nReady to import [bold]{len(events)}[/bold] time entries into ActivityWatch."
    )
    console.print(f"Bucket: [bold]{BUCKET_ID}[/bold]")

    if not yes:
        typer.confirm("Proceed with import?", abort=True)

    console.print("[dim]Pushing events to ActivityWatch...[/dim]")
    try:
        _push_to_aw(events, aw_host)
    except requests.ConnectionError:
        console.print(f"[red]Cannot connect to ActivityWatch at {aw_host}.[/red]")
        console.print("Make sure ActivityWatch is running.")
        raise typer.Exit(1)
    except requests.HTTPError as e:
        console.print(f"[red]AW API error: {e}[/red]")
        raise typer.Exit(1)

    console.print(
        f"[green]✓ Imported {len(events)} events into bucket '{BUCKET_ID}'[/green]"
    )
