// The counter's rules, run with plain node (`node --test test/`, or through
// tests/test_download_tracking.py with the rest of the suite).
import { test } from "node:test";
import assert from "node:assert/strict";
import { clean, hostOf, osClass, isBot, originAllowed, eventKey, handle } from "../lib/event.mjs";

const WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36";
const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 musical_ly_37.0";
const NOW = new Date("2026-12-06T10:20:30Z");

function memoryStore() {
  const keys = [];
  return { keys, set: async (key, value) => { keys.push([key, value]); } };
}

function beacon(fields, headers = {}) {
  return new Request("https://flashwatch.app/api/e", {
    method: "POST",
    headers: { "user-agent": WINDOWS, origin: "https://flashwatch.app", ...headers },
    body: new URLSearchParams(fields),
  });
}

test("a field is reduced to safe characters, never to the separator", () => {
  assert.equal(clean("TikTok", 32), "tiktok");
  assert.equal(clean("ads~fall/2026 v2", 32), "ads-fall-2026-v2");
  assert.equal(clean("", 32), "_");
  assert.equal(clean(null, 32), "_");
  assert.equal(clean("---", 32), "_");
  assert.equal(clean("x".repeat(80), 32).length, 32);
  assert.equal(clean("Flashwatch-win64.exe@v2.1.1", 64, "@"), "flashwatch-win64.exe@v2.1.1");
  assert.equal(clean("a@b", 64), "a-b");
});

test("a referrer is kept as its host only, and this site is no referrer", () => {
  assert.equal(hostOf("https://www.youtube.com/watch?v=secret"), "youtube.com");
  assert.equal(hostOf("m.youtube.com"), "m.youtube.com");
  assert.equal(hostOf("www.tiktok.com"), "tiktok.com");
  assert.equal(hostOf("flashwatch.app"), "_");
  assert.equal(hostOf("https://www.flashwatch.app/#install"), "_");
  assert.equal(hostOf(""), "_");
  assert.equal(hostOf("not a url/"), "_");
});

test("the device class is coarse", () => {
  assert.equal(osClass(WINDOWS), "windows");
  assert.equal(osClass(IPHONE), "ios");
  assert.equal(osClass("Mozilla/5.0 (Linux; Android 14; Pixel 8) Mobile"), "android");
  assert.equal(osClass("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0)"), "mac");
  assert.equal(osClass("Mozilla/5.0 (X11; CrOS x86_64 14541.0.0)"), "chromeos");
  assert.equal(osClass("Mozilla/5.0 (X11; Linux x86_64)"), "linux");
  assert.equal(osClass(""), "other");
});

test("robots are recognised", () => {
  assert.ok(isBot("Mozilla/5.0 (compatible; Googlebot/2.1)"));
  assert.ok(isBot("Mozilla/5.0 HeadlessChrome/131.0"));
  assert.ok(isBot("curl/8.4.0"));
  assert.ok(isBot(""));
  assert.ok(!isBot(WINDOWS));
  assert.ok(!isBot(IPHONE));
});

test("only the site's own pages may post", () => {
  assert.ok(originAllowed("https://flashwatch.app"));
  assert.ok(originAllowed("https://www.flashwatch.app"));
  assert.ok(originAllowed(null));
  assert.ok(!originAllowed("https://evil.example"));
  assert.ok(!originAllowed("https://flashwatch.app.evil.example"));
});

test("the key carries the event and is unique", () => {
  const key = eventKey({ kind: "visit", src: "tiktok", cmp: "", from: "www.tiktok.com",
                         country: "FR", os: "ios", detail: "" }, NOW, "abc123");
  assert.equal(key, `e/2026-12-06/visit~tiktok~_~tiktok.com~fr~ios~_~${NOW.getTime().toString(36)}abc123`);
  assert.notEqual(eventKey({ kind: "visit" }, NOW), eventKey({ kind: "visit" }, NOW));
});

test("a visit is stored with the country and device the server sees", async () => {
  const store = memoryStore();
  const response = await handle(beacon({ k: "visit", src: "TikTok", cmp: "flash-01", from: "tiktok.com" },
                                       { "user-agent": IPHONE }),
                                { geo: { country: { code: "DE" } } }, { store, now: NOW });
  assert.equal(response.status, 204);
  assert.equal(store.keys.length, 1);
  const [key, value] = store.keys[0];
  assert.match(key, /^e\/2026-12-06\/visit~tiktok~flash-01~tiktok\.com~de~ios~_~[0-9a-z]+$/);
  assert.equal(value, "");
});

test("a download keeps which file the link pointed at", async () => {
  const store = memoryStore();
  await handle(beacon({ k: "download", src: "", from: "", d: "Flashwatch-win64.exe@v2.1.1" }),
               {}, { store, now: NOW });
  assert.match(store.keys[0][0], /^e\/2026-12-06\/download~_~_~_~_~windows~flashwatch-win64\.exe@v2\.1\.1~/);
});

test("a visit has no file, whatever the page sends", async () => {
  const store = memoryStore();
  await handle(beacon({ k: "visit", d: "something" }), {}, { store, now: NOW });
  assert.match(store.keys[0][0], /~windows~_~/);
});

test("what is not a beacon from the site stores nothing", async () => {
  const store = memoryStore();
  const get = await handle(new Request("https://flashwatch.app/api/e"), {}, { store });
  assert.equal(get.status, 405);
  const foreign = await handle(beacon({ k: "visit" }, { origin: "https://evil.example" }), {}, { store });
  assert.equal(foreign.status, 403);
  const robot = await handle(beacon({ k: "visit" }, { "user-agent": "Googlebot/2.1" }), {}, { store });
  assert.equal(robot.status, 204);
  const unknown = await handle(beacon({ k: "purchase" }), {}, { store });
  assert.equal(unknown.status, 400);
  const huge = await handle(beacon({ k: "visit", src: "x".repeat(3000) }), {}, { store });
  assert.equal(huge.status, 413);
  assert.equal(store.keys.length, 0);
});

test("a storage failure is swallowed, never shown to the visitor", async () => {
  const broken = { set: async () => { throw new Error("blobs down"); } };
  const original = console.error;
  console.error = () => {};
  try {
    const response = await handle(beacon({ k: "visit" }), {}, { store: broken });
    assert.equal(response.status, 204);
  } finally {
    console.error = original;
  }
});
