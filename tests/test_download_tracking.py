# -*- coding: utf-8 -*-
"""Download tracking: the numbers the campaign is judged by.

Three pieces have to agree, and none of them can check the others at run time:
the release workflow that attaches the second file, the page that links to it
and counts, and the report that reads both back. A renamed file or a reordered
field would not fail anything -- it would just make every number afterwards
wrong. So this holds them to each other, then checks the arithmetic.

The counter itself is JavaScript (netlify/lib/event.mjs). Its own tests run
here through node, and so does the contract: keys the function writes must be
keys the report reads. Skipped, loudly, if node is not installed.
"""
import io
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))
import download_stats as ds  # noqa: E402
import release_meta  # noqa: E402
import updater  # noqa: E402

results = []


def check(name, cond, extra=""):
    results.append(bool(cond))
    print(f"{'PASS' if cond else 'FAIL'}  {name}{(' -- ' + extra) if extra else ''}")


def read(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


# ── The pieces agree ─────────────────────────────────────────────────────
release_yml = read(".github/workflows/release.yml")
page = read("site/index.html")
event_js = read("netlify/lib/event.mjs")
function_js = read("netlify/functions/event.mjs")

check("the updater's file is the one the report calls updates",
      updater.ASSET_NAME == ds.UPDATER_ASSET == release_meta.UPDATER_ASSET)
check("the report, the release notes and the page name the same second file",
      ds.SITE_ASSET == release_meta.SITE_ASSET
      and f'const SITE_FILE  = "{ds.SITE_ASSET}";' in page)
check("the page keeps the updater's file as its fallback",
      f'const FILE_NAME  = "{ds.UPDATER_ASSET}";' in page)
check("the release workflow makes the copy",
      f"Copy-Item dist/{ds.UPDATER_ASSET} dist/{ds.SITE_ASSET}" in release_yml)
upload = re.search(r"files: \|\n((?:\s+dist/\S+\n)+)", release_yml)
check("  and uploads both files",
      upload is not None
      and f"dist/{ds.UPDATER_ASSET}" in upload.group(1)
      and f"dist/{ds.SITE_ASSET}" in upload.group(1))
check("  after signing, so both carry the signature",
      release_yml.index("Copy it for the download page")
      > release_yml.index("name: Sign it"))
check("the release notes send a first install to the second file",
      f"download `{ds.SITE_ASSET}` below" in release_meta.format_notes(
          "9.9.9", [("Fix", "")], None, highlights=""))

store = re.search(r'export const STORE = "([^"]+)"', event_js)
check("the function and the report use the same store",
      store is not None and store.group(1) == ds.SITE_STORE)
path = re.search(r'path: "([^"]+)"', function_js)
check("the page posts where the function listens",
      path is not None and f'sendBeacon("{path.group(1)}"' in page
      and f'fetch("{path.group(1)}"' in page)
for field in ("k", "src", "cmp", "from", "d"):
    check(f"  the field '{field}' is read by the function",
          f'form.get("{field}")' in event_js)
check("the page counts only on the real site",
      'const COUNTED_HOSTS = ["flashwatch.app", "www.flashwatch.app"];' in page)
check("the page reads the tag the ad generator writes (?src=)",
      'first("src", ' in page)
check("the page still links straight to GitHub, never through the counter",
      "a.href = asset.browser_download_url" in page and "a.href = DOWNLOAD" in page)

snapshot_yml = read(".github/workflows/download-stats.yml")
check("the snapshot runs daily, just after midnight UTC",
      "cron: '5 0 * * *'" in snapshot_yml)
check("  runs the report's own snapshot command",
      "tools/download_stats.py snapshot --csv stats-data/downloads.csv" in snapshot_yml)
check("  and pushes to the stats branch, never main",
      "git push origin HEAD:refs/heads/stats" in snapshot_yml
      and "main" not in snapshot_yml.split("jobs:")[1])
check("the report reads the file the workflow writes",
      ds.STATS_BRANCH == "stats" and ds.STATS_FILE == "downloads.csv"
      and ds.RAW_CSV_URL.endswith("/stats/downloads.csv"))

redirects = read("site/_redirects")
for short, tag in (("/tiktok", "tiktok"), ("/tt", "tiktok"),
                   ("/youtube", "youtube"), ("/yt", "youtube")):
    check(f"{short} lands on the page tagged {tag}",
          re.search(rf"^{re.escape(short)}\s+/\?src={tag}\s+302$", redirects, re.M))
check("the deploy instructions copy the redirects and ship the function",
      "site/_redirects" in read("site/README.md")
      and "--functions netlify/functions" in read("site/README.md"))


# ── Snapshots ─────────────────────────────────────────────────────────────
def release(tag, **assets):
    return {"tag_name": tag, "assets": [{"name": name.replace("_", "-").replace("-exe", ".exe"),
                                         "download_count": count}
                                        for name, count in assets.items()]}


now = datetime(2026, 12, 6, 0, 5, 12, tzinfo=timezone.utc)
rows = ds.snapshot_rows([release("v2.1.1", Flashwatch_win64_exe=3, Flashwatch_exe=40),
                         release("v2.1.0", Flashwatch_exe=98)], now)
check("a snapshot has one row per file",
      [(r.tag, r.asset, r.downloads) for r in rows]
      == [("v2.1.1", "Flashwatch-win64.exe", 3), ("v2.1.1", "Flashwatch.exe", 40),
          ("v2.1.0", "Flashwatch.exe", 98)], str(rows))
check("  stamped with the UTC day and time",
      rows[0].date == "2026-12-06" and rows[0].taken_at == "2026-12-06T00:05:12Z")
check("the CSV reads back what it wrote", ds.read_csv(ds.write_csv(rows)) == rows)
check("a CSV line that is not a row is skipped, not fatal",
      len(ds.read_csv(ds.write_csv(rows) + "garbage,line\n")) == 3)

later = ds.snapshot_rows([release("v2.1.0", Flashwatch_exe=500)],
                         datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))
