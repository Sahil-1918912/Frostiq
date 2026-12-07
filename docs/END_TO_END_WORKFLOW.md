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
| **Ask FrostIQ** | Ask which trucks need attention, why a truck alerted, when it recovered, or what happened in a selected time window. See the verdict and evidence. | `POST /api/assistant` accepts a supported intent from the controls or a free-text question from a controlled session. Gemini interprets free text. Flask validates the resulting parameters and Python computes the answer. |
| **View evidence** | Open the relevant truck, replay time, and highlighted chart interval. | JavaScript applies a server-issued action with a known type and validated parameters. It loads the end-of-window snapshot and highlights the interval in the chart. |
| **Replay request fails** | The console shows retry progress, retaining the last successful view with its original timestamp. | The browser retries transient failures up to four total attempts with backoff and jitter. If the replay selection changes, cancel the obsolete request and retry sequence. |

The clock in the browser is a **replay clock**. Temperatures and incident states reflect the selected dataset timestamp. A newly opened browser session does not inherit another viewer’s selections.

## 2. Request path mapped to the architecture

1. **Browser console → Cloud Run HTTPS.** The browser requests the page or sends a same-origin API call. It owns display state such as the selected truck and the latest successful replay time.
2. **Gunicorn → Flask route.** Flask validates the route parameters and converts the request into an operation such as “build a fleet snapshot at 08:30.” Static requests and health checks do not run the detector.
3. **Ingested data → Detect.** The service loads and normalizes the bundled seed during startup. Each replay request passes a cursor into detection, which evaluates eligible samples from the normalized in-memory data.
4. **Detect → Triage → Serve the console.** Detection emits temperature evidence and freshness. Triage prioritizes the output. The presenter serializes the result as JSON for all dashboard components.
5. **Ask FrostIQ branch.** The controlled demo sends natural-language questions from Flask to Gemini on Vertex AI for intent extraction. Structured controls take the same path after intent extraction. Flask validates either input, invokes the shared replay and triage logic, and returns the evidence, verdict, and navigation action.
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

### Ask FrostIQ request flow

1. Accept a supported structured intent or, for an authorized demo session, a short free-text question. For free text, call Gemini on Vertex AI server-side using the Cloud Run service identity. Ask the model for an approved intent and fields only. Include the selected truck and replay time when useful for resolving references. Enforce input and usage limits.
2. Validate the result independently of the model. Check truck ID and timestamp bounds, require start ≤ end for interval reviews, and ask for clarification on missing or ambiguous fields. The backend decides every incident, verdict, and dashboard action.
3. Evaluate the same rules as the report. For a window, evaluate all relevant readings through the requested end, preserving any warm sequence or open incident that began before the start. Surface evidence intersecting the requested window. Exclude samples after its end and distinguish gaps from observed in-range readings.
4. Render the verdict and supporting timestamps in Flask. Return a typed action such as `open_truck_window`; the browser only applies known actions with validated fields. On a click, select the truck, set replay time to the interval end, and highlight the chosen time range.
5. If Gemini is disabled, receives invalid output, or exhausts its retry budget, offer the structured controls. They use the same engine and return the same type of verdict and action. The anonymous evaluator service uses this path and never invokes the model.

### Stage 5 — Monitor and recover

- Log startup and request failures to Cloud Logging with the route, failure category, and replay time where useful. Keep raw telemetry bodies, question text, and secrets out of routine logs.
- **Replay retries.** The browser retries network errors and HTTP 502/503/504 using increasing delays and jitter, capped at four total attempts. A new selection cancels old attempts. Keep the last good snapshot and timestamp, show progress, and identify the replay service if attempts are exhausted.
- **Gemini retries.** Flask alone retries transient timeouts, rate-limit responses, and provider availability failures. Use a short overall deadline, conservative per-attempt timeouts, and four total attempts as a ceiling. Avoid stacking SDK retries on top of the application retry loop. Fall back to the controls when the deadline or attempt budget is reached. The browser does not retry assistant requests automatically.
- **Permanent errors and diagnostics.** Reject invalid input or denied access without retry. Invalid model output triggers clarification or fallback. Keep unexpected errors generic in the UI and log the component, attempt count where applicable, and request ID.
- Restarting or scaling the service restores its inputs from the bundled JSON. Retrying replay or Q&A has no writes or notification effects. If startup fails because a seed revision is invalid, inspect the logs and deploy a corrected bundle.

## 4. Proposed HTTP contracts

| Route | Request | Success behavior | Validation and error behavior |
|---|---|---|---|
| `GET /` | No parameters | `200` with the console HTML. | Static assets load from the same origin. |
| `GET /api/replay` | Optional `at` in the seed's ISO timestamp format, e.g. `2026-07-20T08:30:00`. | `200` with one full snapshot. Omitting `at` uses the latest dataset timestamp. | `400` for malformed or out-of-range timestamps, with a stable error code and a short message. `500` for unexpected evaluation failures. |
| `POST /api/assistant` | JSON with a supported `intent` and its parameters, or a bounded `question` with dashboard context in a controlled session. Snapshot intents use `at`. Window triage uses `truck_id`, `start`, and `end`. | `200` with a grounded answer or a verdict, evidence, and a predefined navigation action. Clarifications and provider fallback return a typed response with a message and the supported controls. This is a read-only operation. | Validate the body, access to live Gemini, intent, truck ID, and time range. Return a 4xx response for invalid inputs or unauthorized live-model requests. No matching incident is an ordinary result. |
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

### Natural-language triage example

```json
{
  "question": "Triage T-04 from 08:25 to 08:45. Did it need an alert?",
  "context": {"at": "2026-07-20T08:45:00"}
}
```

Gemini supplies a proposed intent and parameters. After validation, Flask submits the equivalent of:

```json
{
  "intent": "triage_window",
  "truck_id": "T-04",
  "start": "2026-07-20T08:25:00",
  "end": "2026-07-20T08:45:00"
}
```

The app returns **“No confirmed heat incident. Telemetry gap warrants review.”** The 08:30 and 08:40 readings are 10 minutes apart, which breaks the earlier warm sequence. Only five minutes of the new warm sequence have elapsed at 08:45. The response supplies those timestamps and a `view_evidence` control backed by the following action:

```json
{
  "type": "open_truck_window",
  "truck_id": "T-04",
  "start": "2026-07-20T08:25:00",
  "end": "2026-07-20T08:45:00"
}
```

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

For implementation, verify the engine with known fixtures, the HTTP contracts with Flask’s test client, and the whole flow in a signed-out browser against the deployed Cloud Run URL. Test out-of-order browser responses, a Gemini timeout followed by fallback, and a window that begins after an existing incident’s warm start. Verify **View evidence** opens the same truck and window used for the verdict. Verify the public app serves synthetic data, validates inputs, and exposes no upload or mutation routes.

## 6. What stays simple for the hackathon

One service, one synthetic dataset, one snapshot builder. A worker queue is useful when a live producer and background consumer need independent retries. Here the replay is a read-only request that can be safely rerun from the seed. A production path would introduce authenticated ingestion, durable incident records, alert delivery, and operator acknowledgements as separately testable capabilities.
