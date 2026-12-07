# FrostIQ hackathon design plan

## Product goal

Nimbus Freight needs to identify sustained overheating without paging dispatchers for every warm sample. FrostIQ gives a dispatcher a browser console that answers three questions: which truck needs attention, what triggered the incident, and whether recovery was observed.

**Deliverable:** one Cloud Run service that replays the supplied 54 synthetic readings across five trucks, explains the resulting incidents, and lets the evaluator inspect the evidence in a browser. The deployment target is the existing GCP project `hcltech-hackathon-sahil-2026` in Mumbai (`asia-south1`). The hosting path was verified with a smoke app. FrostIQ still needs to be built, deployed, and tested.

## Browser console

- **Fleet view** — show each truck’s latest temperature, last reading time, thermal status, and whether the reading is stale. Prioritize open incidents and stale telemetry.
- **Truck detail** — show a temperature timeline with the policy limit, missing intervals, alert markers, and observed recovery. Make gaps visible instead of drawing a continuous line over unknown readings.
- **Incident report** — show truck, warm start, alert confirmation, peak temperature, observed recovery, and the reason behind the decision. Open and recovered incidents are available on the same page.
- **Replay controls** — start at the completed report. Let the evaluator scrub to a timestamp or jump to a scenario. Rewinding uses the same engine and replay cursor every time.
- **Ask FrostIQ** — interpret natural-language requests, answer questions about the replay, and run a truck-and-time-window review. Show the verdict, evidence, and a **View evidence** action that opens the right truck and interval. Keep structured controls available for every supported action.

The incident history covers previous thermal incidents. Operator acknowledgement, assignments, and escalation schedules belong in a later authenticated workflow.

## Detection rules

| Rule | v1 behavior |
|---|---|
| Warm reading | Strictly above **8.0°C**. A reading at or below the limit is in range. |
| Confirmation | Open one incident when a warm sample confirms **at least 20 elapsed minutes** since the first warm sample in a qualifying sequence. Time passing alone cannot confirm an alert. |
| Telemetry gap | More than **8 minutes** between observations breaks a pending warm sequence. At a replay cursor more than 8 minutes after the most recent sample, mark the truck stale. The seed’s normal cadence is about five minutes. |
| Stale during an open incident | Keep the incident open and show the separate stale-telemetry flag. A gap leaves the temperature unknown for that interval. |
| Repeat readings and recovery | Further warm readings update the same open incident. The first observed in-range reading closes it. A later qualifying excursion can open a new incident. |
| Order and validation | Validate the bundled input, group by truck, and sort by timestamp. Collapse identical duplicates and report conflicting samples with the affected truck and timestamp. Apply only samples at or before the replay cursor. |

These thresholds are demo assumptions, based on the starter defaults and sample cadence. Confirm cargo-specific policies with Nimbus before operational use. The seed timestamps have no offsets. The console displays them in the source dataset’s shared time basis.

## Architecture and stack

The browser calls Flask over HTTPS on one Cloud Run service. The selected replay time flows through the Python pipeline below. The report and Ask FrostIQ share the resulting snapshot. See the [architecture diagram](docs/architecture.svg) and its [PlantUML source](docs/architecture.puml).

| Stage | What happens | What it passes on |
|---|---|---|
| **1. Ingest and retain** | At startup, validate the bundled JSON, collapse identical duplicates, and sort the readings by truck and event time. Keep the original file for replay. | Ordered readings per truck. |
| **2. Detect** | Evaluate only samples through the selected replay time. Apply the detection rules above to confirm sustained warmth, account for gaps, and record observed recovery. | Incident evidence, thermal state, and telemetry freshness. |
| **3. Triage** | Prioritize open incidents and stale telemetry. Attach the reason, relevant timestamps, and incident history for that truck. A recovered incident stays in history and drops out of the active queue. | Prioritized results and explanations for the dispatcher. |
| **4. Serve the console** | Return the fleet status, truck timeline, and incident report for the selected timestamp. Use the same snapshot to answer supported questions in Ask FrostIQ. | One consistent view across the report and assistant. |
| **5. Monitor and recover** | Send startup, input, and request failures to Cloud Logging. Investigate using the logs and rerun the same replay from the original seed after resolving the issue. | Diagnostic evidence and a reproducible replay. |

| Technology | Why we chose it |
|---|---|
| **Python 3.12** | Matches the starter and keeps timestamp handling, incident evaluation, and triage in testable Python modules. |
| **Flask + Gunicorn** | Serve the browser and replay API together. Gunicorn runs Flask on Cloud Run. |
| **HTML, CSS, and vanilla JavaScript** | A single page can present the fleet, chart, incident report, replay controls, and assistant with no separate frontend build. |
| **Bundled JSON and in-memory replay** | The dataset is small and read-only. A fixed seed and replay timestamp produce repeatable results without persistent state. |
| **Gemini on Vertex AI + deterministic Q&A** | Gemini maps natural language to a validated intent and parameters. Python computes the verdict and renders the evidence. The same flow is available through structured controls. |
| **Google Cloud Run and Cloud Logging** | The verified Mumbai deployment path provides one HTTPS service and a place to inspect startup and request errors. Set scale-to-zero and a small instance cap for the demo. |
| **Python `unittest` and Flask test client** | Verify the rules and the snapshot responses that drive the browser, including out-of-order samples, duplicates, and gaps. |