merged, added = ds.merge_snapshot(rows, later)
check("the first snapshot of a day wins: a manual run later changes nothing",
      merged == rows and not added)
tomorrow = ds.snapshot_rows([release("v2.1.0", Flashwatch_exe=99)],
                            datetime(2026, 12, 7, 0, 6, tzinfo=timezone.utc))
merged, added = ds.merge_snapshot(rows, tomorrow)
check("a new day is appended", added and merged[-1].date == "2026-12-07")

check("the site's file counts as new", ds.bucket("Flashwatch-win64.exe") == "new")
check("the updater's file counts as update", ds.bucket("Flashwatch.exe") == "update")
check("anything else is other", ds.bucket("Flashwatch-1.0.zip") == "other")


# ── Daily series ──────────────────────────────────────────────────────────
def snap(day, **counts):
    stamp = datetime.fromisoformat(f"{day}T00:05:00+00:00")
    return ds.snapshot_rows([release(tag.replace("_", "."), **assets)
                             for tag, assets in counts.items()], stamp)


series = (snap("2026-12-06", v2_1_0={"Flashwatch_exe": 98})
          + snap("2026-12-07", v2_1_0={"Flashwatch_exe": 101})
          # v2.1.1 ships on the 7th, with both files.
          + snap("2026-12-08", v2_1_0={"Flashwatch_exe": 102},
                 v2_1_1={"Flashwatch_exe": 60, "Flashwatch_win64_exe": 25})
          # The workflow missed the 9th.
          + snap("2026-12-10", v2_1_0={"Flashwatch_exe": 102},
                 v2_1_1={"Flashwatch_exe": 70, "Flashwatch_win64_exe": 45}))
periods = ds.daily_downloads(series)
check("one period per day between snapshots",
      [p.label for p in periods] == ["2026-12-06", "2026-12-07", "2026-12-08..2026-12-09"],
      str([p.label for p in periods]))
check("  a day's downloads are the difference",
      periods[0].counts == {"update": 3}, str(periods[0].counts))
check("  a file that appears counts in full, in its bucket",
      periods[1].counts["new"] == 25 and periods[1].counts["update"] == 61,
      str(periods[1].counts))
