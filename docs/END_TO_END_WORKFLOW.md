# FrostIQ end-to-end workflow

[Design plan](../DESIGN_PLAN.md) · [Architecture diagram](architecture.svg) · [PlantUML source](architecture.puml)

This document describes the proposed browser behavior and API contracts for the hackathon build. The dataset and its expected decisions have been inspected. The console and endpoints still need implementation. All five stages run in one Python application deployed as a single Cloud Run service in Mumbai.

## 1. What the analyst sees and what the browser does

| Action | What the analyst sees | What happens behind the screen |
|---|---|---|
| **Open the console** | Fleet cards, a replay time control, a selected truck’s temperature chart, and an incident report. The default view is the completed dataset. | The browser requests `GET /`, loads the page’s same-origin CSS and JavaScript, then calls `GET /api/replay`. Flask uses the latest seed timestamp when no replay time is supplied. |
| **Scan the fleet** | Trucks needing attention appear first. Each row shows the last measured temperature, its timestamp, thermal state, and telemetry freshness. Recovered incidents remain available in the report. | Detection calculates thermal state and freshness independently. Triage orders the truck results and attaches reason codes and evidence. The browser renders those results. |
| **Select a truck** | The chart and detail panel switch to that truck. The chart shows measured points, the threshold, gaps, and alert and recovery markers within the selected time. | The fleet response includes timeline and incident data for all five trucks. Selecting a truck uses the current response already in the browser. Charting uses the server’s gap markers so missing intervals stay visually distinct. |
| **Scrub, step, or choose a demo scenario** | The selected time updates and the fleet, chart, and report change together when the new snapshot arrives. | JavaScript sends `GET /api/replay?at=<timestamp>`. Debounce rapid changes and discard any response older than the latest selection. The server recomputes the snapshot from the seed through that time. |
| **Inspect an incident** | A detail view shows truck ID, first warm observation, confirmation time, confirmation duration, peak observed temperature, and recovery time when known. | The browser reads the selected incident from the same response as the fleet and chart. The engine sets confirmation time once and preserves it as later observations update the incident. |
| **Ask FrostIQ** | A response explains which trucks need attention, why a truck alerted, why it did not alert, or when it recovered. The answer identifies the truck and replay time. | A suggested question maps to an approved intent. A planned `POST /api/assistant` sends the intent, replay time, and selected truck when relevant. Flask recomputes the same snapshot and renders a deterministic answer. |
| **Retry a failed replay** | The last successful view stays visible with its original timestamp and a message that the update failed. | Retry the same read-only request. The server rebuilds the result from the original seed independently of previous requests. |

The clock in the browser is a **replay clock**. Temperatures and incident states reflect the selected dataset timestamp. A newly opened browser session does not inherit another viewer’s selections.

## 2. Request path mapped to the architecture

1. **Browser console → Cloud Run HTTPS.** The browser requests the page or sends a same-origin API call. It owns display state such as the selected truck and the latest successful replay time.
2. **Gunicorn → Flask route.** Flask validates the route parameters and converts the request into an operation such as “build a fleet snapshot at 08:30.” Static requests and health checks do not run the detector.
3. **Ingested data → Detect.** The service loads and normalizes the bundled seed during startup. Each replay request passes a cursor into detection, which evaluates eligible samples from the normalized in-memory data.
4. **Detect → Triage → Serve the console.** Detection emits temperature evidence and freshness. Triage prioritizes the output. The presenter serializes the result as JSON for all dashboard components.
5. **Ask FrostIQ branch.** Flask validates an approved question intent and uses the exact same snapshot builder as the reporting endpoint. The assistant reads the resulting evidence and turns it into a concise explanation.
6. **Monitor and recover.** Startup and request failures go to Cloud Logging. A failed replay can be retried from the same source. Monitoring spans the pipeline and runs independently of whether the browser successfully receives a response.

## 3. What each pipeline stage does

### Stage 1 — Ingest and retain

