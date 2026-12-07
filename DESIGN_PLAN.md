# FrostIQ design plan

## 1. Customer and product

Nimbus Freight needs to find sustained overheating in refrigerated trucks while reducing repetitive alerts. FrostIQ turns timestamped sensor samples into a truck-level incident queue with the evidence an operator needs to decide where to investigate first.

**Primary user** — the fleet operations dispatcher. Their first questions are which truck needs attention, what the sensor observed, whether the data is current, and whether temperatures returned to the configured range.

**Success for this prototype** — a dispatcher can replay the five-truck dataset in the browser, inspect why each truck did or did not alert, and reproduce the same result on the command line. The hosted demo and evaluator ZIP use the same rules and fixtures.

### Scope

| In v1 | After the prototype |
|---|---|
| Replay the supplied JSON and display all five trucks | Live telemetry ingestion and durable incident storage |
| Detect warm sequences, open one incident per sustained excursion, and show observed recovery | Notifications, acknowledgements, and escalation ownership |
| Expose stale data, missing intervals, and the evidence behind each decision | Per-cargo policy configuration, calibrated sensors, and customer tenancy |
| Serve a fleet view, truck timeline, and incident history | Historical trend analysis and an operator feedback loop |
| Offer experimental AI-assisted handoff wording if the core build and verification are complete | Measure the usefulness of AI handoff notes with actual operators |

A temperature incident is evidence about sensor readings. Cargo disposition, safety certification, and the diagnosis of refrigeration faults remain operational decisions.

## 2. Operator workflow

1. **Open the fleet overview.** Default to the completed seed replay so the app is useful immediately. Show truck ID, most recent temperature and reading time, telemetry freshness, and incident state. Put open incidents and stale trucks first.
2. **Inspect a truck.** Show its temperature timeline, a horizontal policy limit, visible gaps, and markers for first warm sample, alert confirmation, and recovery. Use labels as well as color. Surface the per-truck decision in plain language.
3. **Replay the incident.** Provide a scrubber and step controls on a shared simulated clock. Moving to 08:25 on T-01 shows a pending sequence. At 08:30, one incident appears. At 08:45, it is marked recovered.
4. **Review the incident history.** Show incident status, truck ID, observed warm start, confirmation time, peak reading, last warm sample, and recovery time where available. Distinguish the alert confirmation time from the start of the observed warm sequence.
5. **Optional handoff note.** Keep the deterministic evidence summary visible. If enabled, an explicit action can produce a short operator handoff using approved follow-up actions and the same evidence.

The app presents two independent signals. Incident state is **within range**, **warm pending**, or **open incident**. Telemetry freshness is **current**, **stale**, or **awaiting first sample**. Recovery is an event visible in the timeline and history. An open incident can also have stale telemetry. A stale reading keeps its last-observed timestamp and is clearly labeled.

## 3. Decision policy

| Policy | Initial choice and rationale |
|---|---|
| High-temperature limit | Strictly above **8.0°C**. This matches the starter's default and suits the demo fixtures. Treat it as a product assumption for synthetic data, subject to cargo-specific validation. |
| Sustained duration | **20 minutes** of qualifying warm observations, measured from their timestamps. Confirm the incident on a warm sample at or beyond that interval. A clock tick alone cannot confirm overheating. |
| Expected cadence | Roughly **5 minutes**, based on the brief and seed data. |
| Freshness cutoff | **More than 8 minutes** since the latest sample. This tolerates modest cadence jitter and detects the 10-minute seed gap. An exact 8-minute gap stays within the limit. |
| Recovery | Close on the first observed reading at or below the configured limit. This keeps v1 explainable. If field data shows flapping, add an explicit recovery duration or separate recovery threshold. |
| Repeat alerts | Open one incident on entry into the confirmed state. Further warm observations update it. After recovery, a new sustained excursion can create a separate incident. Use a deterministic ID derived from truck ID and observed warm start within the replay. |
| Data gaps | Break any pending warm sequence. A subsequent warm reading starts a new pending sequence. Preserve an already confirmed incident across the gap and mark telemetry stale during the gap. A new cool observation can close it. The chart and explanation identify unknown coverage during that period. |
| Time ordering | Parse once, partition by truck, and sort by event timestamp. Evaluate only readings at or before the replay cursor. Use elapsed timestamp differences. The source uses timestamps without offsets, so treat them as one shared demo time basis and display them as recorded. A future live contract should require explicit offsets. |
| Duplicate and invalid data | Collapse identical readings for a truck and timestamp. Reject conflicting readings at the same key with context. Validate the collection shape, identifier, timestamp, and finite Celsius value before evaluation. A malformed seed should fail startup or the CLI clearly. |
| Humidity | The seed includes humidity. The incident decision uses temperature because that is the customer ask. |

Observations provide evidence across a sampling interval and do not prove the precise temperature at every intermediate moment. The policy permits a bounded interval between observations. An incident stays open until observed recovery, so open time and observed above-limit coverage are distinct measurements.

### Evaluation sequence

