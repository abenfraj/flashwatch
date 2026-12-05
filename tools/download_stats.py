# -*- coding: utf-8 -*-
"""How many people download Flashwatch, from where, and how many are updating.

    python tools/download_stats.py                  # the report, last 14 days
    python tools/download_stats.py --days 60
    python tools/download_stats.py snapshot --csv downloads.csv   # the workflow

Three sources, because each answers something the others cannot
(docs/download-tracking.md says how to read them):

**GitHub's download counts, split by file.** Every release carries the
executable twice. ``Flashwatch.exe`` is the one every in-app updater ever
shipped asks for, by exact name; ``Flashwatch-win64.exe`` is the same bytes,
and the one the site links to. So the first counts updates (plus anyone who
picks that file off the GitHub page), the second counts new players. Releases
before the split carry only ``Flashwatch.exe``, where both are mixed.

**Daily snapshots of those counts.** GitHub keeps one running total per file and
no history. The *Download stats* workflow writes them down at 00:05 UTC each
day onto the ``stats`` branch (``downloads.csv``), and downloads on day D are
snapshot(D+1) - snapshot(D).

**The site's own counter.** flashwatch.app sends one anonymous beacon per page
view and per download click to a Netlify function, which writes one empty blob
per event with the event in its key (``netlify/lib/event.mjs`` defines the
format; :func:`parse_event_key` reads it back). Read here through the Netlify
CLI the site deploys already log in with: nothing is exposed publicly.

Standard library only: the workflow runs this on a bare runner.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

OWNER = "abenfraj"
REPO = "flashwatch"
UPDATER_ASSET = "Flashwatch.exe"
SITE_ASSET = "Flashwatch-win64.exe"

STATS_BRANCH = "stats"
STATS_FILE = "downloads.csv"
RAW_CSV_URL = (f"https://raw.githubusercontent.com/{OWNER}/{REPO}/"
               f"{STATS_BRANCH}/{STATS_FILE}")
API = f"https://api.github.com/repos/{OWNER}/{REPO}"

SITE_STORE = "site-stats"
# Not a secret: it is what `netlify link` writes to .netlify/state.json. Used
# only when no state file is found, so a fresh worktree can still read.
SITE_ID = "c7157c6c-83ab-4c77-a0b2-b31687eb2e9a"

CSV_FIELDS = ("date", "taken_at", "tag", "asset", "downloads")
EMPTY = "_"


# ── GitHub ────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Row:
    """One file's running total, as of one snapshot."""

    date: str          # UTC day the snapshot was taken, YYYY-MM-DD
    taken_at: str      # exact time, ISO 8601 UTC
    tag: str
    asset: str
    downloads: int


def _get_json(url: str, token: str | None = None):
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "flashwatch-download-stats",
        **({"Authorization": f"Bearer {token}"} if token else {}),
    })
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def fetch_releases(token: str | None = None) -> list[dict]:
    """Every published release with its assets, newest first."""
    releases: list[dict] = []
    for page in range(1, 20):
        batch = _get_json(f"{API}/releases?per_page=100&page={page}", token)
        if not batch:
            break
        releases += [r for r in batch if not r.get("draft")]
        if len(batch) < 100:
            break
    return releases


def snapshot_rows(releases: list[dict], now: datetime) -> list[Row]:
    """The running totals of every release file, stamped with ``now`` (UTC)."""
    now = now.astimezone(timezone.utc)
    day, stamp = now.date().isoformat(), now.strftime("%Y-%m-%dT%H:%M:%SZ")
    return [Row(day, stamp, str(release.get("tag_name") or ""),
                str(asset.get("name") or ""), int(asset.get("download_count") or 0))
            for release in releases for asset in release.get("assets") or []]