Serve the page at `GET /`, replay snapshots at `GET /api/replay`, and health at `GET /healthz`. Use a Dockerfile or the verified source deployment path, whichever is quickest to verify with the finished app.

## Ask FrostIQ and Gemini

Ask FrostIQ supports fleet attention, alert explanations, recovery lookups, and a scoped review such as **“Triage T-04 from 08:25 to 08:45.”** It can bring the analyst to the matching dashboard view with **View evidence**.

1. On a controlled demo session, Flask sends the bounded question and relevant dashboard context to Gemini on Vertex AI. Request a structured intent with only the supported fields, including truck ID and time bounds when relevant. Use the Cloud Run service identity and the Google Gen AI SDK. [Vertex AI structured output](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/capabilities/control-generated-output)
2. Flask validates the intent, truck, and times against the seed. Missing or ambiguous parameters produce a clarification. Flask maps validated fields to predefined dashboard actions. The model has no tools or write access.
3. Python applies the existing detection and triage rules through the interval end. It reads earlier samples to establish carry-in state at the interval start. Report confirmed incidents, telemetry gaps, and observed recovery relevant to the window. Identify incomplete evidence separately from the absence of a confirmed heat incident.
4. Return a deterministic verdict with timestamps, evidence, and the navigation action. For T-04 in the example window, the verdict is **“No confirmed heat incident. Telemetry gap warrants review.”** The chart shows the 10-minute gap and the samples on either side.
5. Keep suggested questions and truck/time selectors available in every session. The anonymous evaluator service uses those controls. Enable live Gemini calls only on a controlled demo session with server-side access and usage limits.

## Retry and fallback policy

| Failure | Owner and behavior |
|---|---|
| Replay request encounters a network error or HTTP 502, 503, or 504 | The browser retries up to **four total attempts**, with increasing delays and jitter. A new replay selection cancels the old retry sequence. On exhaustion, retain the last successful snapshot with its timestamp and show **Replay service unavailable**. |
| Gemini times out or returns a transient availability or rate-limit error | Flask owns retries under one short overall deadline, with **four total attempts as a ceiling**. Honor retry delays only when they fit the budget. On exhaustion, serve the deterministic fallback controls. The browser does not automatically retry an assistant request. |
| Malformed input, denied access, invalid model output, or deterministic evaluation failure | Return a specific validation or configuration error, or a safe fallback. Skip automatic retries for these failures. Log the failing component, attempt count where applicable, and request ID without storing question text or raw payloads. |

## Basic security for the evaluator deployment

- Serve only the supplied synthetic data. Keep uploads, external URLs, credentials, real telemetry, report edits, and operator admin actions outside the public app.
- Keep browser access same-origin over Cloud Run HTTPS. Validate the replay timestamp and any truck ID or question input. Bound request size, escape dynamic text, and render assistant output as plain text.
- Give the runtime service account no permissions beyond what the deployed app needs. Use the Cloud Run service identity for Vertex AI. Keep model access server-side and enforce the controlled-session gate before making a provider call. Keep payloads and secrets out of logs.
- Use a small Cloud Run instance cap and disable Flask debug mode. Before submission, check the URL in a signed-out browser and verify that the public routes expose only synthetic replay data.

For live customer use, add authenticated operator access, durable incident and audit records, private Cloud Storage, an authenticated ingestion path, and Pub/Sub retries with dead-letter handling. An internal HTTPS application load balancer can front a private operator console when Nimbus needs VPC access. These controls should follow actual access, retention, and reliability requirements.

## Verification and panel demo

| Truck | Expected evidence |
|---|---|
| T-01 | Warm at **08:10**, one alert at **08:30**, recovery at **08:45**. |
| T-02 | A brief spike clears without alerting. |
| T-03 | All readings stay in range. |
| T-04 | The 08:30–08:40 gap breaks the pending sequence. The truck is stale at 08:39 and never confirms a heat incident. |
| T-05 | Out-of-order input produces the same decision as T-01 after sorting. |

The completed seed replay should show **two confirmed incidents, both recovered**. Add targeted tests for exact threshold and duration boundaries, a duplicate sample, a stale open incident, and snapshots that exclude future readings. Check the hosted replay and the assistant against matching snapshots. Test truck-and-window triage with carry-in state, invalid or ambiguous model output, and a simulated Gemini outage that reaches the fallback.

**Panel walkthrough:** show T-01 from pending to one alert and recovery. Ask Gemini-assisted triage to review T-04 from 08:25 to 08:45, open **View evidence**, and show how the gap affected the verdict. Demonstrate that the built-in selectors produce the same verdict during a simulated model outage.

## Time box and hand-in

| Elapsed time | Exit check |
|---|---|
| 0–45 min | Engine and seed tests produce the expected results. |
| 45–105 min | Browser fleet view, report, timeline, and replay work end to end. |
| 105–135 min | Deploy to Cloud Run and verify the public synthetic demo. |
| 135–175 min | Add truck-and-window triage, the Gemini intent adapter, and **View evidence**. Verify retries and fallback. Keep the structured controls as the release baseline. |
| 175–225 min | Finish the README and short solution design, verify the ZIP, and rehearse the hosted demo. |

Keep the repository’s `SOLUTION_DESIGN.md` to 1–2 pages. Put the deployed URL, test commands, and requirement-to-file map near the top of the README. Export a text-readable copy of the design for the TalentStudio ZIP according to its submission guide. Describe the features, controls, and deployment that were actually verified.
