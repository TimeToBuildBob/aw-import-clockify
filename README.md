# aw-import-clockify

Import the time you tracked in [Clockify](https://clockify.me/) into [ActivityWatch](https://activitywatch.net/).

> **Not yet tried with a real Clockify account.** It follows Clockify's [API documentation](https://docs.clockify.me/) and was tried with made-up entries in ActivityWatch v0.14.6. If something is wrong with yours, please [open an issue](https://github.com/TimeToBuildBob/aw-import-clockify/issues).

Your Clockify history appears in ActivityWatch as a device of its own, `clockify`, next to your computer. On the **Activity** page, projects take the place of programs and descriptions the place of window titles, so your categories can apply to them, too.

## 1. Get an API key

In Clockify, open your profile settings and create an API key. It works on the free plan, too.

## 2. Import into ActivityWatch

You need ActivityWatch running, and [uv](https://docs.astral.sh/uv/getting-started/installation/), which fetches everything else. On Windows, open PowerShell, install uv with `winget install astral-sh.uv`, then close PowerShell and open it again.

Install the importer:

```
uv tool install git+https://github.com/TimeToBuildBob/aw-import-clockify
```

Look at what would be imported, with your key in place of `KEY`:

```
aw-import-clockify preview --api-key KEY
```

And import it:

```
aw-import-clockify import-data --api-key KEY
```

In ActivityWatch, click **Activity**, choose the device `clockify`, and go to a day on which you used Clockify.

## Good to know

- **Importing again** adds what is new and updates what you changed in Clockify. An entry that you deleted in Clockify stays in ActivityWatch.
- **Several workspaces:** the first one is used. `aw-import-clockify workspaces` lists them; choose one with `--workspace-id ID`.
- **Some dates only:** add `--start 2024-01-01T00:00:00Z`, `--end 2024-12-31T23:59:59Z` or both.
- **Region:** if Clockify stores your workspace in a region of its own, add `--region eu`, `us`, `uk` or `au`.
- **Free plan:** Clockify allows 30 requests an hour there. A preview or an import takes about five, and one more for every further 1,000 entries.
- **Breaks, holidays and time off** are on the Timeline page, but don't count as active time.
- Tags and the billable flag are kept with each entry. You see them on the **Timeline** page when you click an entry. Tasks are not imported.
- A timer that is still running is left out.
- **To undo an import,** delete the buckets `aw-import-clockify-window_clockify` and `aw-import-clockify-afk_clockify` on ActivityWatch's **Data** page. The first version of this tool made one called `aw-import-clockify`; delete that one, too.
- The key can also come from the environment variable `CLOCKIFY_API_KEY`.

## Related Tools

Part of the ActivityWatch data portability hub:

- [aw-import-toggl](https://github.com/TimeToBuildBob/aw-import-toggl) — Import from Toggl Track
- [aw-import-rescuetime](https://github.com/TimeToBuildBob/aw-import-rescuetime) — Import from RescueTime
- [aw-import-manictime](https://github.com/TimeToBuildBob/aw-import-manictime) — Import from ManicTime
- **aw-import-clockify** — Import from Clockify ← you are here

## License

MIT
