"use strict";
const $ = (id) => document.getElementById(id);
const state = {
  analyst: null,
  data: null,
  truck: "T-01",
  highlight: null,
  request: 0,
  seen: new Set(),
  received: new Set(),
  zoom: null,
  hover: null,
  drag: null,
  chartGeometry: null,
  playing: false,
  replayTimer: null,
  scenario: null,
  replayIds: new Set(),
  chatBusy: false,
  resumeChat: false,
};
const minute = 60000;
const time = (value) => (value ? value.slice(11, 16) : "–");
const reading = (value) =>
  value == null ? "–" : `${Number(value).toFixed(1)} °C`;
const label = (value) =>
  ({
    open: "Open incident",
    pending: "Pending breach",
    in_range: "In range",
    inactive: "Inactive",
    awaiting: "Awaiting data",
    stale: "Stale",
    current: "Current",
    recovered: "Recovered",
  })[value] || value;
const node = (name, text, className) => {
  const element = document.createElement(name);
  if (text != null) element.textContent = text;
  if (className) element.className = className;
  return element;
};
const notice = (text) => {
  $("notice").textContent = text || "";
  $("notice").hidden = !text;
};
const failure = (error) =>
  notice(error.message || "Could not refresh. Try again.");

async function api(path, payload, options = {}) {
  const headers = {};
  if (payload && state.analyst) headers["X-Frostiq-Csrf"] = state.analyst.csrf;
  if (payload) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    headers,
    method: payload ? "POST" : "GET",
    body: payload ? JSON.stringify(payload) : undefined,
    signal: options.signal,
  });
  const content = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(
      content.error || `Request failed (HTTP ${response.status}).`,
    );
    error.status = response.status;
    throw error;
  }
  return content;
}