- **Input.** The original `starter_kit/data/sensor_readings.json`, with a top-level readings list. The primary fields are truck ID, timestamp, and Celsius temperature.
- **Validate.** Require a readable list, nonempty truck IDs, parseable timestamps, and finite temperatures. Use one time basis for the seed’s offset-free timestamps. Report the input identity when a validated truck and timestamp are available.
- **Normalize.** Group readings by truck and sort by event timestamp. Collapse identical samples. Conflicting values at the same truck and timestamp fail validation, so the service does not silently choose which reading to trust. Keep the original JSON bundled.
- **Output.** Read-only, sorted sequences and dataset bounds. Load them at startup and reuse them across requests. If the bundled data cannot be validated, fail startup clearly and diagnose that revision through its logs.

This is where we fix the starter’s ordering assumption. T-05’s source observations are out of order. Once sorted, they produce the same thermal sequence and decisions as T-01.

### Stage 2 — Detect

Evaluate each truck independently, including only readings at or before the requested cursor:

1. A reading strictly above **8.0°C** starts or continues a warm sequence. Record its first warm timestamp.
2. Before processing the next reading, check the gap from the last observation. A gap **greater than 8 minutes** breaks an unconfirmed sequence. If an incident was already open, keep it open until there is observed recovery. Mark unknown intervals as gaps in chart data.
3. On a warm sample, measure elapsed time from the current warm sequence’s start. A warm sample at **20 elapsed minutes or later** confirms one incident. The time between those observations is evaluated under the bounded-gap assumption in the design plan.
4. Later warm samples update the open incident’s evidence and peak. They do not create a second incident. A sample at or below the threshold supplies observed recovery and closes it. A separate sustained excursion can start after recovery.
5. At the replay cursor, derive freshness from the last eligible sample. More than 8 minutes without a new sample means **stale**. A truck with no eligible reading is **awaiting data**. Thermal state and freshness can coexist, including **open incident + stale telemetry**.

Outputs are the truck’s observed evidence, thermal state, freshness, and any incidents through the cursor. Advancing the replay clock without a new warm observation can cause staleness. It cannot confirm new overheating.

### Stage 3 — Triage

Triage is a deterministic reporting step. It takes the detector’s facts and decides what a dispatcher should inspect first.

| Attention order | What the console explains |
|---|---|
| **Open incidents** | Why the excursion qualified, when it confirmed, and whether telemetry is also stale. Within this group, show stale open incidents first. |
| **Stale trucks without an open incident** | The last reading time and how long the sensor has been silent. The reason identifies missing evidence. |
| **Pending warmth** | How long the observed sequence has lasted and that it is still awaiting qualifying evidence. |
| **Current and in-range, or awaiting data** | The observed status. Completed incidents are included separately in history. |

Use a stable truck ID tie-breaker so the same inputs always yield the same order. The labels and timestamps come from the engine. A truck can contribute to both open and stale counts. Show these as separate measures so analysts can interpret the totals correctly.

### Stage 4 — Serve the console

Build a single response for the requested replay cursor. Include dataset bounds, policy limits, fleet results, per-truck chart readings and gaps, and incident history. Compute the snapshot once for the request. The fleet view, truck detail, and incident table update from that response together.

Ask FrostIQ also works from a server-built snapshot. Its handler selects a fixed answer template based on the intent and fills it with verified values. For example, an alert explanation names the observed start, confirmation timestamp, and elapsed duration. An unsupported question should surface the supported prompts. Gemini, if added after the core demo is verified, can choose an approved intent for a paraphrase. Live model calls stay disabled on the anonymous evaluator deployment.

### Stage 5 — Monitor and recover

- Log startup and request failures to Cloud Logging with the route, failure category, and replay time where useful. Keep raw telemetry bodies, question text, and secrets out of routine logs.
- Return predictable errors. The browser retains the last successful snapshot, labels its timestamp, and offers retry. Flask returns a generic error for unexpected failures. Details stay in the logs.
- Restarting or scaling the service restores its inputs from the bundled JSON. Retrying replay or Q&A has no writes or notification effects. If startup fails because a seed revision is invalid, inspect the logs and deploy a corrected bundle.

## 4. Proposed HTTP contracts