def read_csv(text: str) -> list[Row]:
    rows = []
    for record in csv.DictReader(io.StringIO(text)):
        try:
            rows.append(Row(record["date"], record["taken_at"], record["tag"],
                            record["asset"], int(record["downloads"])))
        except (KeyError, TypeError, ValueError):
            continue
    return rows


def write_csv(rows: list[Row]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_FIELDS)
    for row in rows:
        writer.writerow([row.date, row.taken_at, row.tag, row.asset, row.downloads])
    return out.getvalue()


def merge_snapshot(existing: list[Row], new: list[Row]) -> tuple[list[Row], bool]:
    """Append ``new`` unless its day is already recorded. Returns (rows, added).

    The first snapshot of a day wins. The scheduled run takes it just after
    midnight UTC, and that is what makes "snapshot(D+1) - snapshot(D)" mean
    "downloads on day D"; a manual run later that day must not move the line.
    """
    days = {row.date for row in existing}
    fresh = [row for row in new if row.date not in days]
    return existing + fresh, bool(fresh)


def bucket(asset: str) -> str:
    """Which question a file's downloads answer."""
    if asset == SITE_ASSET:
        return "new"
    if asset == UPDATER_ASSET:
        return "update"
    return "other"


@dataclass(slots=True)
class Period:
    """Downloads between two snapshots."""

    start: str          # first day covered
    end: str            # last day covered (same as start for one day)
    counts: Counter     # bucket -> downloads
    partial: bool = False   # runs up to now, not to a snapshot

    @property
    def label(self) -> str:
        if self.partial:
            return f"{self.start} (so far)"
        return self.start if self.start == self.end else f"{self.start}..{self.end}"


def _totals(rows: list[Row]) -> dict[tuple[str, str], int]:
    return {(row.tag, row.asset): row.downloads for row in rows}


def _delta(before: dict, after: dict) -> Counter:
    counts: Counter = Counter()
    for key, value in after.items():
        # A file absent from the earlier snapshot is new since then. A count that
        # went down means the file was deleted and uploaded again: its new total
        # is all there is to go on, so it counts in full.
        previous = before.get(key, 0)
        gained = value - previous if value >= previous else value
        counts[bucket(key[1])] += gained
    return counts


def daily_downloads(rows: list[Row], live: list[Row] | None = None) -> list[Period]:
    """Downloads per period between consecutive snapshots, oldest first.

    A missed day (the workflow did not run) shows as one period spanning both
    days rather than a guess at how to split it. ``live`` -- the counts right
    now -- adds a last, partial period since the latest snapshot.
    """
    by_day: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        by_day[row.date].append(row)
    days = sorted(by_day)
    periods = []
    for first, second in zip(days, days[1:]):
        last = (date.fromisoformat(second) - timedelta(days=1)).isoformat()
        periods.append(Period(first, last, _delta(_totals(by_day[first]),
                                                  _totals(by_day[second]))))
    if live and days:
        periods.append(Period(days[-1], days[-1],
                              _delta(_totals(by_day[days[-1]]), _totals(live)),
                              partial=True))
    return periods


def totals_by_release(rows: list[Row]) -> list[tuple[str, Counter]]:
    """Running totals per release and bucket, newest release first."""
    table: dict[str, Counter] = defaultdict(Counter)
    for row in rows:
        table[row.tag][bucket(row.asset)] += row.downloads
    return sorted(table.items(), key=lambda item: _version_key(item[0]), reverse=True)


def _version_key(tag: str) -> tuple:
    parts = tag.lstrip("v").split(".")
    return tuple(int(p) if p.isdigit() else 0 for p in parts)


# ── The site's counter ────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Event:
    """One page view or download click on flashwatch.app."""

    day: str
    kind: str        # "visit" or "download"
    src: str         # the campaign tag on the link (?src=tiktok), or "_"
    cmp: str         # a finer tag (?cmp=video-12), or "_"
    origin: str      # the referring host, or "_" for none
    country: str     # ISO 3166 alpha-2, lower case, or "_"
    os: str          # windows / mac / linux / chromeos / android / ios / other
    detail: str      # for a download, file@tag the link pointed at

    @property
    def source(self) -> str:
        """Where the visit came from: the tag if there is one, else the host."""
        if self.src != EMPTY:
            return self.src
        if self.origin != EMPTY:
            return self.origin
        return "direct"

    @property
    def mobile(self) -> bool:
        return self.os in ("android", "ios")