function draw() {
  const row = state.data?.trucks.find(
    (truck) => truck.truck_id === state.truck,
  );
  const samples = row?.samples || [];
  const canvas = $("chart");
  const ratio = window.devicePixelRatio || 1;
  const width = Math.max(canvas.clientWidth, 220),
    height = canvas.clientHeight || 290;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const ctx = canvas.getContext("2d");
  ctx.scale(ratio, ratio);
  ctx.font = "12px system-ui";
  ctx.fillStyle = "#577084";

  state.chartGeometry = null;
  updateChartWarning(row, samples);
  if (!row || !samples.length) {
    ctx.fillText("No readings for this truck at the selected time.", 14, 35);
    return;
  }
  const limits = [row.policy.lower_c, row.policy.upper_c].filter(
    (value) => value !== null,
  );
  const values = samples.map((sample) => sample.c).concat(limits);
  const lo = Math.floor(Math.min(...values) - 1),
    hi = Math.ceil(Math.max(...values) + 1);
  const fullStart = Date.parse(state.data.start || samples[0].at);
  const fullEnd = Math.max(
    fullStart + minute,
    Date.parse(state.data.end || state.data.at || samples.at(-1).at),
  );
  const first = state.zoom?.[0] ?? fullStart;
  const last = state.zoom?.[1] ?? fullEnd;
  const left = 48,
    right = width - 22,
    top = 18,
    base = height - 30;
  const x = (stamp) =>
    left + ((Date.parse(stamp) - first) / (last - first)) * (right - left);
  const y = (value) => base - ((value - lo) / (hi - lo)) * (base - top);
  const mapTime = (pixel) =>
    first +
    ((Math.min(right, Math.max(left, pixel)) - left) * (last - first)) /
      (right - left);
  state.chartGeometry = { samples, first, last, fullStart, fullEnd, mapTime };
  for (const gap of telemetryGaps(row, samples, state.data.at)) {
    const from = Math.max(left, x(gap.from)),
      to = Math.min(right, x(gap.to));
    if (to > from) {
      ctx.fillStyle = "#fff0cd";
      ctx.fillRect(from, top, to - from, base - top);
    }
  }
  if (state.highlight && state.highlight.truck_id === state.truck) {
    const from = Math.max(left, x(state.highlight.start));
    const to = Math.min(right, x(state.highlight.end));
    ctx.fillStyle = "#dff3ec";
    if (to >= from) ctx.fillRect(from, top, Math.max(2, to - from), base - top);
  }
  for (let i = 0; i <= 4; i++) {
    const temp = lo + ((hi - lo) * i) / 4;
    ctx.strokeStyle = "#e1e9ee";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(left, y(temp));
    ctx.lineTo(right, y(temp));
    ctx.stroke();
    ctx.fillStyle = "#577084";
    ctx.fillText(temp.toFixed(1), 3, y(temp) + 4);
  }
  for (let i = 0; i <= 4; i++) {
    const at = new Date(first + ((last - first) * i) / 4).toISOString();
    ctx.fillText(time(at), x(at) - 15, height - 9);
  }
  ctx.save();
  ctx.beginPath();
  ctx.rect(left, top, right - left, base - top);
  ctx.clip();
  ctx.strokeStyle = "#a46e08";
  ctx.setLineDash([5, 5]);
  for (const value of limits) {
    ctx.beginPath();
    ctx.moveTo(left, y(value));
    ctx.lineTo(right, y(value));
    ctx.stroke();
  }
  ctx.setLineDash([]);
  ctx.strokeStyle = "#087a72";
  ctx.lineWidth = 2;
  ctx.beginPath();
  for (let i = 0; i < samples.length; i++) {
    const sample = samples[i];
    if (
      !i ||
      (Date.parse(sample.at) - Date.parse(samples[i - 1].at)) / minute >
        row.policy.max_gap_minutes
    )
      ctx.moveTo(x(sample.at), y(sample.c));
    else ctx.lineTo(x(sample.at), y(sample.c));
  }
  ctx.stroke();
  ctx.fillStyle = "#087a72";
  for (const sample of samples) {
    ctx.beginPath();
    ctx.arc(x(sample.at), y(sample.c), 3, 0, Math.PI * 2);
    ctx.fill();
  }
  for (const incident of state.data.incidents) {
    if (
      incident.truck_id !== state.truck ||
      incident.shipment_id !== row.shipment_id
    )
      continue;
    for (const [stamp, color] of [
      [incident.confirmed_at, "#a43127"],
      [incident.recovered_at, "#218557"],
    ]) {
      if (!stamp || x(stamp) < left || x(stamp) > right) continue;
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(x(stamp), top);
      ctx.lineTo(x(stamp), base);
      ctx.stroke();
    }
  }
  if (state.hover !== null && samples[state.hover]) {
    const sample = samples[state.hover],
      px = x(sample.at);
    ctx.lineWidth = 1;
    ctx.strokeStyle = "#506b7e";
    ctx.beginPath();
    ctx.moveTo(px, top);
    ctx.lineTo(px, base);
    ctx.stroke();
    ctx.fillStyle = "#173d4b";
    ctx.beginPath();
    ctx.arc(px, y(sample.c), 5, 0, Math.PI * 2);
    ctx.fill();
  }
  if (state.drag) {
    const from = x(new Date(state.drag.from).toISOString()),
      to = x(new Date(state.drag.to).toISOString());
    ctx.fillStyle = "#71c2b457";
    ctx.fillRect(Math.min(from, to), top, Math.abs(to - from), base - top);
  }
  ctx.restore();
  canvas.setAttribute(
    "aria-label",
    `${row.truck_id} temperature chart, ${samples.length} readings, latest ${reading(row.latest_c)}`,
  );
}

function telemetryGaps(row, samples, cursor) {
  const gaps = [];
  if (!row || !samples.length || !cursor) return gaps;
  const maximum = row.policy.max_gap_minutes * minute;
  for (let index = 1; index < samples.length; index++) {
    const from = samples[index - 1].at,
      to = samples[index].at;
    if (Date.parse(to) - Date.parse(from) > maximum) gaps.push({ from, to });
  }
  if (
    row.freshness === "stale" &&
    Date.parse(cursor) - Date.parse(samples.at(-1).at) > maximum
  ) {
    gaps.push({ from: samples.at(-1).at, to: cursor });
  }
  return gaps;
}

function updateChartWarning(row, samples) {
  const warning = $("chartWarning");
  const gaps = telemetryGaps(row, samples, state.data?.at);
  const latest = gaps.at(-1);
  warning.hidden =
    !row ||
    (!latest && row.freshness !== "stale" && row.freshness !== "awaiting");
  if (!row) return;
  const details = latest
    ? `Telemetry gap ${time(latest.from)}–${time(latest.to)} · ${Math.floor((Date.parse(latest.to) - Date.parse(latest.from)) / minute)} min. Temperature is unknown in this interval.`
    : row.freshness === "stale"
      ? "Telemetry is overdue. The current temperature is unknown."
      : "Awaiting the first reading.";
  warning.textContent =
    details +
    (row.open_incident && row.freshness === "stale"
      ? " The confirmed incident remains open."
      : "");
}