| Route | Request | Success behavior | Validation and error behavior |
|---|---|---|---|
| `GET /` | No parameters | `200` with the console HTML. | Static assets load from the same origin. |
| `GET /api/replay` | Optional `at` in the seed's ISO timestamp format, e.g. `2026-07-20T08:30:00`. | `200` with one full snapshot. Omitting `at` uses the latest dataset timestamp. | `400` for malformed or out-of-range timestamps, with a stable error code and a short message. `500` for unexpected evaluation failures. |
| `POST /api/assistant` | JSON with `intent`, `at`, and `truck_id` for truck-specific intents. | `200` with a grounded answer, its replay time, and an incident reference when relevant. This planned endpoint performs a read-only operation. | Validate body size, JSON shape, intent, timestamp, and any required truck ID. Return a 4xx response for invalid input. A supported question with no matching event returns an ordinary answer. |
| `GET /healthz` | No parameters | `200` when the app is running with validated seed data. | Keep the response minimal. A process with failed startup validation cannot report healthy. |

### Replay example at the confirmation boundary

```http
GET /api/replay?at=2026-07-20T08%3A30%3A00
```

Illustrative response excerpt for T-01. The full response includes the other trucks and chart evidence.

```json
{
  "as_of": "2026-07-20T08:30:00",
  "policy": {
    "warm_above_c": 8.0,
    "confirm_after_minutes": 20,
    "stale_after_minutes": 8
  },
  "trucks": [
    {
      "truck_id": "T-01",
      "latest_temperature_c": 9.3,
      "last_reading_at": "2026-07-20T08:30:00",
      "thermal_state": "open_incident",
      "telemetry_freshness": "current",
      "reason_code": "sustained_warmth"
    }
  ],
  "incidents": [
    {
      "id": "T-01-2026-07-20T08:10:00",
      "truck_id": "T-01",
      "status": "open",
      "first_warm_at": "2026-07-20T08:10:00",
      "confirmed_at": "2026-07-20T08:30:00",
      "minutes_to_confirmation": 20,
      "peak_temperature_c": 9.6,
      "recovered_at": null
    }
  ]
}
```

### Assistant example for the same snapshot

```json
{
  "intent": "explain_alert",
  "truck_id": "T-01",
  "at": "2026-07-20T08:30:00"
}
```

The response can say: “T-01’s first warm reading was at 08:10. The 08:30 sample confirmed a qualifying sequence of warm observations over 20 minutes under the 8.0°C demo policy. The incident is open at this replay time.”

The assistant accepts a question picker, truck ID, and timestamp. Evidence comes from the server. When an answer returns after the analyst has moved the replay cursor, keep its original timestamp visible or discard it so it cannot be mistaken for the current result.

## 5. Panel walkthrough and verification

| Replay point | What the analyst sees | What to verify |
|---|---|---|
| **08:25, T-01** | Warm pending and current telemetry. | The first warm reading was at 08:10. Fifteen elapsed minutes are below the confirmation duration. |
| **08:30, T-01** | One open incident with its reason. | One qualifying observation confirms the incident, and the assistant quotes the same evidence as the report. |
| **08:35, T-01** | The same incident remains open. | Further warm readings preserve the incident ID and original confirmation time. |
| **08:39, T-04** | Stale telemetry with last sample at 08:30. | Nine minutes exceeds the freshness cutoff. The server does not include the future 08:40 observation. |
| **08:40, T-04** | Telemetry resumes, and the chart shows a gap. | The 10-minute interval breaks the earlier pending sequence. The new warm sample starts a fresh sequence. |
| **08:45, T-01** | Recovered. | The 7.5°C reading records recovery. History retains the original incident. |
| **Completed replay** | Two incidents, both recovered. | T-01 and T-05 match after sorting. T-02’s brief spike and T-03’s in-range readings generate no incident. T-04’s separate runs never qualify. |

For implementation, verify the engine with known fixtures, the HTTP contracts with Flask’s test client, and the whole flow in a signed-out browser against the deployed Cloud Run URL. Include a test for out-of-order browser responses if the scrubber can issue concurrent requests. Verify the public app serves synthetic data, validates inputs, and exposes no upload or mutation routes.

## 6. What stays simple for the hackathon

One service, one synthetic dataset, one snapshot builder. A worker queue is useful when a live producer and background consumer need independent retries. Here the replay is a read-only request that can be safely rerun from the seed. A production path would introduce authenticated ingestion, durable incident records, alert delivery, and operator acknowledgements as separately testable capabilities.
