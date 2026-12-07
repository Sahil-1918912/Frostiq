# FrostIQ solution design

[Architecture](architecture.svg) · [Workflow](END_TO_END_WORKFLOW.md) · [Submission PDF](FrostIQ_Solution_Design.pdf)

## Product and scope

Nimbus Freight needs to spot sustained temperature excursions without alerting on every warm observation. FrostIQ replays 54 synthetic observations across five trucks. The browser opens at 08:20 with T-01 and T-05’s confirmed alerts. The dashboard stays in seed replay after sign-in.

Analysts can play from the start or jump to alert confirmation, a brief spike, missing telemetry, and recovery. The console shows fleet state, the interactive truck timeline, policy limits, incident history, and an in-app notification bell. A confirmed incident generates one notification as playback reaches its confirmation time.

## Deterministic rules

| Rule | Demo behavior |
|---|---|
| Temperature | Strictly **above 8°C** is warm. A reading at 8°C is in range. The engine can also apply a configured lower limit under an assigned cargo policy. |
| Confirmation | Confirm on a warm observation **at least 10 elapsed minutes** after the first warm observation in the same sequence. A clock tick cannot confirm heat. |
| Telemetry gap | A gap strictly **greater than 8 minutes** breaks a pending sequence. The same cutoff determines staleness at the replay cursor. Exact eight-minute intervals are allowed. |
| Duplicate alerts | The first qualifying transition opens one incident. Later warm observations update it. Group by truck, sort by event time, and collapse identical seed samples. Conflicting observations at the same truck and timestamp fail validation. |
| Recovery | The first observed sample at or below 8°C closes a demo incident. An open incident stays open through missing telemetry. |
| Window evidence | Include samples through the selected end and use earlier history to establish carry-in state. Surface gaps separately from thermal state. |

The seed timestamps use a shared time basis. The demo limits need validation for real cargo. Sampled readings support an inference with a bounded evidence gap.

## Architecture

1. **Ingest and retain** validates and sorts the bundled seed at startup.
2. **Detect** evaluates each truck through the requested replay time and returns incident evidence and freshness.
3. **Triage** prioritizes open incidents, overdue readings, and pending warmth. Recovered incidents stay in history.
4. **Serve the console** returns one snapshot for the fleet, chart, and alert list. JavaScript emits in-app notifications as confirmations enter the replay window.
5. **Monitor and recover** uses Cloud Logging and bounded replay retries. The same snapshot can be recomputed from the seed.

Flask and Gunicorn run on Cloud Run in Mumbai. The frontend uses HTML, CSS, and JavaScript. Seed replay reads the bundled file. Protected live APIs retain transactional truck state and incident history in Firestore. They are separate from the evaluator-facing workflow.

## Ask FrostIQ

The floating Gemini sparkle opens the chat. An analyst session enables Gemini 3.5 Flash on Vertex AI. Gemini extracts a truck and interval, Flask validates them, and Python determines the verdict. FrostIQ highlights the interval automatically. **View evidence** closes the chat and focuses the chart. Reopening retains the conversation within the page.

Red indicates a confirmed incident. Yellow indicates pending warmth or incomplete telemetry. Green indicates sufficient evidence and no pending or confirmed breach. For T-04 from 08:25 to 08:45, the 08:30–08:40 gap breaks the warm sequence and no incident confirms. The result is yellow.

## Security, resilience, and verification

Cloud Run is private. Analyst sessions gate model calls and cookie-authenticated actions use CSRF protection. Firestore and Vertex AI use the runtime identity. The browser retries transient replay failures, and the backend retries temporary model failures within a short deadline. If Gemini is unavailable, replay and its chart evidence remain usable.

- **T-01 and T-05** confirm at 08:20 and recover at 08:45, with one alert each. T-05 verifies out-of-order input.
- **T-02** briefly warms and clears. **T-03** stays in range. **T-04** becomes stale at 08:39 and never confirms heat.
- Automated tests cover the engine, API, authorization, aliases and severity. Hosted checks cover replay, sign-in, Gemini and evidence navigation.

For production, add authenticated fleet ingestion, Pub/Sub buffering and retries, durable notification delivery, approved cargo policies, and capacity validation. [Production proposal](v2/DESIGN.md)