function resetChart() {
  state.zoom = null;
  state.hover = null;
  state.drag = null;
  $("chartDetail").textContent =
    "Hover or tap a point to inspect a reading. Drag to zoom.";
}

function inspectPoint(index) {
  const samples = state.chartGeometry?.samples;
  if (!samples?.length) return;
  state.hover = Math.max(0, Math.min(samples.length - 1, index));
  const sample = samples[state.hover];
  $("chartDetail").textContent =
    `${time(sample.at)} · ${reading(sample.c)} observed`;
  draw();
}

function nearestPoint(stamp) {
  const chart = state.chartGeometry;
  return chart.samples.reduce(
    (best, sample, index) =>
      Math.abs(Date.parse(sample.at) - stamp) <
      Math.abs(Date.parse(chart.samples[best].at) - stamp)
        ? index
        : best,
    0,
  );
}
const canvas = $("chart");
function pointerTime(event) {
  return state.chartGeometry.mapTime(
    event.clientX - canvas.getBoundingClientRect().left,
  );
}
canvas.addEventListener("pointermove", (event) => {
  if (!state.chartGeometry) return;
  const stamp = pointerTime(event);
  if (state.drag) {
    state.drag.to = stamp;
    draw();
  } else {
    inspectPoint(nearestPoint(stamp));
  }
});
canvas.addEventListener("pointerdown", (event) => {
  if (!state.chartGeometry || event.button !== 0) return;
  const stamp = pointerTime(event);
  state.drag = { from: stamp, to: stamp, x: event.clientX };
  canvas.setPointerCapture(event.pointerId);
});
canvas.addEventListener("pointerup", (event) => {
  if (!state.drag || !state.chartGeometry) return;
  const stamp = pointerTime(event),
    start = state.drag.from;
  const moved = Math.abs(event.clientX - state.drag.x);
  state.drag = null;
  if (moved > 10 && Math.abs(start - stamp) > minute) {
    state.zoom = [Math.min(start, stamp), Math.max(start, stamp)];
    draw();
  } else {
    inspectPoint(nearestPoint(stamp));
  }
});
canvas.addEventListener("pointercancel", () => {
  state.drag = null;
  draw();
});
canvas.addEventListener("keydown", (event) => {
  if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
  event.preventDefault();
  inspectPoint((state.hover ?? -1) + (event.key === "ArrowRight" ? 1 : -1));
});
function zoom(factor) {
  const chart = state.chartGeometry;
  if (!chart) return;
  const middle = (chart.first + chart.last) / 2;
  const radius = Math.max(minute, ((chart.last - chart.first) * factor) / 2);
  state.zoom = [
    Math.max(chart.fullStart, middle - radius),
    Math.min(chart.fullEnd, middle + radius),
  ];
  draw();
}
$("zoomIn").onclick = () => zoom(0.6);
$("zoomOut").onclick = () => zoom(1.7);
$("resetZoom").onclick = () => {
  resetChart();
  draw();
};
$("previousPoint").onclick = () => inspectPoint((state.hover ?? 1) - 1);
$("nextPoint").onclick = () => inspectPoint((state.hover ?? -1) + 1);

function drawQuality() {
  const rows = state.data.trucks.filter((truck) => truck.freshness === "stale");
  $("qualityBar").hidden = !rows.length;
  if (!rows.length) return;
  const truck = rows[0];
  $("qualityText").textContent =
    `${rows.length}${rows.length === 100 ? "+" : ""} truck${rows.length === 1 ? "" : "s"} overdue. ${truck.truck_id} · ${truck.last_at ? "Last seen " + time(truck.last_at) : "No reading observed"}. Missing telemetry leaves temperature unknown.`;
  $("inspectQuality").onclick = () => openTruck(truck.truck_id).catch(failure);
}

async function openTruck(truck) {
  await select(truck);
  $("chart").scrollIntoView({ behavior: "smooth", block: "center" });
}

let toastTimer;
function setPopover(open) {
  $("alertBar").hidden = !open;
  $("alertsLink").setAttribute("aria-expanded", String(open));
}