check("  a missed day is one period, not a guess",
      periods[2].counts["new"] == 20 and periods[2].counts["update"] == 10,
      str(periods[2].counts))

reuploaded = snap("2026-12-11", v2_1_0={"Flashwatch_exe": 102},
                  v2_1_1={"Flashwatch_exe": 4, "Flashwatch_win64_exe": 45})
check("a file deleted and uploaded again counts its new total, never negative",
      ds.daily_downloads(series + reuploaded)[-1].counts["update"] == 4)

live = snap("2026-12-10", v2_1_0={"Flashwatch_exe": 103},
            v2_1_1={"Flashwatch_exe": 71, "Flashwatch_win64_exe": 52})
partial = ds.daily_downloads(series, live)[-1]
check("the live counts add a partial day since the last snapshot",
      partial.partial and partial.label == "2026-12-10 (so far)"
      and partial.counts["new"] == 7 and partial.counts["update"] == 2,
      f"{partial.label} {dict(partial.counts)}")
check("no snapshot yet means no series", ds.daily_downloads([], live) == [])

by_release = dict(ds.totals_by_release(live))
check("running totals per release, newest first",
      [tag for tag, _ in ds.totals_by_release(live)] == ["v2.1.1", "v2.1.0"]
      and by_release["v2.1.1"]["new"] == 52 and by_release["v2.1.1"]["update"] == 71)


# ── The site's events ─────────────────────────────────────────────────────
KEY = "e/2026-12-06/visit~tiktok~flash-01~tiktok.com~fr~ios~_~m3x9k2abc123"
event = ds.parse_event_key(KEY)
check("a key reads back as its event",
      event == ds.Event("2026-12-06", "visit", "tiktok", "flash-01", "tiktok.com",
                        "fr", "ios", "_"), str(event))
for bad in ("e/2026-12-06/visit~tiktok", "x/2026-12-06/visit~a~b~c~d~e~f~g",
            "e/not-a-day/visit~a~b~c~d~e~f~g", "e/2026-12-06/purchase~a~b~c~d~e~f~g",
            "e/2026-12-06/x/visit~a~b~c~d~e~f~g", ""):
    check(f"  a stray key is ignored: {bad[:34] or 'empty'}", ds.parse_event_key(bad) is None)


def ev(day, kind, src="_", cmp="_", origin="_", country="fr", os_="windows", detail="_"):
    return ds.Event(day, kind, src, cmp, origin, country, os_, detail)


events = [
    ev("2026-12-06", "visit", src="tiktok", cmp="flash-01", origin="tiktok.com", os_="ios"),
    ev("2026-12-06", "visit", src="tiktok", cmp="flash-01", os_="android"),
    ev("2026-12-06", "visit", src="tiktok", cmp="flash-01"),
    ev("2026-12-06", "download", src="tiktok", cmp="flash-01",
       detail="flashwatch-win64.exe@v2.1.1"),
    ev("2026-12-07", "visit", origin="youtube.com", country="de"),
    ev("2026-12-07", "download", origin="youtube.com", country="de",
       detail="flashwatch-win64.exe@v2.1.1"),
    ev("2026-12-07", "visit", country="_"),
    ev("2026-11-01", "visit", src="old"),
]
tables = ds.site_tables(events, since="2026-12-01")
check("events before the window are left out", "old" not in tables["per_source"])
check("visits and downloads per day",
      tables["per_day"] == {"2026-12-06": {"visit": 3, "download": 1},
                            "2026-12-07": {"visit": 2, "download": 1}},
      str(tables["per_day"]))
check("the tag wins over the referrer as the source",
      tables["per_source"]["tiktok"] == {"visit": 3, "download": 1})
check("  the referring host when there is no tag",
      tables["per_source"]["youtube.com"] == {"visit": 1, "download": 1})
check("  and direct when there is neither", tables["per_source"]["direct"]["visit"] == 1)
check("a campaign is the tag and its finer tag",
      tables["per_campaign"]["tiktok / flash-01"]["visit"] == 3)
check("countries upper-cased, unknown kept apart",
      tables["per_country"]["FR"]["visit"] == 3 and tables["per_country"]["?"]["visit"] == 1)
