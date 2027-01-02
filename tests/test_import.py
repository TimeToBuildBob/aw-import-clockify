"""Run the commands against a stand-in for Clockify's API and for ActivityWatch.

Set AW_TEST_HOST to the address of an empty, throwaway ActivityWatch server to run
the import tests against a real one. They delete the importer's buckets there.
"""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from typer.testing import CliRunner

import aw_import_clockify as clockify

WINDOW = "aw-import-clockify-window_clockify"
AFK = "aw-import-clockify-afk_clockify"


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, body=None, headers=None):
        data = b"" if status == 304 else json.dumps(body).encode()
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class FakeClockify(Handler):
    """Sends at most `page_cap` items per page, whatever page size is asked for."""

    def do_GET(self):
        srv = self.server
        url = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        srv.requests.append(url.path)
        if srv.status != 200:
            return self._send(srv.status, {"message": "no"})
        if url.path == "/user":
            return self._send(200, {"id": "u1"})
        if url.path == "/workspaces":
            return self._send(200, [{"id": "w1", "name": "Work [main]"}])
        if url.path == "/workspaces/w1/projects":
            items = [{"id": "p1", "name": "Website"}, {"id": "p2", "name": "Old", "archived": True}]
        elif url.path == "/workspaces/w1/tags":
            archived = query.get("archived", "false") == "true"
            items = [{"id": "t2", "name": "legacy"}] if archived else [{"id": "t1", "name": "dev"}]
        elif url.path == "/workspaces/w1/user/u1/time-entries":
            items = srv.entries
        else:
            return self._send(404, {"message": url.path})
        size = min(int(query["page-size"]), srv.page_cap)
        first = (int(query["page"]) - 1) * size
        last = str(first + size >= len(items)).lower()
        self._send(200, items[first : first + size], {"Last-Page": last})


class FakeActivityWatch(Handler):
    def _route(self):
        parts = urlsplit(self.path).path.split("/")[4:]
        return parts[0], parts[2] if len(parts) > 2 else None

    def _body(self):
        return json.loads(self.rfile.read(int(self.headers["Content-Length"])))

    def do_POST(self):
        name, _ = self._route()
        body, buckets = self._body(), self.server.buckets
        if not self.path.endswith("/events"):
            if name in buckets:
                return self._send(304)
            buckets[name] = {"meta": body, "events": {}}
        else:
            for event in body:
                self.server.next_id += 1
                buckets[name]["events"][self.server.next_id] = event
        self._send(200)

    def do_GET(self):
        name, _ = self._route()
        bucket = self.server.buckets[name]
        if "/events" in self.path:
            return self._send(200, [{"id": i, **e} for i, e in bucket["events"].items()])
        self._send(200, bucket["meta"])

    def do_DELETE(self):
        name, event_id = self._route()
        del self.server.buckets[name]["events"][int(event_id)]
        self._send(200)


def _serve(handler, **state):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    for name, value in state.items():
        setattr(server, name, value)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    return server


def entry(id, start, end, **extra):
    interval = {"start": f"2024-03-01T{start}:00Z", "end": f"2024-03-01T{end}:00Z"}
    return {"id": id, "description": id, "timeInterval": interval, "tagIds": None, **extra}


@pytest.fixture
def api(monkeypatch):
    server = _serve(FakeClockify, entries=[], page_cap=1000, status=200, requests=[])
    monkeypatch.setattr(clockify, "API_URL", f"http://127.0.0.1:{server.server_port}")
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def aw():
    real = os.environ.get("AW_TEST_HOST")
    if real:
        for name in (WINDOW, AFK):
            requests.delete(f"{real}/api/0/buckets/{name}", params={"force": 1}, timeout=10)
        yield real
        return
    server = _serve(FakeActivityWatch, buckets={}, next_id=0)
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def run(*args):
    return CliRunner().invoke(clockify.app, [*args, "--api-key", "k"])


def do_import(aw):
    result = run("import-data", "--yes", "--aw-host", aw)
    assert result.exit_code == 0, result.output
    return result.output


def stored(aw, name):
    resp = requests.get(f"{aw}/api/0/buckets/{name}/events", params={"limit": -1}, timeout=10)
    resp.raise_for_status()
    return sorted(
        ((e["timestamp"][11:16], round(e["duration"]), e["data"]) for e in resp.json()),
        key=lambda e: e[:2],
    )


def test_buckets_are_the_kind_the_activity_page_reads(api, aw):
    api.entries = [entry("a", "09:00", "10:00", projectId="p1")]
    do_import(aw)
    for name, kind in ((WINDOW, "currentwindow"), (AFK, "afkstatus")):
        bucket = requests.get(f"{aw}/api/0/buckets/{name}", timeout=10).json()
        assert (bucket["type"], bucket["hostname"]) == (kind, "clockify")
    [(start, seconds, data)] = stored(aw, WINDOW)
    assert (start, seconds, data["app"], data["title"]) == ("09:00", 3600, "Website", "a")
    assert stored(aw, AFK) == [("09:00", 3600, {"status": "not-afk"})]