function showArrival(items) {
  if (!items.length) return;
  const stamp = time(items[0].confirmed_at);
  const trucks = items
    .slice(0, 3)
    .map((event) => event.truck_id)
    .join(", ");
  const message =
    items.length === 1
      ? `New alert · ${trucks} · ${stamp}`
      : `${items.length} new alerts · ${trucks} · ${stamp}`;
  $("announcement").textContent = message;
  $("toastText").textContent = message;
  $("alertToast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    $("alertToast").hidden = true;
  }, 6500);
}

let popoverRenderKey;
function drawAlerts() {
  const alerts = state.data?.incidents || [];
  const isUnread = (event) => !state.seen.has(event.id);
  const unread = alerts.filter(isUnread).length;
  $("alertBadge").textContent = unread > 99 ? "99+" : String(unread);
  $("alertBadge").hidden = !unread;
  $("alertsLink").setAttribute(
    "aria-label",
    unread ? `Notifications, ${unread} unread` : "Notifications",
  );
  $("alertSummary").textContent =
    `Replay · ${time(state.data?.at)} · ${unread} unread`;
  $("markSeen").disabled = !unread;
  const shown = alerts.slice(0, 12);
  const renderKey = JSON.stringify(
    shown.map((event) => [event.id, event.status, isUnread(event)]),
  );
  if (renderKey === popoverRenderKey) return;
  popoverRenderKey = renderKey;
  $("alertItems").replaceChildren(
    ...shown.map((event) => {
      const button = node("button", null, isUnread(event) ? "unread" : "");
      button.append(
        node(
          "strong",
          `${event.truck_id} · ${event.direction === "high" ? "Warm" : "Cold"} alert`,
        ),
        node(
          "small",
          `Confirmed ${time(event.confirmed_at)} · ${label(event.status)}${event.recovered_at ? ` at ${time(event.recovered_at)}` : ""}`,
        ),
      );
      button.onclick = () => {
        state.seen.add(event.id);
        setPopover(false);
        drawAlerts();
        openTruck(event.truck_id).catch(failure);
      };
      return button;
    }),
  );
  if (!alerts.length) {
    $("alertItems").append(
      node(
        "p",
        "No alerts by this replay time. Play the replay to see what opens.",
        "empty",
      ),
    );
  }
}
$("markSeen").onclick = () => {
  const feed = state.data?.incidents || [];
  for (const event of feed) state.seen.add(event.id);
  drawAlerts();
};
$("alertsLink").onclick = () => setPopover($("alertBar").hidden);
$("toastAction").onclick = () => {
  $("alertToast").hidden = true;
  setPopover(true);
  $("alertsLink").focus();
};
$("closeToast").onclick = () => {
  $("alertToast").hidden = true;
};
$("viewAllAlerts").onclick = () => {
  setPopover(false);
  $("incidentFilter").value = "history";
  $("incidentFilter").dispatchEvent(new Event("change"));
  $("incidentPanel").scrollIntoView({ behavior: "smooth", block: "center" });
};
document.addEventListener("click", (event) => {
  if (
    !$("alertBar").hidden &&
    !event.target.closest(".alert-anchor, #alertToast")
  )
    setPopover(false);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !$("alertBar").hidden) {
    setPopover(false);
    $("alertsLink").focus();
  }
});

