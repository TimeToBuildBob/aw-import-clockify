"""Tests for aw-import-clockify."""

from datetime import timezone

from aw_import_clockify import _parse_clockify_dt, _format_duration, build_events


def test_parse_clockify_dt_z_suffix() -> None:
    dt = _parse_clockify_dt("2024-03-01T09:30:00Z")
    assert dt.year == 2024
    assert dt.month == 3
    assert dt.day == 1
    assert dt.hour == 9
    assert dt.minute == 30
    assert dt.tzinfo == timezone.utc


def test_parse_clockify_dt_offset() -> None:
    dt = _parse_clockify_dt("2024-03-01T09:30:00+02:00")
    assert dt.tzinfo == timezone.utc
    assert dt.hour == 7  # converted to UTC


def test_format_duration_minutes() -> None:
    assert _format_duration(90) == "1m 30s"


def test_format_duration_hours() -> None:
    assert _format_duration(3720) == "1h 2m"


def test_build_events_basic() -> None:
    entries = [
        {
            "id": "abc123",
            "description": "Write tests",
            "timeInterval": {
                "start": "2024-03-01T09:00:00Z",
                "end": "2024-03-01T10:30:00Z",
                "duration": "PT1H30M",
            },
            "projectId": "proj1",
            "tagIds": ["tag1"],
            "billable": True,
        }
    ]
    projects = {"proj1": "MyProject"}
    tags = {"tag1": "development"}

    events = build_events(entries, projects, tags)

    assert len(events) == 1
    ev = events[0]
    assert ev["duration"] == 5400.0  # 1.5 hours in seconds
    assert ev["data"]["title"] == "Write tests"
    assert ev["data"]["project"] == "MyProject"
    assert ev["data"]["billable"] is True
    assert ev["data"]["tags"] == "development"


def test_build_events_skips_running_timer() -> None:
    """Time entries without an end time (running timers) should be skipped."""
    entries = [
        {
            "id": "running1",
            "description": "In progress",
            "timeInterval": {
                "start": "2024-03-01T09:00:00Z",
                "end": None,
                "duration": None,
            },
            "projectId": None,
            "tagIds": [],
            "billable": False,
        }
    ]
    events = build_events(entries, {}, {})
    assert len(events) == 0


def test_build_events_no_project() -> None:
    """Entries without a project should use 'No project'."""
    entries = [
        {
            "id": "noproj",
            "description": "Misc work",
            "timeInterval": {
                "start": "2024-03-01T10:00:00Z",
                "end": "2024-03-01T10:30:00Z",
            },
            "projectId": None,
            "tagIds": [],
            "billable": False,
        }
    ]
    events = build_events(entries, {}, {})
    assert len(events) == 1
    assert events[0]["data"]["project"] == "No project"


def test_build_events_multiple_tags() -> None:
    entries = [
        {
            "id": "multitag",
            "description": "Tagged work",
            "timeInterval": {
                "start": "2024-03-01T10:00:00Z",
                "end": "2024-03-01T11:00:00Z",
            },
            "projectId": "p1",
            "tagIds": ["t1", "t2", "t3"],
            "billable": False,
        }
    ]
    tags = {"t1": "alpha", "t2": "beta", "t3": "gamma"}
    events = build_events(entries, {"p1": "Proj"}, tags)
    assert events[0]["data"]["tags"] == "alpha, beta, gamma"