def parse_event_key(key: str) -> Event | None:
    """Read back a key written by netlify/lib/event.mjs ``eventKey``.

    ``e/<day>/<kind>~<src>~<cmp>~<from>~<country>~<os>~<detail>~<stamp>``.
    None for anything else, so a stray key cannot break a report.
    """
    parts = key.split("/")
    if len(parts) != 3 or parts[0] != "e":
        return None
    fields = parts[2].split("~")
    if len(fields) != 8:
        return None
    try:
        date.fromisoformat(parts[1])
    except ValueError:
        return None
    kind, src, cmp, origin, country, os_, detail, _stamp = fields
    if kind not in ("visit", "download"):
        return None
    return Event(parts[1], kind, src, cmp, origin, country, os_, detail)


def find_site_id(start: Path | None = None) -> str:
    """The Netlify site this checkout is linked to, else the known one."""
    env = os.environ.get("NETLIFY_SITE_ID")
    if env:
        return env
    here = (start or Path.cwd()).resolve()
    candidates = [here, *here.parents]
    try:
        # A worktree has no link of its own; the main checkout does.
        common = subprocess.run(["git", "rev-parse", "--git-common-dir"],
                                cwd=here, capture_output=True, text=True,
                                timeout=10).stdout.strip()
        if common:
            candidates.append((here / common).resolve().parent)
    except (OSError, subprocess.SubprocessError):
        pass
    for folder in candidates:
        state = folder / ".netlify" / "state.json"
        try:
            return str(json.loads(state.read_text("utf-8"))["siteId"])
        except (OSError, ValueError, KeyError):
            continue
    return SITE_ID


def list_site_keys(site_id: str, prefix: str = "e/") -> list[str]:
    """Every event key in the site's store, through the Netlify CLI."""
    netlify = shutil.which("netlify")
    if netlify is None:
        raise RuntimeError("the Netlify CLI is not installed (npm i -g netlify-cli)")
    result = subprocess.run(
        [netlify, "blobs:list", SITE_STORE, "--prefix", prefix, "--json"],
        capture_output=True, text=True, encoding="utf-8", timeout=300,
        env={**os.environ, "NETLIFY_SITE_ID": site_id})
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip()[:300]
                           or f"netlify exited with {result.returncode}")
    payload = json.loads(result.stdout[result.stdout.index("{"):])
    return [str(blob.get("key", "")) for blob in payload.get("blobs") or []]


def site_tables(events: list[Event], since: str) -> dict:
    """Everything the report prints about the site, as plain data."""
    recent = [e for e in events if e.day >= since]
    per_day: dict[str, Counter] = defaultdict(Counter)
    per_source: dict[str, Counter] = defaultdict(Counter)
    per_campaign: dict[str, Counter] = defaultdict(Counter)
    per_country: dict[str, Counter] = defaultdict(Counter)
    per_os: dict[str, Counter] = defaultdict(Counter)
    files: Counter = Counter()
    for event in recent:
        per_day[event.day][event.kind] += 1
        per_source[event.source][event.kind] += 1
        if event.src != EMPTY and event.cmp != EMPTY:
            per_campaign[f"{event.src} / {event.cmp}"][event.kind] += 1
        per_country[event.country.upper() if event.country != EMPTY else "?"][event.kind] += 1
        per_os[event.os][event.kind] += 1
        if event.kind == "download":
            files[event.detail] += 1
    visits = sum(1 for e in recent if e.kind == "visit")
    return {
        "per_day": dict(sorted(per_day.items())),
        "per_source": per_source,
        "per_campaign": per_campaign,
        "per_country": per_country,
        "per_os": per_os,
        "files": files,
        "visits": visits,
        "downloads": sum(1 for e in recent if e.kind == "download"),
        "mobile_visits": sum(1 for e in recent if e.kind == "visit" and e.mobile),
    }