function updateReview() {
  const data = state.data;
  const open = data.incidents.filter((item) => item.status === "open");
  const stale = data.trucks.filter((truck) => truck.freshness === "stale");
  const recovered = data.incidents.filter(
    (item) => item.status === "recovered",
  );
  const focus = state.scenario;
  const hero = $("review"),
    action = $("reviewAction");
  let title,
    message,
    kind = "",
    truckId;
  $("reviewKicker").textContent = `Seed replay · ${time(data.at)}`;
  if (focus === "gap" && stale.some((truck) => truck.truck_id === "T-04")) {
    title = "T-04 stopped reporting";
    kind = "data-gap";
    truckId = "T-04";
    message =
      "The last reading was at 08:30. A telemetry gap means its current temperature is unknown.";
  } else if (focus === "spike") {
    title = "T-02’s brief spike cleared";
    truckId = "T-02";
    message =
      "A warm reading at 08:10 returned to range at 08:15. No incident opened.";
  } else if (open.length && focus !== "recovery") {
    title = `${open.length} open temperature alert${open.length === 1 ? "" : "s"}`;
    kind = "urgent";
    truckId =
      open.find((item) => item.truck_id === state.truck)?.truck_id ||
      open[0].truck_id;
    message = `${open.map((item) => item.truck_id).join(" and ")} met the 10-minute confirmation rule above 8°C. Continued warm readings update the same alerts.`;
  } else if (stale.length) {
    title = "Telemetry needs attention";
    kind = "data-gap";
    truckId = stale[0].truck_id;
    message =
      "One or more active trucks are overdue. Review their last observed temperature.";
  } else if (recovered.length) {
    title = "Both seed incidents recovered";
    truckId = recovered[0].truck_id;
    message =
      "The first observed in-range reading closes the incident. Its evidence stays in the alert history.";
  } else {
    title = "No confirmed temperature alerts";
    message =
      "Play from the start or jump to a milestone to see why an alert opens, clears, or needs more data.";
  }
  hero.className = `review ${kind}`;
  $("reviewTitle").textContent = title;
  $("reviewText").textContent = message;
  action.hidden = !truckId;
  action.textContent = kind === "urgent" ? "Inspect alert" : "Inspect truck";
  action.onclick = () => {
    if (truckId) openTruck(truckId).catch(failure);
  };
  document
    .querySelectorAll("[data-scene]")
    .forEach((button) =>
      button.setAttribute(
        "aria-pressed",
        String(button.dataset.scene === focus),
      ),
    );
}

async function select(truck) {
  if (state.truck !== truck) resetChart();
  state.truck = truck;
  const row = state.data?.trucks.find((entry) => entry.truck_id === truck);
  $("truck").value = truck;
  $("policy").textContent = row
    ? `${row.policy.name} v${row.policy.version} · ${row.policy.lower_c == null ? "No lower limit" : reading(row.policy.lower_c)} / ${row.policy.upper_c == null ? "No upper limit" : reading(row.policy.upper_c)} · ${row.policy.confirmation_minutes} min confirmation`
    : "Select a truck to see its policy.";
  draw();
}

function fillSelect(element, entries) {
  element.replaceChildren(
    ...entries.map(([value, text]) => {
      const option = node("option", text);
      option.value = value;
      return option;
    }),
  );
}

function attention(row) {
  if (row.status === "open") return row.freshness === "stale" ? 0 : 1;
  if (row.freshness === "stale") return 2;
  return row.status === "pending" ? 3 : 4;
}
function drawFleet() {
  if (!state.data) return;
  const filter = $("fleetFilter").value,
    term = $("search").value.toLowerCase();
  const rows = state.data.trucks.filter(
    (truck) =>
      truck.truck_id.toLowerCase().includes(term) &&
      (filter === "all" ||
        (filter === "stale"
          ? truck.freshness === "stale"
          : truck.status === "open")),
  );
  $("fleet").replaceChildren(
    ...rows
      .sort(
        (a, b) =>
          attention(a) - attention(b) || a.truck_id.localeCompare(b.truck_id),
      )
      .map((truck) => {
        const row = node("tr"),
          first = node("td"),
          link = node("button", truck.truck_id);
        link.onclick = () => select(truck.truck_id).catch(failure);
        first.append(link);
        row.append(first);
        for (const text of [
          truck.shipment_id,
          reading(truck.latest_c),
          time(truck.last_at),
        ])
          row.append(node("td", text));
        for (const value of [truck.status, truck.freshness]) {
          const cell = node("td");
          cell.append(node("span", label(value), `badge ${value}`));
          row.append(cell);
        }
        return row;
      }),
  );
  if (!rows.length) {
    const row = node("tr"),
      cell = node("td", "No matching trucks.", "empty");
    cell.colSpan = 6;
    row.append(cell);
    $("fleet").append(row);
  }
}

