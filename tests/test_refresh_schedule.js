"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const web = path.join(__dirname, "../web");
const script = fs.readFileSync(path.join(web, "dashboard.js"), "utf8");
const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
const options = [...html.matchAll(/<option value="(\d+)"( selected)?>/g)]
  .map(([, value, selected]) => ({ value, selected: Boolean(selected) }));
const defaultOption = options.find(option => option.selected);
const hour = 60 * 60 * 1000;
const start = 1796389200000;
const preferenceKey = "quota-refresh-seconds";

function element() {
  return {
    events: {},
    addEventListener(name, handler) { this.events[name] = handler; },
    replaceChildren() {},
  };
}

async function openDashboard({ clock, storage = new Map(), cache = {}, authoritative = false }) {
  const interval = {
    ...element(),
    value: defaultOption.value,
    options,
    querySelector: () => defaultOption,
  };
  const refresh = element();
  const elements = new Map([
    ["#interval", interval],
    ["#refresh", refresh],
    ["#services", element()],
    ["#check-status", element()],
    ["#refresh-preference", element()],
  ]);
  let timer;
  const requests = [];
  vm.runInNewContext(script, {
    document: { ...element(), querySelector: id => elements.get(id) ?? element() },
    window: element(),
    Date: { now: () => clock.now },
    AbortSignal: { timeout() {} },
    localStorage: {
      getItem: key => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
      removeItem: key => storage.delete(key),
    },
    setTimeout: (callback, delay) => { timer = { callback, at: clock.now + delay }; },
    clearTimeout: () => { timer = undefined; },
    fetch: async (url, { headers, method, body } = {}) => {
      if (url === "/api/settings") {
        if (method === "POST") {
          const { seconds } = JSON.parse(body);
          cache.preference = { seconds };
          if (seconds && seconds !== 21600) cache.preference.expiresAt = clock.now + 6 * hour;
        }
        if (cache.preference?.expiresAt <= clock.now) cache.preference = null;
        return { ok: true, json: async () => cache.preference ?? { seconds: 21600 } };
      }
      const maxAge = headers["X-Quota-Max-Age"];
      requests.push(maxAge);
      const now = clock.now / 1000;
      const effectiveAge = authoritative && !headers["X-Quota-Manual"]
        ? (cache.preference?.seconds ?? 21600) : maxAge;
      if (cache.checked === undefined || !effectiveAge || now - cache.checked >= Number(effectiveAge)) {
        cache.checked = now;
      }
      return { ok: true, json: async () => ({ checked_at: cache.checked, services: [],
        ...(authoritative ? { preference: cache.preference ?? { seconds: 21600 } } : {}) }) };
    },
  });
  await settle();

  return {
    requests,
    interval,
    next: () => timer?.at,
    async select(seconds) {
      interval.value = String(seconds);
      await interval.events.change();
      await settle();
    },
    async wake() {
      assert.ok(timer && clock.now >= timer.at);
      timer.callback();
      await settle();
    },
    async manualRefresh() {
      await refresh.events.click();
    },
  };
}

function settle() {
  return new Promise(resolve => setImmediate(resolve));
}

test("default and legacy settings use six hours, and reopening keeps the cached deadline", async () => {
  const clock = { now: start };
  const storage = new Map([[preferenceKey, "120"]]);
  const cache = {};
  const first = await openDashboard({ clock, storage, cache });
  assert.equal(first.interval.value, "21600");
  assert.equal(first.next(), start + 6 * hour);
  clock.now += 5 * hour;
  const reopened = await openDashboard({ clock, storage, cache });
  assert.deepEqual(reopened.requests, ["21600"]);
  assert.equal(reopened.next(), start + 6 * hour);
});

test("a shorter selection survives reopening but expires without an extra lookup", async () => {
  const clock = { now: start };
  const storage = new Map();
  const cache = {};
  const first = await openDashboard({ clock, storage, cache });
  await first.select(14400);
  assert.equal(first.next(), start + 4 * hour);
  clock.now += 4 * hour;
  await first.wake();
  assert.deepEqual(first.requests, ["21600", "14400"]);
  assert.equal(first.next(), start + 6 * hour);

  clock.now += hour;
  const reopened = await openDashboard({ clock, storage, cache });
  assert.equal(reopened.interval.value, "14400");
  assert.equal(reopened.next(), start + 6 * hour);
  clock.now += hour;
  await reopened.wake();
  assert.equal(reopened.interval.value, "21600");
  assert.deepEqual(reopened.requests, ["14400"]);
  assert.equal(reopened.next(), start + 10 * hour);

  const afterExpiry = await openDashboard({ clock, storage, cache });
  assert.deepEqual(afterExpiry.requests, ["21600"]);
  assert.equal(afterExpiry.interval.value, "21600");
});

test("Off persists and manual refresh still requests a new check", async () => {
  const clock = { now: start };
  const storage = new Map();
  const cache = {};
  const first = await openDashboard({ clock, storage, cache });
  await first.select(0);
  clock.now += 7 * hour;
  const reopened = await openDashboard({ clock, storage, cache });
  assert.equal(reopened.interval.value, "0");
  assert.equal(reopened.next(), undefined);
  await reopened.manualRefresh();
  assert.deepEqual(reopened.requests, ["21600", undefined]);
  assert.equal(reopened.next(), undefined);
});

test("a stale tab adopts the server interval without repeating cached checks", async () => {
  const clock = { now: start };
  const cache = {};
  const page = await openDashboard({ clock, cache, authoritative: true });
  await page.select(120);
  cache.preference = { seconds: 21600 };
  clock.now += 120000;
  await page.wake();
  assert.equal(page.interval.value, "21600");
  assert.equal(page.next(), start + 6 * hour);
  assert.equal(page.requests.length, 2);
});
