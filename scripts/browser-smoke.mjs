// Browser smoke test: drives headless Chrome over the DevTools protocol through
// the main routes of a running Calavera and reports console errors.
// Read-only: it queues nothing and changes no settings.
//
// Needs Node 22+ (built-in fetch and WebSocket) and a Chrome started with
// --remote-debugging-port=9222. See docs/DEVELOPMENT.md for the two commands.
//
//   BASE=http://127.0.0.1:8080 CHROME_HOST=127.0.0.1 node scripts/browser-smoke.mjs
//
// BASE must use a host name the UI answers to (an IP address, ALLOWED_HOSTS
// or localhost); any other name gets 421. With Calavera's own login on (the
// default), PASSWORD is its password: the test checks the sign-in page, then
// signs this Chrome in, and the session cookie serves every tab after.
import dns from "node:dns/promises";
const host = (await dns.lookup(process.env.CHROME_HOST ?? "chrome")).address;
const base = process.env.BASE;
async function page(url) {
  const target = await (await fetch(`http://${host}:9222/json/new?${encodeURIComponent(url)}`, { method: "PUT" })).json();
  const ws = new WebSocket(target.webSocketDebuggerUrl.replace(/ws:\/\/[^/]+/, `ws://${host}:9222`));
  await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
  let id = 0; const pending = new Map(); const errors = [];
  ws.onmessage = (m) => { const d = JSON.parse(m.data);
    if (d.id && pending.has(d.id)) { pending.get(d.id)(d.result); pending.delete(d.id); }
    if (d.method === "Runtime.exceptionThrown") errors.push(d.params.exceptionDetails.exception?.description?.split("\n")[0] ?? "exception");
    if (d.method === "Log.entryAdded" && d.params.entry.level === "error") errors.push(d.params.entry.text.slice(0, 140)); };
  const send = (method, params = {}) => new Promise((r) => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
  await send("Runtime.enable"); await send("Log.enable");
  const ev = async (expression) => (await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result.value;
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  // Close the tab as well as the socket: every open tab keeps an event
  // stream to the app, and a browser allows only a few connections per site.
  const close = async () => { ws.close(); await fetch(`http://${host}:9222/json/close/${target.id}`).catch(() => {}); };
  return { ev, wait, errors, close };
}
const text = `(document.querySelector("main")?.innerText || "").replace(/\\s+/g, " ").slice(0, 110)`;
const results = [];
const check = (name, ok, detail) => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? "  | " + detail : ""}`); };

let p;
if (process.env.PASSWORD) {
  p = await page(base + "/"); await p.wait(2500);
  check("the sign-in page renders", await p.ev(`!!document.querySelector("#gate-password")`), await p.ev(text));
  const status = await p.ev(`fetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password: ${JSON.stringify(process.env.PASSWORD)} }) }).then((r) => r.status)`);
  check("signing in works", status === 200, `HTTP ${status}`);
  check("no errors on the sign-in page", p.errors.length === 0, p.errors.join(" ; ")); await p.close();
}

p = await page(base + "/nope"); await p.wait(3500);
check("unknown path redirects to search, the start page", (await p.ev("location.pathname")) === "/search" && (await p.ev(`!!document.querySelector("input[type=search]")`)), await p.ev(text));
await p.ev(`document.querySelector('.sidebar a[href="/settings"], .tabbar a[href="/settings"]').click()`); await p.wait(1500);
check("menu click opens Settings", (await p.ev("location.pathname")) === "/settings" && /Convert to FLAC/i.test(await p.ev(`document.querySelector("main").innerText`)));
check("current page is marked in the menu", /settings/i.test(await p.ev(`document.querySelector('.sidebar a.active, .tabbar a.active')?.innerText ?? ""`)));
await p.ev("history.back()"); await p.wait(1200);
check("browser back returns to search", (await p.ev("location.pathname")) === "/search");
check("no errors on these pages", p.errors.length === 0, p.errors.join(" ; ")); await p.close();

p = await page(base + "/queue"); await p.wait(3000);
check("queue page renders", /Queue/.test(await p.ev(`document.querySelector("h1")?.innerText ?? ""`)), await p.ev(text));
check("no errors on the queue", p.errors.length === 0, p.errors.join(" ; ")); await p.close();

p = await page(base + "/search?q=hatebreed"); await p.wait(6000);
const tiles = await p.ev(`document.querySelectorAll("article.album-tile").length`);
check("search from URL shows albums", tiles > 0, `${tiles} album tiles, field="${await p.ev(`document.querySelector('input[type=search]').value`)}"`);
const albumHref = await p.ev(`document.querySelector("article.album-tile a.cover-link")?.getAttribute("href")`);
check("album tiles link to their album page", /^\/album\/\d+\?sf=[a-z]{2}$/.test(albumHref ?? ""), albumHref);
await p.ev(`document.querySelector('.artist-strip a')?.click()`); await p.wait(5000);
check("an artist opens the artist page", /^\/artist\/\d+$/.test(await p.ev("location.pathname")) && (await p.ev(`document.querySelectorAll("article.album-tile").length`)) > 0, await p.ev(`document.querySelector("h1")?.innerText`));
check("no errors on search/artist", p.errors.length === 0, p.errors.join(" ; ")); await p.close();

if (albumHref) {
  p = await page(base + albumHref); await p.wait(5000);
  const rows = await p.ev(`document.querySelectorAll(".track").length`);
  const selectable = await p.ev(`document.querySelectorAll(".track input:not(:disabled)").length`);
  const label = await p.ev(`document.querySelector(".actionbar .btn-filled")?.innerText.replace(/\\s+/g, " ").trim()`);
  const device = await p.ev(`document.querySelector(".actionbar .btn-device")?.innerText.replace(/\\s+/g, " ").trim()`);
  check("album page lists its songs with both buttons", rows > 0 && Boolean(label) && device === "Download", `${rows} songs, ${selectable} selectable, buttons "${device}" and "${label}"`);
  if (selectable > 1) {
    await p.ev(`document.querySelector(".track input:not(:disabled)").closest("label").click()`); await p.wait(300);
    const after = await p.ev(`document.querySelector(".actionbar .btn-filled")?.innerText.replace(/\\s+/g, " ").trim()`);
    check("unticking a song changes the button", after !== label, `"${after}"`);
  }
  check("no errors on the album page", p.errors.length === 0, p.errors.join(" ; ")); await p.close();
}

p = await page(base + "/account"); await p.wait(3000);
check("account page renders status", /Apple Music/i.test(await p.ev(`document.querySelector("main").innerText`)), await p.ev(text));
if (process.env.PASSWORD) {
  const list = await p.ev(`document.querySelector('[aria-label="Signed-in browsers"]')?.innerText.replace(/\\s+/g, " ") ?? ""`);
  check("the account page lists this browser", /This browser/.test(list), list.slice(0, 110));
}
check("covers allowed by CSP (no errors)", p.errors.length === 0, p.errors.join(" ; ")); await p.close();
console.log(results.every(Boolean) ? "ALL PASS" : "SOME FAILED");
process.exit(results.every(Boolean) ? 0 : 1);