function drawInbox() {
  if (!state.data) return;
  const history = $("incidentFilter").value === "history";
  const items = history
    ? state.data.incidents
    : state.data.incidents.filter((item) => item.status === "open");
  $("incidents").replaceChildren(
    ...items.map((event) => {
      const item = node("button", null, "event"),
        details = node(
          "span",
          `${event.truck_id} · ${event.direction === "high" ? "Warm" : "Cold"} excursion`,
        );
      details.append(
        node(
          "small",
          `Confirmed ${time(event.confirmed_at)} · ${reading(event.extreme_c)} extreme${event.recovered_at ? ` · Recovered ${time(event.recovered_at)}` : ""}`,
        ),
      );
      item.append(
        details,
        node("span", label(event.status), `badge ${event.status}`),
      );
      item.onclick = () => {
        state.seen.add(event.id);
        drawAlerts();
        openTruck(event.truck_id).catch(failure);
      };
      return item;
    }),
  );
  if (!items.length)
    $("incidents").append(
      node(
        "p",
        history ? "No incidents in history." : "No open incidents.",
        "empty",
      ),
    );
}

async function render() {
  const { data } = state;
  $("clock").textContent = `Replay · ${time(data.at)}`;
  $("total").textContent = data.trucks.length;
  $("openCount").textContent = data.incidents.filter(
    (incident) => incident.status === "open",
  ).length;
  $("staleCount").textContent = data.trucks.filter(
    (truck) => truck.freshness === "stale",
  ).length;
  fillSelect(
    $("truck"),
    data.trucks.map((row) => [row.truck_id, row.truck_id]),
  );
  if (!data.trucks.some((row) => row.truck_id === state.truck))
    state.truck = data.trucks[0]?.truck_id;
  drawFleet();
  drawInbox();
  drawQuality();
  drawAlerts();
  updateReview();
  await select(state.truck);
}

let replayController;
async function fetchReplay(at, { initial = false, announce = true } = {}) {
  replayController?.abort();
  const controller = new AbortController();
  replayController = controller;
  const serial = ++state.request;
  const suffix = at ? `?at=${encodeURIComponent(at)}` : "";
  for (let attempt = 1; attempt <= 4; attempt++) {
    try {
      let result = await api(`/api/replay${suffix}`, null, {
        signal: controller.signal,
      });
      if (serial !== state.request) return;
      if (initial && result.incidents.length) {
        const first = result.incidents.reduce((previous, current) =>
          current.confirmed_at < previous.confirmed_at ? current : previous,
        );
        state.scenario = "open";
        state.truck = first.truck_id === "T-05" ? "T-01" : first.truck_id;
        result = await api(
          `/api/replay?at=${encodeURIComponent(first.confirmed_at)}`,
          null,
          { signal: controller.signal },
        );
        if (serial !== state.request) return;
      }
      const previous = state.data?.at;
      const newEvents =
        previous && result.at > previous && announce
          ? result.incidents.filter(
              (event) =>
                event.confirmed_at > previous && !state.received.has(event.id),
            )
          : [];
      for (const event of result.incidents) {
        state.received.add(event.id);
        state.replayIds.add(event.id);
      }
      state.data = result;
      $("cursor").max =
        (Date.parse(result.end) - Date.parse(result.start)) / minute;
      $("cursor").value =
        (Date.parse(result.at) - Date.parse(result.start)) / minute;
      $("cursorLabel").value = time(result.at);
      notice("");
      await render();
      if (serial === state.request) showArrival(newEvents);
      return;
    } catch (err) {
      if (controller.signal.aborted || serial !== state.request) return;
      if (
        attempt === 4 ||
        (err.status && ![502, 503, 504].includes(err.status))
      )
        throw err;
      notice(
        `Retrying replay request (${attempt + 1}/4). Last successful view remains visible.`,
      );
      await new Promise((resolve) =>
        setTimeout(resolve, 150 * 2 ** (attempt - 1) + Math.random() * 80),
      );
      if (controller.signal.aborted || serial !== state.request) return;
    }
  }
}

function syncSession() {
  const gemini = document.body.dataset.gemini === "yes";
  const canChat = Boolean(state.analyst) && gemini;
  $("chatForm").hidden = !canChat;
  $("chatPrompts").hidden = !canChat;
  $("chatAccess").hidden = canChat;
  $("chatSignIn").hidden = !gemini;
  $("chatAccessText").textContent = gemini
    ? "Sign in to ask Gemini."
    : "Gemini is unavailable in this deployment.";
  $("identity").hidden = !state.analyst;
  $("analystName").textContent = state.analyst?.name || "";
  $("showLogin").hidden = Boolean(state.analyst);
}

function showLogin(open) {
  $("auth").hidden = !open;
  $("showLogin").setAttribute("aria-expanded", String(open));
  if (open) {
    $("auth").scrollIntoView({ block: "center", behavior: "smooth" });
    $("token").focus({ preventScroll: true });
  }
}

