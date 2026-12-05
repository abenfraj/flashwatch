# Download tracking

How many people download Flashwatch, where they came from, and how many are new
players rather than existing ones updating. One command prints all of it:

```powershell
python tools/download_stats.py            # last 14 days
python tools/download_stats.py --days 60
```

It needs nothing but Python for the GitHub part. For the site part it uses the
Netlify CLI, logged in the way site deploys already are; for the last part, `gh`.
`--no-site` and `--no-traffic` skip those.

## The baseline: 2026-12-05

Before any of this, GitHub's running totals were the only number:

| release | date | downloads |
|---|---|---|
| v2.1.0 | 2026-11-21 | 98 |
| v2.0.0 | 2026-11-01 | 105 |
| v1.0.3 | 2026-08-18 | 127 |
| 12 test builds, v0.1.0 to v1.0.2 | July-August | 35 |
| **all** | | **365** |

All of them on `Flashwatch.exe`, so new players and updates mixed. Over the
previous 14 days the GitHub repository page had 14 views from 7 people (4 of
them referred by github.com itself). Nothing earlier is recoverable: GitHub
keeps no history and the site counted nothing.

## What the report shows

**GITHUB DOWNLOADS**, two columns that matter:

- **new** -- `Flashwatch-win64.exe`. Every release from the split on carries the
  executable twice, byte for byte the same. The site links only to this one, and
  the release notes send a first install to it.
- **update** -- `Flashwatch.exe`. Every in-app updater ever shipped asks for this
  one by exact name. Also counted here: anyone who picks it off the GitHub page
  or follows the README's link, and every download of a release older than the
  split, when it was the only file.

Per day, the daily series (`2026-12-06  12  3 ...` = downloads during that UTC
day); then the running totals per release.

Reading tip: in the week after a release, **update** is roughly how many people
actively use the program -- each running copy fetches the new version once.

**FLASHWATCH.APP**, counted by the page itself:

- visits and download clicks per day, and the rate between them;
- **source**: the campaign tag on the link (`?src=tiktok`), else the site that
  sent the visitor (`youtube.com`), else `direct` -- typed in, a bookmark, or an
  app that sends no referrer (TikTok's in-app browser often sends none, which is
  why the tag matters);
- **campaign**: the tag plus a finer one, `?src=tiktok&cmp=flash-01`, to tell
  one video from another;
- **country**, from Netlify's geolocation;
- **device**: Windows / mac / android / ios ... and the share of visits on a
  phone, which cannot run the program. Expect it to be high from TikTok;
- which file the clicks fetched (`flashwatch-win64.exe@v2.1.1`).

**GITHUB REPOSITORY PAGE**: GitHub's own list of who sent visitors to the
repository page, last 14 days only.

### What the numbers are not

- **Visits are page loads, not people.** No cookie and no identifier means one
  person loading the page three times is three visits. Download clicks are
  counted once per page load.
- **The site counts only with JavaScript and without a blocker** that knows
  `/api/e`. GitHub's **new** column has no such gap: the difference between it
  and the site's download clicks is what the site misses.
- **A visit without the tag is not attributed later.** Someone who comes from a
  video, leaves, and comes back by typing the address is `direct` the second
  time.
- **Days are UTC**: 01:00 to 01:00 in France in winter.

## Links for the videos

| where | link |
|---|---|
| a TikTok bio, a YouTube description | `https://flashwatch.app/?src=tiktok` (or `youtube`, `reddit`, ...) |
| one video apart from the others | `https://flashwatch.app/?src=tiktok&cmp=flash-01` |
| an address shown on screen | `flashwatch.app/tiktok`, `/tt`, `/youtube`, `/yt` |

`?src=` is what the ad generator already writes. `ref`, `utm_source` and `via`
are read the same way, `utm_campaign` and `utm_content` as `cmp`. Tags are kept
lower-case, letters, digits, `.`, `_` and `-` only. New short addresses go in
`site/_redirects`.

## Status

Live since 2026-12-05, about 15:05 UTC:

- on `main` as 05acb77 (both commits `[skip release]`, so no version was
  published);
- the *Download stats* workflow ran once by hand: the `stats` branch holds the
  first snapshot (366 in all by then -- one more v2.1.0 download since the
  morning). The daily series starts on 2026-12-06; downloads during the rest of
  the 5th show as that day's first row;
