"use strict";

const services = document.querySelector("#services");
const serviceTemplate = document.querySelector("#service-template");
const windowTemplate = document.querySelector("#window-template");
const refreshButton = document.querySelector("#refresh");
const interval = document.querySelector("#interval");
const statusLine = document.querySelector("#check-status");
const preferenceLine = document.querySelector("#refresh-preference");
const preferenceKey = "quota-refresh-seconds";
const defaultSeconds = Number(interval.querySelector("option[selected]").value);
const overrideMs = 6 * 60 * 60 * 1000;
const supportedSeconds = new Set([...interval.options].map(option => Number(option.value)));
const labels = { five_hour: "5-hour window", weekly: "Weekly window" };
const statusLabels = {
  available: "Snapshot available",
  waiting: "Waiting for monitor",
  unavailable: "Unavailable",
  stale: "Last known data",
};
const timestampFormat = new Intl.DateTimeFormat(undefined, {
  month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
});
const percentFormat = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 });
let timer;
let refreshing = false;
let lastCheck = null;
let preference = readPreference();

function renderWindow(label, windowData) {
  const section = windowTemplate.content.firstElementChild.cloneNode(true);
  section.querySelector("h3").textContent = label;
  const reset = section.querySelector(".reset-time");
  if (!windowData) {
    reset.textContent = "No quota data";
    return section;
  }

  const used = windowData.used_percent;
  section.querySelector(".amount-value").textContent = `${percentFormat.format(used)}%`;
  section.querySelector(".amount-unit").textContent = "used";
  section.querySelector(".track").hidden = true;
  const meter = section.querySelector("progress");
  meter.hidden = false;
  meter.value = used;
  meter.setAttribute("aria-label", `${label} used`);
  if (used >= 90) meter.classList.add("near-limit");

  if (windowData.resets_at === null) {
    reset.textContent = "Reset time unavailable";
  } else {
    const resetTime = windowData.resets_at * 1000;
    const prefix = resetTime <= Date.now() ? "Scheduled reset passed · " : "Resets ";
    reset.textContent = prefix + timestampFormat.format(resetTime);
  }
  return section;
}

function renderService(service) {
  const card = serviceTemplate.content.firstElementChild.cloneNode(true);
  card.dataset.service = service.id;
  card.querySelector("h2").textContent = service.name;
  const state = card.querySelector(".source-status");
  state.dataset.status = service.status;
  state.textContent = statusLabels[service.status];
  const windows = card.querySelector(".windows");
  for (const [key, label] of Object.entries(labels)) {
    windows.append(renderWindow(label, service.snapshot?.windows[key]));
  }
  const footer = card.querySelector(".service-footer");
  if (service.snapshot) {
    const updated = document.createElement("p");
    updated.textContent = `Snapshot · ${timestampFormat.format(service.snapshot.observed_at * 1000)}`;
    footer.append(updated);
  }
  if (service.message || service.status === "waiting") {
    const detail = document.createElement("p");
    detail.textContent = service.message || `Waiting for ${service.id}.json`;
    footer.append(detail);
  }
  return card;
}

function readPreference() {
  try {
    const saved = JSON.parse(localStorage.getItem(preferenceKey));
    if (saved === 0 || saved?.seconds === 0) return { seconds: 0 };
    if (supportedSeconds.has(saved?.seconds) && saved.seconds !== defaultSeconds
        && Number.isFinite(saved.expiresAt) && saved.expiresAt > Date.now()) return saved;
  } catch {
    // Expired or unreadable storage uses the default.
  }
  return null;
}

function activePreference(now) {
  if (preference?.expiresAt <= now) preference = null;
  return preference ?? { seconds: defaultSeconds };
}

function scheduleRefresh() {
  clearTimeout(timer);
  const now = Date.now();
  const { seconds, expiresAt } = activePreference(now);
  interval.value = String(seconds);
  preferenceLine.hidden = expiresAt === undefined;
  if (expiresAt !== undefined) {
    preferenceLine.textContent = `Returns to every 6 hours · ${timestampFormat.format(expiresAt)}`;
  }
  if (refreshing || lastCheck === null || seconds === 0) return;
  const nextCheck = lastCheck + seconds * 1000;
  if (nextCheck <= now) {
    void refresh(false);
  } else {
    timer = setTimeout(scheduleRefresh, Math.min(nextCheck, expiresAt ?? Infinity) - now);
  }
}

async function refresh(manual) {
  if (refreshing) return;
  clearTimeout(timer);
  refreshing = true;
  refreshButton.disabled = true;
  statusLine.textContent = "Checking quotas…";
  try {
    const headers = { "X-Quota-Refresh": "1" };
    if (!manual) {
      headers["X-Quota-Max-Age"] = String(activePreference(Date.now()).seconds || defaultSeconds);
    }
    const response = await fetch("/api/refresh", {
      method: "POST",
      headers,
      signal: AbortSignal.timeout(25_000),
    });
    if (!response.ok) throw new Error("Refresh failed");
    const data = await response.json();
    services.replaceChildren(...data.services.map(renderService));
    lastCheck = data.checked_at * 1000;
    statusLine.textContent = `Last checked · ${timestampFormat.format(data.checked_at * 1000)}`;
  } catch {
    lastCheck = Date.now();
    statusLine.textContent = services.childElementCount
      ? "Refresh failed. Showing the previous check."
      : "Could not reach the dashboard server. Try Refresh.";
  } finally {
    refreshButton.disabled = false;
    refreshing = false;
    scheduleRefresh();
  }
}

interval.addEventListener("change", () => {
  const seconds = Number(interval.value);
  preference = seconds === defaultSeconds ? null : {
    seconds, expiresAt: seconds === 0 ? undefined : Date.now() + overrideMs,
  };
  try {
    if (preference) localStorage.setItem(preferenceKey, JSON.stringify(preference));
    else localStorage.removeItem(preferenceKey);
  } catch {
    // Use the selection for this page.
  }
  scheduleRefresh();
});
window.addEventListener("storage", event => {
  if (event.key !== preferenceKey && event.key !== null) return;
  preference = readPreference();
  scheduleRefresh();
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) scheduleRefresh();
});
refreshButton.addEventListener("click", () => refresh(true));
scheduleRefresh();
refresh(false);
