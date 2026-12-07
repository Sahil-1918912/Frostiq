# FrostIQ V2 application

The application uses a **10-minute confirmation** demo policy with 8°C as the warm limit and over 8 minutes as the telemetry-gap cutoff. This synthetic policy is an example. Actual shipments require a validated cargo policy, calibrated sensors, and agreed response procedures.

## Run and verify

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
FROSTIQ_TOKEN=local-demo flask --app frostiq.app:create_app run
python -m unittest discover -s tests -v
```

Open the Flask URL. The signed-out console opens the seed replay at **08:20**, with both confirmed incidents and T-01’s evidence visible. Use **Play from start** for automatic playback or jump to **Alert opens**, **Brief spike**, **Missing data**, or **Recovery**. T-01 and T-05 confirm at 08:20 and recover at 08:45. Select T-04 and ask FrostIQ to review 08:25–08:45 to see the evidence gap.

The browser console stays in **Seed replay** before and after sign-in. Use **Sign in** in the header to enable Gemini-assisted replay questions. The local process uses volatile memory for the retained telemetry API when `FROSTIQ_PROJECT` is unset.

## Cloud and access

The authenticated Cloud Run deployment is [frostiq-v2](https://frostiq-v2-126105106698.asia-south1.run.app) in Mumbai. Its Firestore database is named `frostiq-v2`. Hosted browser checks passed replay alerts, sign-in, the floating Gemini chat, and evidence navigation. Earlier hosted checks exercised the protected live API through incident recovery and shipment closure. The deployed revision also supports Gemini-assisted questions after analyst sign-in.

- The Cloud Run service uses `FROSTIQ_PROJECT` and `FROSTIQ_DATABASE` for Firestore. Assign `FROSTIQ_TOKEN` from Secret Manager. Cloud Run service invocation and app-level access are separate gates. The analyst signs in with the app token and receives an eight-hour HttpOnly, SameSite session cookie. The app checks a CSRF token on signed-in write requests. Direct device/API clients still use the token header.
- Access the private service locally with `gcloud run services proxy frostiq-v2 --project=hcltech-hackathon-sahil-2026 --region=asia-south1 --port=8080`, then browse to http://localhost:8080. The Google account running the command needs Cloud Run invoke access. Retrieve the app token from the `frostiq-v2-operator-token` secret using an authorized account.
- For live Gemini, select **Sign in** in the header and open **Ask FrostIQ** using the floating Gemini button. Ask a question such as “Triage T-04 from 08:25 to 08:45.” Gemini 3.5 Flash extracts the truck and timestamps. Python evaluates the evidence, and **View evidence** opens that window. The dashboard offers one Gemini chat entry point for replay questions. The structured replay endpoint remains available for automated checks. The temporary inference-only runtime grant expires on 14 December 2026 at 13:31 IST.
- The shared operator token is a hackathon access control for one team. Production requires per-device identities, separate operator permissions, and tenant isolation.

## Analyst console

- Use the **Notifications** bell beside the FrostIQ logo to open a compact alert popover. Replay posts an in-app notice when the replay clock crosses confirmation. Open a notification to inspect the truck, or use **View all alerts** for the full history. Read status is local to the current tab.
- Hover or tap the temperature chart to inspect a measured reading, use the reading buttons or arrow keys for keyboard navigation, and drag a time interval to zoom. Amber shading identifies gaps. Use **Reset zoom** to return to the complete timeline.
- The **Incomplete telemetry** banner uses the replay cursor to surface overdue readings. A stale sensor leaves the current temperature unknown. An open incident remains open until observed recovery.

## API and limits

| Path | Behavior |
|---|---|
| `GET /`, `GET /healthz` | Console and process health |
| `GET /api/replay?at=...` | Historical replay used by the evaluator dashboard |
| `POST /api/assistant` | Read-only replay verdict and chart navigation |
| `POST /api/live/policies` | Create an immutable policy version |
| `POST /api/live/shipments` | Activate a shipment with a selected policy version |
| `POST /api/live/readings` | Deduplicate and evaluate one truck reading, then atomically update state and open incident documents |
| `GET /api/live/fleet`, `GET /api/live/open`, `GET /api/live/incidents` | Paginated live fleet, open-alert projection, and history |
| `GET /api/session`, `POST /api/session`, `POST /api/session/logout` | Analyst session status, sign-in, and sign-out |
| `GET /api/live/alerts` | Protected recent live alerts endpoint |
| `GET /api/live/due` | Bounded Firestore query for expired telemetry deadlines. Inactive shipments have no deadline |
| `GET /api/live/trucks/<truck>/timeline?shipment=...` | At most the latest 200 observations for the selected shipment |
| `POST /api/live/trucks/<truck>/close` | End an assignment after its open incident has recovered |

For API clients, pass the app token as `X-FrostIQ-Token` (or `Authorization: Bearer …` when that header is unused by the hosting layer). Live timestamps require an explicit offset. Use a new shipment ID when changing a truck to a different policy. Reassignment of an active shipment is rejected by the MVP.

**What scales now:** a reading transaction touches only one truck, its sample and relevant incident. The open inbox queries a dedicated Firestore collection. Historical writes remain shipment-scoped. Fleet filters and metrics are local to the loaded page. The evaluator notification surface is the seed replay bell. External delivery, scheduled background checks, Pub/Sub, and a shared cache are later V2 increments. The UI computes freshness for the visible trucks, and the due API supports a later scheduler without a fleet-wide scan. Capacity under 10,000 simultaneous submissions has not been benchmarked.
