# FrostIQ | Cold-chain alerting for Nimbus Freight

**HCLTech FDE Case Study 2.** FrostIQ helps dispatchers spot sustained temperature excursions, identify missing telemetry, and inspect the readings behind each incident. The submitted dashboard replays **54 observations across five trucks** and opens at **08:20**, when the two alerts confirm.

## Open the demo

[Private Cloud Run service](https://frostiq-v2-126105106698.asia-south1.run.app) · Mumbai, asia-south1. The hosted service requires an authorized Google Cloud identity. Use the authenticated proxy with an account that has invoke permission:

```bash
gcloud run services proxy frostiq-v2 --project=hcltech-hackathon-sahil-2026 --region=asia-south1 --port=8080
```

Open [http://localhost:8080](http://localhost:8080). Replay works without a FrostIQ analyst session. To use Gemini, click the floating sparkle and sign in with the operator token provided through an authorized channel. The chat reopens after sign-in. The temporary model permission expires **14 December 2026 at 13:31 IST**. Replay works independently.

## Run and test locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m flask --app frostiq.app:create_app run
python -m unittest discover -s tests -v
```

Visit [http://127.0.0.1:5000](http://127.0.0.1:5000). Python 3.12 is the tested runtime. For optional local analyst sign-in, provide a FROSTIQ_TOKEN environment variable. Live Gemini also needs FROSTIQ_GEMINI_MODEL, a Google Cloud project, and approved Vertex AI application credentials. The bundled seed is sufficient for replay and tests.

## Demo in three steps

1. **Alert opens:** T-01 and T-05 each get one alert at 08:20. Open the notification bell, inspect the chart, or select **Play from start** to see the alerts appear.
2. **Missing data:** T-04 is stale at 08:39. The 08:30–08:40 gap breaks its warm sequence. **Recovery** shows T-01 and T-05 closing at 08:45.
3. **Ask FrostIQ:** Ask “Triage t-04 from 8:20 to 8:40” in the floating Gemini chat. The yellow reply explains the gap and automatically selects the truck and interval. **View evidence** jumps to the chart.

## Requirements and evidence

| Requirement | Key files and behavior |
|---|---|
| Replay the supplied data | [replay.py](frostiq/replay.py) validates, sorts, and deduplicates the [seed](starter_kit/data/sensor_readings.json). |
| Detect sustained excursions and avoid duplicate alerts | [engine.py](frostiq/engine.py) applies **>8°C**, **10-minute** confirmation, and a gap cutoff **>8 minutes**. One open incident is updated until observed recovery. |
| Report and explain decisions in a browser | [app.py](frostiq/app.py) serves snapshots. [index.html](frostiq/templates/index.html), [app.js](frostiq/static/app.js), and [style.css](frostiq/static/style.css) implement the timeline, fleet, alerts, and notifications. |
| Natural-language review | [assistant.py](frostiq/assistant.py) asks Gemini for truck and time parameters. Python produces the verdict and evidence. |
| Verify behavior and access controls | [test_frostiq.py](tests/test_frostiq.py) covers boundaries, gaps, duplicate and late readings, sign-in, assistant authorization, truck aliases, and verdict severity. |
| Deploy the app and persist backend telemetry | [Dockerfile](Dockerfile) and [requirements.txt](requirements.txt) define the runtime. [storage.py](frostiq/storage.py) provides Firestore transactions for the protected live API. |

**Stack:** Python, Flask, Gunicorn, HTML, CSS, vanilla JavaScript, Cloud Run, Firestore for protected live APIs, and Gemini 3.5 Flash on Vertex AI.

## Trade-offs and scope

- The dashboard stays in seed replay after analyst sign-in. Protected live APIs support direct telemetry and shipment policy tests.
- Replay is deterministic. The temperature limit and timing values are demo assumptions. Missing readings leave the temperature unknown.
- Cloud Run and an analyst session gate model access. A failed model request leaves the dashboard replay available. Credentials are kept out of the repo and submission archive.
- Pub/Sub, external paging, shared caching, and validation at 10,000-device scale are production follow-ups.

[Solution design PDF](docs/FrostIQ_Solution_Design.pdf)
