"use strict";

const services = document.querySelector("#services");
const serviceTemplate = document.querySelector("#service-template");
const windowTemplate = document.querySelector("#window-template");
const refreshButton = document.querySelector("#refresh");
const interval = document.querySelector("#interval");
const statusLine = document.querySelector("#check-status");
const preferenceKey = "quota-refresh-seconds";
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

function scheduleRefresh() {
  clearTimeout(timer);
  const seconds = Number(interval.value);
  if (!refreshing && seconds > 0) timer = setTimeout(refresh, seconds * 1000);
}

async function refresh() {
  if (refreshing) return;
  clearTimeout(timer);
  refreshing = true;
  refreshButton.disabled = true;
  statusLine.textContent = "Checking quotas…";
  try {
    const response = await fetch("/api/refresh", {
      method: "POST",
      headers: { "X-Quota-Refresh": "1" },
      signal: AbortSignal.timeout(25_000),
    });
    if (!response.ok) throw new Error("Refresh failed");
    const data = await response.json();
    services.replaceChildren(...data.services.map(renderService));
    statusLine.textContent = `Last checked · ${timestampFormat.format(data.checked_at * 1000)}`;
  } catch {
    statusLine.textContent = services.childElementCount
      ? "Refresh failed. Showing the previous check."
      : "Could not reach the dashboard server. Try Refresh.";
  } finally {
    refreshButton.disabled = false;
    refreshing = false;
    scheduleRefresh();
  }
}

try {
  const saved = localStorage.getItem(preferenceKey);
  if ([...interval.options].some(option => option.value === saved)) interval.value = saved;
} catch {
  // The control also works when browser storage is unavailable.
}

interval.addEventListener("change", () => {
  try {
    localStorage.setItem(preferenceKey, interval.value);
  } catch {
    // Use the selection for this page.
  }
  scheduleRefresh();
});
refreshButton.addEventListener("click", refresh);
refresh();
