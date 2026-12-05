/**
 * The site's counter: what one page view or download click becomes.
 *
 * The page (site/index.html, "COUNTING") posts a few fields to /api/e; the
 * function in ../functions/event.mjs hands the request here, and this writes one
 * empty blob whose *key* is the event:
 *
 *     e/<day>/<kind>~<src>~<cmp>~<from>~<country>~<os>~<detail>~<stamp>
 *
 * One blob per event rather than a counter, because Netlify Blobs has no atomic
 * increment: two visits read-modify-writing the same counter at once would lose
 * one. Keys cannot collide, and `netlify blobs:list` reads a year of them back
 * without opening a single blob. tools/download_stats.py parses this format;
 * tests/test_download_tracking.py holds the two sides to it.
 *
 * Nothing that identifies a person is kept. The page sends the referrer's host,
 * never its path; the country comes from Netlify's geolocation and the OS class
 * from the user agent, and neither the IP nor the user agent is stored.
 *
 * Free of Netlify imports, so it can be tested with plain node.
 */

export const STORE = "site-stats";
export const KINDS = new Set(["visit", "download"]);
const EMPTY = "_";

// The page only counts on these hosts, and only these may post. Not a security
// boundary -- anything outside a browser can send any Origin -- but it keeps
// another site's page from counting into this one by accident.
const OWN_HOSTS = new Set(["flashwatch.app", "www.flashwatch.app"]);

const BOT = /bot|crawl|spider|slurp|preview|headless|lighthouse|monitor|curl|wget|python|java\/|httpclient|okhttp|go-http/i;

/** Lower-case, only [a-z0-9._-] (plus `extra`), at most `limit` characters. */
export function clean(value, limit, extra = "") {
  const allowed = new RegExp(`[^a-z0-9._${extra}-]+`, "g");
  const text = String(value ?? "")
    .toLowerCase()
    .replace(allowed, "-")
    .replace(/-{2,}/g, "-")
    .slice(0, limit)
    .replace(/^[-.]+|[-.]+$/g, "");
  return text || EMPTY;
}

/** A referrer's host, without "www.", or EMPTY for none or this site itself. */
export function hostOf(value) {
  let host = String(value ?? "").trim().toLowerCase();
  if (host.includes("/")) {
    try { host = new URL(host).hostname; } catch { return EMPTY; }
  }
  host = host.replace(/^www\./, "");
  if (!host || OWN_HOSTS.has(host) || OWN_HOSTS.has(`www.${host}`)) return EMPTY;
  return clean(host, 64);
}

/** A coarse device class. The user agent itself is never stored. */
export function osClass(userAgent) {
  const ua = String(userAgent ?? "");
  if (/iPhone|iPad|iPod/i.test(ua)) return "ios";
  if (/Android/i.test(ua)) return "android";
  if (/Windows/i.test(ua)) return "windows";
  if (/CrOS/i.test(ua)) return "chromeos";
  if (/Macintosh|Mac OS X/i.test(ua)) return "mac";
  if (/Linux|X11/i.test(ua)) return "linux";
  return "other";
}

export function isBot(userAgent) {
  const ua = String(userAgent ?? "");
  return !ua || BOT.test(ua);
}

export function originAllowed(origin) {
  if (!origin) return true;          // older browsers send none on a beacon
  try {
    const host = new URL(origin).hostname;
    return OWN_HOSTS.has(host) || host === "localhost" || host === "127.0.0.1";
  } catch {
    return false;
  }
}

/** The blob key for one event. `now` and `nonce` are arguments for the tests. */
export function eventKey(fields, now = new Date(), nonce = randomNonce()) {
  const day = now.toISOString().slice(0, 10);
  const parts = [
    fields.kind,
    clean(fields.src, 32),
    clean(fields.cmp, 48),
    hostOf(fields.from),
    clean(fields.country, 2),
    clean(fields.os, 10),
    clean(fields.detail, 64, "@"),
    `${now.getTime().toString(36)}${nonce}`,
  ];
  return `e/${day}/${parts.join("~")}`;
}

function randomNonce() {
  return Math.random().toString(36).slice(2, 8).padEnd(6, "0");
}

const done = (status) => new Response(null, {
  status,
  headers: { "Cache-Control": "no-store" },
});

/**
 * Handle one beacon. `store` is anything with `set(key, value)`; the function
 * passes the real Blobs store, the tests an object.
 *
 * Answers 204 whether or not anything was stored: the page never reads the
 * answer, and a failure here must not become an error in a visitor's console.
 */
export async function handle(request, context, { store, now = new Date() } = {}) {
  if (request.method !== "POST") {
    return new Response(null, { status: 405, headers: { Allow: "POST" } });
  }
  if (!originAllowed(request.headers.get("origin"))) return done(403);
  const userAgent = request.headers.get("user-agent");
  if (isBot(userAgent)) return done(204);

  const body = await request.text();
  if (body.length > 2048) return done(413);
  const form = new URLSearchParams(body);
  const kind = form.get("k");
  if (!KINDS.has(kind)) return done(400);

  const key = eventKey({
    kind,
    src: form.get("src"),
    cmp: form.get("cmp"),
    from: form.get("from"),
    detail: kind === "download" ? form.get("d") : "",
    country: context?.geo?.country?.code,
    os: osClass(userAgent),
  }, now);
  try {
    await store.set(key, "");
  } catch (error) {
    console.error("could not record", key, error?.message ?? error);
  }
  return done(204);
}