$("showLogin").onclick = () => showLogin($("auth").hidden);
$("cancelLogin").onclick = () => {
  showLogin(false);
  if (state.resumeChat) {
    state.resumeChat = false;
    setChatOpen(true);
  } else $("showLogin").focus();
};
$("truck").onchange = (event) => select(event.target.value).catch(failure);
$("search").oninput = drawFleet;
$("fleetFilter").onchange = drawFleet;
$("incidentFilter").onchange = drawInbox;
window.addEventListener("resize", draw);
let debounce;
function cursorChanged() {
  if (!state.data) return;
  stopReplay();
  state.scenario = null;
  const at = new Date(
    Date.parse(state.data.start) + Number($("cursor").value) * minute,
  ).toISOString();
  $("cursorLabel").value = time(at);
  clearTimeout(debounce);
  replayController?.abort();
  debounce = setTimeout(() => fetchReplay(at).catch(failure), 100);
}
function stopReplay() {
  state.playing = false;
  clearTimeout(state.replayTimer);
  $("playReplay").textContent = "Play from start";
}

async function playbackStep() {
  if (!state.playing || !state.data) return;
  const next = Math.min(
    Date.parse(state.data.end),
    Date.parse(state.data.at) + 5 * minute,
  );
  try {
    await fetchReplay(new Date(next).toISOString());
    if (state.playing && next < Date.parse(state.data.end)) {
      state.replayTimer = setTimeout(playbackStep, 1050);
    } else {
      stopReplay();
    }
  } catch (error) {
    stopReplay();
    failure(error);
  }
}

$("playReplay").onclick = async () => {
  if (state.playing) {
    stopReplay();
    return;
  }
  if (!state.data) return;
  clearTimeout(debounce);
  state.scenario = null;
  state.playing = true;
  $("playReplay").textContent = "Pause replay";
  $("alertToast").hidden = true;
  for (const id of state.replayIds) {
    state.seen.delete(id);
    state.received.delete(id);
  }
  try {
    await fetchReplay(state.data.start, { announce: false });
    if (state.playing) state.replayTimer = setTimeout(playbackStep, 1050);
  } catch (error) {
    stopReplay();
    failure(error);
  }
};

const scenes = {
  open: ["T-01", 20],
  spike: ["T-02", 15],
  gap: ["T-04", 39],
  recovery: ["T-01", 45],
};
document.querySelectorAll("[data-scene]").forEach((button) => {
  button.onclick = async () => {
    if (!state.data) return;
    stopReplay();
    clearTimeout(debounce);
    resetChart();
    state.scenario = button.dataset.scene;
    const [truck, offset] = scenes[state.scenario];
    state.truck = truck;
    try {
      await fetchReplay(
        new Date(Date.parse(state.data.start) + offset * minute).toISOString(),
      );
    } catch (error) {
      failure(error);
    }
  };
});
$("cursor").oninput = cursorChanged;
for (const [id, delta] of [
  ["prev", -5],
  ["next", 5],
]) {
  $(id).onclick = () => {
    $("cursor").value = Math.min(
      Number($("cursor").max),
      Math.max(0, Number($("cursor").value) + delta),
    );
    cursorChanged();
  };
}
$("connect").onsubmit = async (event) => {
  event.preventDefault();
  try {
    const result = await api("/api/session", {
      name: $("analystInput").value,
      token: $("token").value.trim(),
    });
    state.analyst = result.analyst;
    $("token").value = "";
    showLogin(false);
    syncSession();
    notice("Signed in. Open Ask FrostIQ to ask Gemini.");
    if (state.resumeChat) {
      state.resumeChat = false;
      setChatOpen(true);
    }
  } catch (error) {
    failure(error);
  }
};
$("signOut").onclick = async () => {
  try {
    await api("/api/session/logout", {});
    state.analyst = null;
    syncSession();
    notice("Signed out.");
  } catch (error) {
    failure(error);
  }
};
function setChatOpen(open, { restoreFocus = true } = {}) {
  $("chatPanel").hidden = !open;
  $("chatLauncher").setAttribute("aria-expanded", String(open));
  $("chatLauncher").setAttribute(
    "aria-label",
    open ? "Close Gemini chat" : "Open Gemini chat",
  );
  if (open) {
    scrollChat();
    ($("chatForm").hidden ? $("chatClose") : $("chatQuestion")).focus({
      preventScroll: true,
    });
  } else if (restoreFocus) {
    $("chatLauncher").focus({ preventScroll: true });
  }
}

