# FrostIQ end-to-end workflow

[Design plan](DESIGN_PLAN.md) · [Architecture](architecture.svg) · [Implementation guide](v2/IMPLEMENTATION.md)

## Evaluator journey

| Action | What the analyst sees | What happens underneath |
|---|---|---|
| Open FrostIQ | Seed replay at 08:20 with T-01 selected and two open alerts | Flask serves HTML. JavaScript fetches the completed snapshot to locate the earliest confirmation and loads that timestamp. |
| Play from start | The replay advances five simulated minutes at a time | Each tick requests a new snapshot. When confirmations cross the prior cursor, newly confirmed incidents appear in the notification bell. |
| Choose a milestone | Alert opens, Brief spike, Missing data, or Recovery | The browser sets the truck and cursor, then redraws fleet, chart, and alert data from one response. |
| Inspect a truck | Observations, policy line, confirmation and recovery markers, and shaded gaps | The snapshot already includes chart data. Hover or tap inspects a measured value, and dragging zooms. |
| Open Notifications | Replay alerts and unread markers | The browser tracks seen incident IDs. Selecting an alert opens the relevant truck. |
| Open Ask FrostIQ | A floating Gemini chat in the lower right | Sign in from the header or chat. The analyst session preserves the replay cursor and selection. |
| Ask for a window | A color-coded verdict and supporting observations | Gemini extracts parameters. Flask validates them and runs the deterministic evidence calculation. The browser highlights the returned interval automatically. |
| View evidence | Focus moves to the truck chart | The chat closes. Reopen it to see the conversation again within the same page. |

## Request path

1. Cloud Run requires an authorized identity. An authorized evaluator can use the local proxy. Analyst sign-in is a separate gate for Gemini.
2. **GET /api/replay** accepts an optional ISO timestamp named **at**. Omitting it returns the completed seed snapshot. An out-of-range cursor produces a validation error.
3. The engine processes samples through the replay cursor. The response includes policy, latest observation, freshness, chart readings, and incident history. Earlier observations supply carry-in state for a query window.
4. **POST /api/assistant** accepts an analyst’s question and selected replay context. Gemini proposes the truck and time bounds. Python canonicalizes aliases such as **t-04**, checks the bounds, and returns the verdict, severity, evidence, and a chart action. The deterministic endpoint path also supports automated checks.
5. **GET /api/session** retrieves analyst status, and **POST /api/session** starts an HttpOnly session using the operator token. Cookie-authenticated actions include a CSRF token.

## Example decisions

| Replay time | Observation | Outcome |
|---|---|---|
| 08:15 | T-01 first read warm at 08:10 | Five minutes of evidence. Pending. |
| 08:20 | T-01 and T-05 each have a qualifying warm reading | One alert opens for each truck. Later warmth updates those alerts. |
| 08:39 | T-04 last reported at 08:30 | Stale telemetry. The dashboard shows an amber warning. |
| 08:40 | T-04 resumes after a 10-minute gap | The gap breaks prior evidence, so the new warm reading starts a new sequence. |
| 08:45 | T-01 and T-05 report in range | Both incidents recover and remain in history. |

For “Triage T-04 from 08:25 to 08:45,” Gemini proposes that truck and interval. Python returns a yellow verdict with the 08:30–08:40 gap. The browser applies the interval automatically.

## Failure handling and boundaries

The browser retries transient replay errors and retains its last successful snapshot. Model calls are operator-gated and bounded by a deadline. If Gemini is unavailable, the seed playback, timeline, and alert evidence remain usable. The browser does not use the protected live-ingestion endpoints. The bundled data is synthetic.