# ── The report ────────────────────────────────────────────────────────────


def _rate(downloads: int, visits: int) -> str:
    return f"{100 * downloads / visits:.0f}%" if visits else "-"


def _ranked(table: dict[str, Counter], limit: int) -> list[tuple[str, Counter]]:
    return sorted(table.items(), key=lambda item: (-item[1]["visit"],
                                                   -item[1]["download"], item[0]))[:limit]


def _print_breakdown(title: str, table: dict[str, Counter], limit: int) -> None:
    if not table:
        return
    print(f"\n  {title:<28}{'visits':>8}{'downloads':>11}{'rate':>7}")
    for name, counts in _ranked(table, limit):
        print(f"  {name[:28]:<28}{counts['visit']:>8}{counts['download']:>11}"
              f"{_rate(counts['download'], counts['visit']):>7}")


def print_github(rows: list[Row], live: list[Row], days: int) -> None:
    print("GITHUB DOWNLOADS")
    print(f"  new    = {SITE_ASSET}, the file the site links to")
    print(f"  update = {UPDATER_ASSET}: the in-app updater, plus anyone taking it")
    print("           off the GitHub page -- and every download of a release from")
    print("           before the split, when it was the only file")
    periods = daily_downloads(rows, live)
    if not periods:
        print("  No daily series yet: it starts the day after the first snapshot.")
        print("  Run the 'Download stats' workflow once (Actions tab) to start it.")
    else:
        print(f"\n  {'day (UTC)':<26}{'new':>6}{'update':>8}{'other':>7}{'total':>7}")
        for period in periods[-days:]:
            c = period.counts
            print(f"  {period.label:<26}{c['new']:>6}{c['update']:>8}"
                  f"{c['other']:>7}{sum(c.values()):>7}")
    print(f"\n  {'running total, by release':<26}{'new':>6}{'update':>8}"
          f"{'other':>7}{'total':>7}")
    grand: Counter = Counter()
    older: Counter = Counter()
    releases = totals_by_release(live)
    for index, (tag, c) in enumerate(releases):
        grand.update(c)
        if index >= 4:          # the test builds of July and August: one line
            older.update(c)
            continue
        print(f"  {tag:<26}{c['new']:>6}{c['update']:>8}{c['other']:>7}"
              f"{sum(c.values()):>7}")
    if older:
        label = f"{len(releases) - 4} older releases"
        print(f"  {label:<26}{older['new']:>6}{older['update']:>8}"
              f"{older['other']:>7}{sum(older.values()):>7}")
    print(f"  {'all releases':<26}{grand['new']:>6}{grand['update']:>8}"
          f"{grand['other']:>7}{sum(grand.values()):>7}")


def print_site(events: list[Event], days: int, today: date) -> None:
    since = (today - timedelta(days=days - 1)).isoformat()
    tables = site_tables(events, since)
    print(f"\nFLASHWATCH.APP  (since {since}, counted by the page itself)")
    if not tables["visits"] and not tables["downloads"]:
        print("  Nothing counted in this window.")
        return
    print(f"\n  {'day (UTC)':<28}{'visits':>8}{'downloads':>11}{'rate':>7}")
    for day, counts in tables["per_day"].items():
        print(f"  {day:<28}{counts['visit']:>8}{counts['download']:>11}"
              f"{_rate(counts['download'], counts['visit']):>7}")
    print(f"  {'all':<28}{tables['visits']:>8}{tables['downloads']:>11}"
          f"{_rate(tables['downloads'], tables['visits']):>7}")
    _print_breakdown("source (?src= or site)", tables["per_source"], 15)
    _print_breakdown("campaign (?src= / ?cmp=)", tables["per_campaign"], 15)
    _print_breakdown("country", tables["per_country"], 12)
    _print_breakdown("device", tables["per_os"], 8)
    if tables["visits"]:
        share = 100 * tables["mobile_visits"] / tables["visits"]
        print(f"\n  {share:.0f}% of visits were on a phone, which cannot run the"
              " program.")
    if tables["files"]:
        print("\n  download links clicked: " + ", ".join(
            f"{name} {count}" for name, count in tables["files"].most_common()))