function scrollChat() {
  const messages = $("chatMessages");
  messages.scrollTop = messages.scrollHeight;
}

$("chatLauncher").onclick = () => setChatOpen($("chatPanel").hidden);
$("chatClose").onclick = () => setChatOpen(false);
$("chatSignIn").onclick = () => {
  state.resumeChat = true;
  setChatOpen(false, { restoreFocus: false });
  showLogin(true);
};
$("chatPanel").addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    event.stopPropagation();
    setChatOpen(false);
  }
});

function reviewWindow() {
  if (!state.data || !state.truck)
    throw new Error("Wait for the replay to load, then try again.");
  const selection = state.highlight;
  const sameWindow =
    selection?.truck_id === state.truck && selection.end === state.data.at;
  return {
    truck_id: state.truck,
    start: sameWindow ? selection.start : state.data.start,
    end: state.data.at,
  };
}

async function selectEvidence(evidence) {
  stopReplay();
  clearTimeout(debounce);
  resetChart();
  state.scenario = null;
  state.highlight = evidence;
  state.truck = evidence.truck_id;
  await fetchReplay(evidence.end, { announce: false });
}

function showChatAnswer(bubble, response) {
  bubble.replaceChildren(node("strong", response.verdict || response.message));
  bubble.dataset.severity = response.severity || "warning";
  const evidence = response.view_evidence;
  if (!evidence) return;
  bubble.append(
    node(
      "p",
      `${evidence.truck_id} · ${time(evidence.start)}–${time(evidence.end)} · Last reading ${reading(response.latest_c)} at ${time(response.last_at)}`,
    ),
  );
  for (const item of response.incidents) {
    bubble.append(
      node(
        "p",
        `${label(item.status)} · Started ${time(item.started_at)} · Confirmed ${time(item.confirmed_at)}${item.recovered_at ? ` · Recovered ${time(item.recovered_at)}` : ""}`,
      ),
    );
  }
  for (const gap of response.gaps)
    bubble.append(
      node("p", `Telemetry gap ${time(gap.from)}–${time(gap.to)}.`),
    );
  const button = node("button", "View evidence");
  button.onclick = async () => {
    try {
      await selectEvidence(evidence);
      setChatOpen(false, { restoreFocus: false });
      $("chart").scrollIntoView({ behavior: "smooth", block: "center" });
      $("chart").focus({ preventScroll: true });
    } catch (error) {
      failure(error);
    }
  };
  bubble.append(button);
}

async function ask(question) {
  const text = question.trim();
  if (!text || state.chatBusy || $("chatForm").hidden) return;

  state.chatBusy = true;
  $("chatQuestion").value = "";
  const prompts = [...$("chatPrompts").querySelectorAll("button")];
  [$("chatSend"), ...prompts].forEach((control) => {
    control.disabled = true;
  });
  const messages = $("chatMessages");
  const bubble = node(
    "div",
    "Reviewing the readings…",
    "chat-bubble chat-bubble--assistant answer",
  );
  messages.append(node("p", text, "chat-bubble chat-bubble--user"), bubble);
  scrollChat();
  try {
    const response = await api("/api/assistant", {
      ...reviewWindow(),
      question: text,
    });
    showChatAnswer(bubble, response);
    if (response.view_evidence)
      await selectEvidence(response.view_evidence).catch(failure);
  } catch (error) {
    bubble.dataset.severity = "warning";
    bubble.replaceChildren(node("strong", error.message));
  } finally {
    state.chatBusy = false;
    [$("chatSend"), ...prompts].forEach((control) => {
      control.disabled = false;
    });
    scrollChat();
  }
}

$("chatForm").onsubmit = (event) => {
  event.preventDefault();
  ask($("chatQuestion").value);
};
$("chatPrompts")
  .querySelectorAll("[data-question]")
  .forEach((button) => {
    button.onclick = () => ask(button.dataset.question);
  });

async function init() {
  try {
    state.analyst = (await api("/api/session")).analyst;
  } catch (error) {
    console.warn("Analyst session unavailable.", error);
  }
  syncSession();
  await fetchReplay(undefined, { initial: true });
}
init().catch(failure);