def test_importing_again_adds_only_what_is_new(api, aw):
    api.entries = [entry("a", "09:00", "10:00"), entry("b", "11:00", "12:00")]
    assert "2 of them new and 0 changed" in do_import(aw)
    first = stored(aw, WINDOW), stored(aw, AFK)
    assert "0 of them new and 0 changed" in do_import(aw)
    assert (stored(aw, WINDOW), stored(aw, AFK)) == first
    api.entries.append(entry("c", "13:00", "14:00"))
    assert "1 of them new and 0 changed" in do_import(aw)
    assert len(stored(aw, WINDOW)) == len(stored(aw, AFK)) == 3


def test_an_entry_changed_in_clockify_replaces_the_old_one(api, aw):
    api.entries = [entry("a", "09:00", "10:00"), entry("b", "11:00", "12:00")]
    do_import(aw)
    api.entries[0] = entry("a", "09:00", "09:30", description="renamed")
    assert "0 of them new and 1 changed" in do_import(aw)
    assert [e[:2] + (e[2]["title"],) for e in stored(aw, WINDOW)] == [
        ("09:00", 1800, "renamed"),
        ("11:00", 3600, "b"),
    ]
    assert [e[:2] for e in stored(aw, AFK)] == [("09:00", 1800), ("11:00", 3600)]


def test_an_import_that_stopped_halfway_is_finished_by_the_next(api, aw, monkeypatch):
    api.entries = [entry("a", "09:00", "10:00")]
    do_import(aw)
    api.entries = [entry("a", "09:00", "09:30")]
    with monkeypatch.context() as broken:
        broken.setattr(requests, "delete", lambda *a, **k: (_ for _ in ()).throw(requests.Timeout()))
        assert run("import-data", "--yes", "--aw-host", aw).exit_code == 1
    assert len(stored(aw, WINDOW)) == 2
    assert "0 of them new and 1 changed" in do_import(aw)
    assert [e[:2] for e in stored(aw, WINDOW)] == [("09:00", 1800)]
    assert [e[:2] for e in stored(aw, AFK)] == [("09:00", 1800)]


def test_identical_entries_are_both_kept(api, aw):
    api.entries = [
        entry("a", "09:00", "10:00", description="same"),
        entry("b", "09:00", "10:00", description="same"),
    ]
    do_import(aw)
    do_import(aw)
    assert len(stored(aw, WINDOW)) == 2
    assert [e[:2] for e in stored(aw, AFK)] == [("09:00", 3600)]


@pytest.mark.parametrize("kind", ["BREAK", "HOLIDAY", "TIME_OFF"])
def test_breaks_and_days_off_are_stored_but_are_not_active_time(api, aw, kind):
    api.entries = [
        entry("a", "09:00", "10:00", type="REGULAR"),
        entry("b", "10:00", "10:30", type=kind),
        entry("c", "10:30", "11:00", type="REGULAR"),
    ]
    do_import(aw)
    assert len(stored(aw, WINDOW)) == 3
    assert [e[:2] for e in stored(aw, AFK)] == [("09:00", 3600), ("10:30", 1800)]


def test_all_pages_are_read_when_clockify_sends_smaller_ones(api, aw):
    api.page_cap = 2
    api.entries = [entry(str(i), f"{10 + i}:00", f"{10 + i}:30") for i in range(5)]
    assert "5 time entries, 5 of them new" in do_import(aw)


def test_names_of_archived_projects_and_tags(api, aw):
    api.entries = [entry("a", "09:00", "10:00", projectId="p2", tagIds=["t1", "t2"])]
    do_import(aw)
    [(_, _, data)] = stored(aw, WINDOW)
    assert (data["app"], data["tags"]) == ("Old", "dev, legacy")


def test_few_requests(api):
    """The free plan allows 30 an hour."""
    api.entries = [entry("a", "09:00", "10:00", tagIds=["t1"])]
    assert run("preview").exit_code == 0
    assert len(api.requests) == 5


def test_preview_shows_brackets_as_text(api):
    api.entries = [entry("a", "09:00", "10:00", description="[/red] fix [bold]")]
    result = run("preview")
    assert result.exit_code == 0, result.output
    assert "[/red] fix [bold]" in result.output


@pytest.mark.parametrize(
    "status, text",
    [(401, "--region"), (403, "--workspace-id"), (429, "30 an hour"), (500, "500")],
)
def test_clockify_errors_are_explained(api, status, text):
    api.status = status
    for command in ("workspaces", "preview", "import-data"):
        result = run(command)
        assert result.exit_code == 1
        assert text in " ".join(result.output.split())
        assert isinstance(result.exception, SystemExit)


def test_region_address():
    client = clockify.ClockifyClient("k", clockify.Region.EU)
    assert client.url == "https://euc1.clockify.me/api/v1"