check("phones are counted, since they cannot run the program",
      tables["mobile_visits"] == 2)
check("which file the clicks fetched",
      tables["files"] == {"flashwatch-win64.exe@v2.1.1": 2})

import os, tempfile  # noqa: E401,E402
saved_env = os.environ.pop("NETLIFY_SITE_ID", None)
try:
    with tempfile.TemporaryDirectory() as folder:
        linked = Path(folder) / "linked"
        (linked / ".netlify").mkdir(parents=True)
        (linked / ".netlify" / "state.json").write_text('{"siteId": "abc-123"}', "utf-8")
        (linked / "deeper").mkdir()
        check("the site id comes from the nearest `netlify link`",
              ds.find_site_id(start=linked / "deeper") == "abc-123")
        (Path(folder) / "bare").mkdir()
        check("  else the known one",
              ds.find_site_id(start=Path(folder) / "bare") == ds.SITE_ID)
    os.environ["NETLIFY_SITE_ID"] = "from-env"
    check("  NETLIFY_SITE_ID wins over both", ds.find_site_id() == "from-env")
finally:
    os.environ.pop("NETLIFY_SITE_ID", None)
    if saved_env is not None:
        os.environ["NETLIFY_SITE_ID"] = saved_env


# ── The counter, in its own language ─────────────────────────────────────
node = shutil.which("node")
if node is None:
    print("SKIP  node is not installed: the counter's own tests and the contract")
else:
    run = subprocess.run([node, "--test", "test/event.test.mjs"], cwd=ROOT / "netlify",
                         capture_output=True, text=True, encoding="utf-8", timeout=120)
    passed = re.search(r"^# pass (\d+)", run.stdout, re.M)
    failed = re.search(r"^# fail (\d+)", run.stdout, re.M)
    check("the counter's own tests pass (node --test)",
          run.returncode == 0 and failed is not None and failed.group(1) == "0",
          f"{passed.group(1) if passed else '?'} passed"
          + ("" if run.returncode == 0 else "\n" + run.stdout[-1500:] + run.stderr[-500:]))

    # The contract: what the function writes is what the report reads. Fed the
    # very fields the page sent when it was loaded in headless Edge.
    script = """
import { handle } from "./lib/event.mjs";
const keys = [];
const store = { set: async (k) => { keys.push(k); } };
const ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36";
const bodies = [
  { k: "visit", src: "TikTok", cmp: "flash-01", from: "videos.example", d: "" },
  { k: "download", src: "TikTok", cmp: "flash-01", from: "videos.example",
    d: "Flashwatch-win64.exe@v2.1.1" },
  { k: "visit", src: "", cmp: "", from: "www.youtube.com", d: "" },
];
for (const body of bodies) {
  await handle(new Request("https://flashwatch.app/api/e", {
    method: "POST", body: new URLSearchParams(body),
    headers: { origin: "https://flashwatch.app", "user-agent": ua } }),
    { geo: { country: { code: "FR" } } }, { store });
}
console.log(JSON.stringify(keys));
"""
    out = subprocess.run([node, "--input-type=module", "-e", script], cwd=ROOT / "netlify",
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    try:
        keys = json.loads(out.stdout)
    except ValueError:
        keys = []
    parsed = [ds.parse_event_key(k) for k in keys]
    check("the function wrote a key for each beacon", len(keys) == 3, out.stderr[-300:])
    check("  and the report reads every one of them", all(parsed) and len(parsed) == 3)
    if len(parsed) == 3 and all(parsed):
        visit, download, youtube = parsed
        check("  the visit's tag, campaign, referrer, country and device",
              (visit.kind, visit.src, visit.cmp, visit.origin, visit.country, visit.os)
              == ("visit", "tiktok", "flash-01", "videos.example", "fr", "windows"),
              str(visit))
        check("  the download's file and version",
              download.kind == "download"
              and download.detail == "flashwatch-win64.exe@v2.1.1", str(download))
        check("  a referrer with www. is its bare host, and the source",
              youtube.origin == "youtube.com" and youtube.source == "youtube.com")
        check("  today's UTC day is the key's day",
              visit.day == datetime.now(timezone.utc).date().isoformat())

print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
