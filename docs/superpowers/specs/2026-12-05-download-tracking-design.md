# Download tracking -- design

2026-12-05. Short design: the request came with its goals spelled out, so this
records the calls made rather than a conversation.

## Why

A TikTok/YouTube campaign is coming, and Ayoub wants to measure it: downloads per
day, where the people came from (which platform, which video), and how many are
new players rather than existing ones updating. Today the only number is GitHub's
running `download_count` per release file: 365 in all on 2026-12-05 (v2.1.0 98,
v2.0.0 105, v1.0.3 127, the twelve earlier test builds 35). It has no dates, no
sources, and it counts the in-app updater and a new player the same, because both
fetch `Flashwatch.exe`.

## Goals, non-goals, anti-goals

- **Goals:** a daily series; source per visit and per download click
  (`?src=tiktok`, already what the ad generator writes, plus the referring host);
  new downloads apart from updates; one command that prints all of it.
- **Non-goals:** unique visitors, funnels beyond visit -> download click,
  install/launch telemetry from the app.
- **Anti-goals:** a cookie or any identifier; a new account or third-party
  script; anything that can stop a download working; a change to what the app
  sends over the network.

## Approaches considered

1. **Third-party analytics** (GoatCounter, Plausible, Umami, Cloudflare Web
   Analytics, Netlify Analytics). Cookie-free and polished, but each needs an
   account (and some a subscription), and none of them can tell an update from a
   new download. Rejected on the brief's "no account" preference; GoatCounter
   stays the fallback if the home-made counter proves too thin.
2. **Route downloads through a counting redirect** (`/download?src=...` -> 302 to
   GitHub). Counts even with JavaScript off, but makes every download depend on a
   function that did not exist yesterday. Rejected: a broken button mid-campaign
   costs more than a few uncounted clicks.
3. **Chosen -- three sources that each answer what the others cannot:**
   - **GitHub, split by file.** Every release also carries
     `Flashwatch-win64.exe`, the same bytes under a second name, and the site
     links to it. Every updater ever shipped (since v0.1.x) asks for
     `Flashwatch.exe` by exact name, so from the first release that carries both,
     GitHub's own count separates new players from updates -- with no change to
     the app, and for old versions in the wild too.
   - **A daily snapshot** of those counts, by a scheduled workflow, onto a `stats`
     branch (never `main`, where a push cuts a release). Running totals become
     downloads per day.
   - **The site's own counter.** The page sends one anonymous beacon per view and
     per download click to `/api/e`, a Netlify function that writes one empty blob
     per event to Netlify Blobs, the event's fields in its key. The link itself
     still goes straight to GitHub. No new account: the site already lives on
     Netlify, and Blobs come with it.

   The alternative split -- the updater fetching a differently named file --
   would keep new players' file name but change the app's network use, and would
   only become clean once every install had updated once. Kept as an option, not
   built.

## Decisions (mine, to check)

- The second file is named **`Flashwatch-win64.exe`**. It is what a new player's
  copy is called on disk from then on; the updater keeps whatever name the file
  has. One constant in the workflow, the page, `tools/release_meta.py` and
  `tools/download_stats.py`.
- **One blob per event, fields in the key** (`e/<day>/<kind>~<src>~<cmp>~<from>~
  <country>~<os>~<detail>~<stamp>`). Blobs have no atomic increment, so a counter
  would lose hits under concurrent writes; append-only keys cannot, and one
  `netlify blobs:list` reads a day or a year back without opening a blob.
- **Nothing to protect:** no public stats endpoint. The report reads the store
  through the Netlify CLI the deploys already log in with.
- **The server adds** the country (Netlify's geo header) and a coarse OS class
  from the user agent, then keeps neither the IP nor the user agent. The page
  sends only the referrer's host, never its path. Bots by user agent are dropped.
- **Counted once per page load** for a download; every load is a visit. No
  sessionStorage carry-over, so a visitor who comes back later without the tag
  counts as direct.
- **The page switches its buttons to the second file only once the latest
  release is seen to carry it**, so the site can be deployed before or after that
  release and never links to a file that is not there.
- **Short links** `/tiktok`, `/yt`, `/youtube` on the site redirect to
  `/?src=...`, for a video that shows the address instead of linking it.
- Snapshot at 00:05 UTC; the first snapshot of a date wins, so a manual run never
  moves the day's starting point. Downloads on day D = snapshot(D+1) -
  snapshot(D).

## Left to the builder / follow-ups

- Point the README's download links at `Flashwatch-win64.exe` once a release
  carries it, so GitHub visitors land in the "new" bucket too.
- The site's button reads "Download Flashwatch.exe"; once the second file is live
  it fetches `Flashwatch-win64.exe`.