- flashwatch.app redeployed with the counter and the short links, checked live
  (`/tiktok` -> 302 `/?src=tiktok`, the counter answering 204, the event in the
  store and in the report; the check's event was then deleted);
- **new and update split from about 15:25 UTC**: v2.1.0, released before the
  split, was given `Flashwatch-win64.exe` by hand (same SHA-256 as its
  `Flashwatch.exe`, checked against GitHub's digest), and the live page's
  buttons switched to it by themselves. Every release from now on carries both
  files. Fetching the copy to upload it counted one download of v2.1.0's
  `Flashwatch.exe` that day.

To check the counter again after a deploy:

```powershell
curl.exe -s -o NUL -w "%{http_code}`n" -X POST https://flashwatch.app/api/e -H "Origin: https://flashwatch.app" -A "Mozilla/5.0 (Windows NT 10.0)" -d "k=visit&src=selftest"
```

`204`, and the report lists a `selftest` source with one visit. Every site
deploy must use the command in `site/README.md` (`_redirects`, `npm ci --prefix
netlify`, `--functions netlify/functions`) from a checkout that has 05acb77;
anything else switches counting off.

Still to come: the README's two download links still fetch `Flashwatch.exe`,
so people arriving from GitHub count as **update**. Pointing them at
`releases/latest/download/Flashwatch-win64.exe` moves them to **new**.

If a release is ever published without the second file (a hand-made one, say),
the page falls back to `Flashwatch.exe` by itself; add the file afterwards the
way v2.1.0 got it:

```powershell
gh release download vX.Y.Z -R abenfraj/flashwatch -p Flashwatch.exe -D $env:TEMP\fw
Rename-Item $env:TEMP\fw\Flashwatch.exe Flashwatch-win64.exe
gh release upload vX.Y.Z -R abenfraj/flashwatch $env:TEMP\fw\Flashwatch-win64.exe
```

## Where the data lives

- **GitHub's running totals**: on each release, `gh api
  repos/abenfraj/flashwatch/releases`. Never reset, except when a file is
  deleted and uploaded again.
- **The daily snapshots**: `downloads.csv` on the `stats` branch (one row per
  file per day: `date,taken_at,tag,asset,downloads`). Written by
  `.github/workflows/download-stats.yml`, never on `main`, where a push would
  cut a release. GitHub disables scheduled workflows after 60 days without
  activity in the repository; the daily push keeps it active.
- **The site's counter**: Netlify Blobs, store `site-stats` on the flashwatch
  project (Netlify UI -> the project -> Blobs). One empty entry per event, the
  event in its key:

  ```text
  e/2026-12-06/visit~tiktok~flash-01~tiktok.com~fr~ios~_~m3x9k2abc123
     day        kind  src    cmp      from     country os detail  unique stamp
  ```

  `netlify blobs:list site-stats --prefix e/2026-12-06/` from the main checkout
  lists a day. One entry per event because Blobs has no atomic increment: a
  shared counter would lose hits when two visitors arrive at once.

## Privacy

No cookie, nothing stored in the visitor's browser, no identifier of any kind.
The page sends the campaign tag, the referring site's host (never the address
itself), and for a download the file name. The function adds the country and a
coarse device class, then keeps neither the IP address nor the user agent;
known robots are dropped. Nothing goes to a third party. The page counts only on
flashwatch.app itself, so local copies and previews count nothing.

The function and its storage run on the Netlify plan the site already uses. At
this traffic the use is tiny, but it is use: the Netlify *Usage* page shows it.

## The pieces

| piece | file |
|---|---|
| second file in every release | `.github/workflows/release.yml` ("Copy it for the download page") |
| release notes naming it | `tools/release_meta.py` |
| daily snapshot | `.github/workflows/download-stats.yml` |
| page: which file to link, the beacons | `site/index.html` (`SITE_FILE`, section "1c. COUNTING") |
| short addresses | `site/_redirects` |
| the counter | `netlify/functions/event.mjs`, `netlify/lib/event.mjs` |
| the report | `tools/download_stats.py` |
| tests | `tests/test_download_tracking.py`, `netlify/test/event.test.mjs` |

Design and the alternatives weighed:
`docs/superpowers/specs/2026-12-05-download-tracking-design.md`.