def print_traffic() -> None:
    """GitHub's own 14-day referrers for the repository page, through gh."""
    gh = shutil.which("gh")
    if gh is None:
        return
    try:
        out = subprocess.run([gh, "api", f"repos/{OWNER}/{REPO}/traffic/popular/referrers"],
                             capture_output=True, text=True, timeout=30)
        referrers = json.loads(out.stdout) if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        referrers = None
    if not isinstance(referrers, list):
        return
    print("\nGITHUB REPOSITORY PAGE  (last 14 days, GitHub's own referrer list)")
    if not referrers:
        print("  No referrers recorded.")
    for item in referrers[:10]:
        print(f"  {str(item.get('referrer'))[:28]:<28}{item.get('count', 0):>8} views"
              f"{item.get('uniques', 0):>6} people")


def load_snapshots(path: str | None) -> list[Row]:
    if path:
        return read_csv(Path(path).read_text("utf-8"))
    try:
        request = urllib.request.Request(RAW_CSV_URL, headers={
            "User-Agent": "flashwatch-download-stats"})
        with urllib.request.urlopen(request, timeout=30) as response:
            return read_csv(response.read().decode("utf-8"))
    except OSError:
        return []      # no stats branch yet


def cmd_report(args: argparse.Namespace) -> int:
    now = datetime.now(timezone.utc)
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    live = snapshot_rows(fetch_releases(token), now)
    print_github(load_snapshots(args.csv), live, args.days)
    if not args.no_site:
        try:
            keys = list_site_keys(args.site or find_site_id())
            events = [e for e in map(parse_event_key, keys) if e is not None]
            print_site(events, args.days, now.date())
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"\nFLASHWATCH.APP: could not read the counter ({exc}).")
    if not args.no_traffic:
        print_traffic()
    return 0


def cmd_snapshot(args: argparse.Namespace) -> int:
    path = Path(args.csv)
    existing = read_csv(path.read_text("utf-8")) if path.exists() else []
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    rows, added = merge_snapshot(existing,
                                 snapshot_rows(fetch_releases(token),
                                               datetime.now(timezone.utc)))
    if not added:
        print(f"{path}: today is already recorded")
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(write_csv(rows), "utf-8", newline="")
    total = sum(r.downloads for r in rows if r.date == rows[-1].date)
    print(f"{path}: recorded {rows[-1].date}, {total} downloads in all")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--days", type=int, default=14,
                        help="how many days back to show (default 14)")
    parser.add_argument("--csv", help="a local downloads.csv instead of the stats branch")
    parser.add_argument("--site", help="Netlify site id (default: the linked site)")
    parser.add_argument("--no-site", action="store_true",
                        help="skip the site's counter (no Netlify CLI needed)")
    parser.add_argument("--no-traffic", action="store_true",
                        help="skip GitHub's repository traffic (needs gh)")
    sub = parser.add_subparsers(dest="command")
    snap = sub.add_parser("snapshot", help="append today's counts to a CSV")
    snap.add_argument("--csv", required=True, help="the file to append to")
    args = parser.parse_args(argv)
    if args.command == "snapshot":
        return cmd_snapshot(args)
    return cmd_report(args)


if __name__ == "__main__":
    raise SystemExit(main())