1. Normalize and validate the seed data, then sort per truck.
2. Advance each truck in timestamp order. Detect gaps before consuming the next sample and reset pending evidence when appropriate.
3. Update the pending sequence, confirmed incident, or recovery using the current observation. Preserve the first confirmation time even as new warm readings arrive.
4. At the requested replay time, derive freshness from the truck's most recent eligible sample. Mark trucks whose first sample is still in the future as awaiting data.
5. Return fleet status, chart readings up to the cursor, incidents, and reason codes. Build operator-facing copy from those codes and facts.

## 4. Architecture and technology choices

**Flow** — bundled seed JSON → Python validation and rules engine → Flask snapshot endpoint → fleet dashboard. The same engine feeds the CLI and automated tests.

| Layer | Decision | Reason |
|---|---|---|
| Runtime | Python **3.12** | Matches the machine and Python starter. The core can use standard-library data classes, datetime handling, and JSON. |
| Web | Flask with Gunicorn in production | One small HTTP service, easy to deploy and explain. |
| UI | HTML, CSS, and plain JavaScript | A fleet table, responsive chart, and replay controls fit without a separate frontend toolchain. Keep charts local and render labels, units, gaps, and event markers clearly. |
| Data and replay | Bundled synthetic JSON, normalized once, with snapshot computation on request | The 54 readings need little memory. Stateless requests give deterministic refresh behavior and independent browser sessions without a database. |
| Verification | Python unittest, Flask test client, and hosted smoke checks | Keep rule, API, and deployment tests reproducible using the seed and small purpose-built fixtures. |
| Hosting | Google Cloud Run in Mumbai (`asia-south1`) using a Dockerfile and deployment from source | Cloud Run, Cloud Build, and Artifact Registry were already verified end to end with a smoke app. The container provides a reproducible local and cloud runtime. |
| LLM | Optional Gemini via Vertex AI, using the Google Gen AI Python SDK | Uses our GCP project and Cloud Run service identity. The summary capability remains disabled until access, model location, and behavior are verified. |

### Proposed implementation surface

These are planned file names and routes. The checkout currently contains the starter kit and brief.

| Component | Responsibility |
|---|---|
| `frostiq/engine.py` | Reading normalization, policy, per-truck incident evaluation, and evidence |
| `frostiq/app.py` | Flask routes and server configuration |
| `frostiq/templates/index.html` and `frostiq/static/` | Fleet, truck timeline, replay controls, and incident views |
| `frostiq/__main__.py` | CLI replay using the default seed or an explicit input path |
| `frostiq/summary.py` | Optional provider integration and deterministic handoff rendering |
| `tests/test_engine.py` and `tests/test_app.py` | Seed expectations, boundary cases, and HTTP tests |
| `starter_kit/data/sensor_readings.json` | Original synthetic input bundled with the app |

Proposed routes are `GET /` for the console, `GET /api/replay` for a snapshot with an optional bounded `at` timestamp, and `GET /healthz` for service health. The initial snapshot includes the dataset's replay bounds and policy. If AI is implemented, `POST /api/incidents/<id>/summary` resolves facts server-side and accepts only known bundled incidents.

## 5. LLM design

**The model's job is to improve an operator handoff.** The rules engine owns all eligibility, times, measurements, alert deduplication, and state transitions. Every incident has a deterministic sentence that works locally and on Cloud Run with the AI flag off.

Example base summary: “T-01 triggered a high-temperature alert at 08:30 after 20 minutes of warm observations above the 8.0°C demo limit. The first at-or-below-limit reading was recorded at 08:45.”

### Optional feature contract

- Send only structured, synthetic incident facts needed for the handoff. Keep raw telemetry, identities, secrets, and free-form operator input out of the request.
- Ask Gemini for a structured handoff selection from approved options using evidence such as freshness and recovery state. Example actions include **verify current readings**, **check telemetry connectivity**, and **review the excursion history**. Validate the response against the incident state and render the facts and action with server-controlled wording. This keeps temperatures and timestamps exact and limits output to supported observations.
- Label model-assisted output in the UI. Block unsupported conclusions such as “reefer failed” or “cargo is safe.” Give the model no tools or ability to change incident data.
- Keep the feature flag off by default, with the model ID and Vertex location supplied through configuration. If enabled, use Application Default Credentials from the Cloud Run service account, with scoped Vertex access. Verify the selected model and location in the project first. [Google Gen AI SDK migration guide](https://docs.cloud.google.com/gemini-enterprise-agent-platform/machine-learning/python-sdk/sdk-migration)
- Invoke only on operator request. Apply a short SDK timeout and an input/output budget. Reuse a checked result for the same immutable incident facts when possible. On timeout, quota error, empty response, or failed validation, return the base summary and record the outcome without logging request contents.
- Keep the AI endpoint off on the public demo unless it is protected or the predefined handoff notes are generated ahead of time. This limits spend and keeps ordinary replay traffic independent of model availability.

**Go/no-go** — add Gemini after the hosted rules workflow, tests, and submissions are in good shape. Keep it only if the handoff shows a clear operator benefit. Verify recovered, active, and stale cases, and simulate provider failure. Describe the actual delivered behavior in the README.

## 6. Verification and expected seed results

| Truck | Expected result with defaults |
|---|---|
| T-01 | Warm begins at 08:10, one incident opens at 08:30, and recovery is observed at 08:45. |
| T-02 | The isolated 08:10 spike clears without alerting. |
| T-03 | All recorded temperatures stay within the configured limit. |
| T-04 | The 08:30 to 08:40 gap breaks the pending sequence. At 08:39 the truck shows stale telemetry. No heat incident opens. |
| T-05 | The raw records arrive out of order in the file. Event-time sorting yields the same timeline and decision as T-01. |

Expected total for the completed seed replay is **two confirmed incidents, both recovered**. Before implementation, the stock helper found only T-01 when run directly on the raw input. Sorting the input exposed T-05. The stock fixed-cadence duration calculation still needs replacement for real gaps.

Additional tests:

- Exactly 8.0°C stays within the limit. Exactly 20 minutes on a warm sample confirms an incident.
- An irregular but allowable cadence uses actual timestamps. Exactly 8 minutes stays in bounds. A larger gap interrupts pending evidence.
- Warm readings after confirmation keep one incident. Staleness during an incident keeps it open. Recovery followed by another sustained episode creates a second incident.
- Shuffling input produces the same result. Identical duplicates are harmless. Conflicting duplicates and invalid readings fail clearly.
- Earlier replay snapshots exclude future samples. Empty or pre-start snapshots and invalid replay times produce clear responses.
- The browser and CLI produce the same incident list. The deployed console loads, the replay API responds, the known alerts are visible, and Cloud Run startup logs are readable.
- If AI is shipped, grounded fact rendering and fallback behavior pass with a fake provider before a live model check.

## 7. Deployment, security, and reliability

- Deploy a `frostiq` Cloud Run service in project `hcltech-hackathon-sahil-2026`, region `asia-south1`. Bind Gunicorn to the injected `PORT`. Start with zero minimum instances and a small maximum instance count suitable for a read-only demo.
- Validate seed data at startup. Use a small health endpoint and Cloud Logging for startup and errors. Log incident counts or reason codes when useful. Keep secrets and payloads out of logs.
- Make the evaluator demo reachable with anonymous access if the submission instructions call for a public URL. Serve bundled synthetic data and read-only replay routes on that endpoint. Keep uploads and acceptance of arbitrary telemetry outside this public surface.
- Keep cloud credentials in the platform-provided identity. If the AI feature is disabled, the runtime needs no Vertex permission.
- A snapshot scans the already sorted samples, which fits this dataset. At **10×** volume, benchmark first. For continuous fleet traffic, partition by truck, persist the last processed state and events, and use idempotent writes and a bounded late-event policy. If notifications are added, they need durable deduplication and retries.
- Validate the deployed URL from a browser session without a Google login and record the result in the README. Keep the CLI replay available for judging and demos.

## 8. Delivery sequence and evaluator package

| Time box | Deliverable and exit check |
|---|---|
| 0–60 min | Validate inputs, implement the engine, and pin the five seed scenarios in tests. CLI shows two recovered alerts. |
| 60–120 min | Build the replay API and console. Confirm pending, alert, recovery, and stale states are easy to see. |
| 120–165 min | Containerize, deploy, and smoke-test the browser, API, and logs. Fix deployment or usability blockers first. |
| 165–225 min | Finish submission docs, check the ZIP, and rehearse. Use remaining time for the optional Gemini enhancement only after the core deliverables are ready. |

- **Repository** — source, key tests, run commands, bundled seed data for reproducibility, and the concise 1–2 page `SOLUTION_DESIGN.md` required by the case brief. This detailed plan is a working document for the build.
- **TalentStudio ZIP** — one text-readable PDF export of the short design, top-level `README.md`, and essential source and tests. The quick guide gives a 50 MB limit and says the reviewer reads 15 files total. Keep the README front-loaded with the deployed URL, evidence map, run and test commands, and gaps. Check the final portal instructions for bundling seed data. If the review ZIP omits the supplied seed, document the exact path, include self-contained tests, and keep the complete runnable dataset in the repo and deployed app.
- **Demo** — start with the dispatcher view. Replay T-01 from pending through recovery, show why T-02 stays quiet, then inspect T-04's missing interval. Finish by showing the equivalent T-05 decision and explaining the offline ordering policy.
- **Panel defense** — be ready to explain how cargo-specific thresholds would be set, how delayed packets would be handled in production, how state would survive restarts, and what changes at 10× volume. Tie each answer back to a concrete decision or test.

## 9. Decisions to validate with Nimbus Freight

- What limits and time allowances apply to each cargo profile?
- How frequently should an operator be told about lost telemetry, and who owns the response?
- What evidence does the operations team require before they consider a truck recovered?
- How should live late arrivals be handled after an operator has already been notified?
- How will Nimbus measure success? Start with alert volume per trip, time to detection, and the share of incidents operators consider actionable. Estimate impact only after representative trip data and operator feedback are available.
