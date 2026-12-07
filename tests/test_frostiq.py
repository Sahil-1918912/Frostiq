import unittest
from datetime import datetime, timezone

from frostiq.app import create_app
from frostiq.engine import Policy, active_status, advance, initial_state, parse_time
from frostiq.storage import MemoryStore


class EngineTest(unittest.TestCase):
    def reading(self, start, values, policy=None):
        policy = policy or Policy("cargo", "1", "Cargo", 2, 8, 10, 8)
        state = initial_state("A", "shipment", policy, parse_time(start))
        changes = []
        for stamp, value in values:
            state, _, action = advance(
                state, parse_time(f"2026-07-20T08:{stamp}:00Z"), value
            )
            changes.append(action)
        return state, changes

    def test_ten_minutes_duplicate_open_and_recovery(self):
        state, changes = self.reading(
            "2026-07-20T08:00:00Z",
            [
                ("00", 8),
                ("05", 8.1),
                ("10", 9),
                ("15", 9),
                ("20", 10),
                ("25", 8),
            ],
        )
        self.assertEqual(changes, [None, None, None, "opened", None, "recovered"])
        self.assertIsNone(state["open_incident"])

    def test_gap_breaks_pending_and_staleness_keeps_open_incident(self):
        state, changes = self.reading(
            "2026-07-20T08:00:00Z",
            [
                ("00", 9),
                ("05", 9),
                ("15", 9),
                ("20", 9),
                ("25", 9),
            ],
        )
        self.assertEqual(changes, [None, None, None, None, "opened"])
        self.assertEqual(
            state["open_incident"]["started_at"], "2026-07-20T08:15:00.000000Z"
        )
        boundary = active_status(state, parse_time("2026-07-20T08:33:00Z"))
        stale = active_status(state, parse_time("2026-07-20T08:34:00Z"))
        self.assertEqual(boundary["freshness"], "current")
        self.assertEqual((stale["status"], stale["freshness"]), ("open", "stale"))

    def test_two_policies_and_recovery_dwell(self):
        samples = [("00", 1), ("05", 1), ("10", 1), ("15", 2), ("20", 2)]
        first, changes = self.reading(
            "2026-07-20T08:00:00Z",
            samples,
            Policy("first", "1", "First", 2, 8, 10, 8, 5),
        )
        other, _ = self.reading(
            "2026-07-20T08:00:00Z", samples, Policy("other", "1", "Other", 0, 8)
        )
        self.assertEqual(changes, [None, None, "opened", None, "recovered"])
        self.assertIsNone(first["open_incident"])
        self.assertIsNone(other["open_incident"])


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore()
        app = create_app(self.store)
        app.config.update(TESTING=True, FROSTIQ_TOKEN="secret")
        self.client = app.test_client()
        self.auth = {"Authorization": "Bearer secret"}

    def post(self, path, data):
        return self.client.post(path, json=data, headers=self.auth)

    def test_replay_and_assistant(self):
        demo = self.client.get("/api/replay").json
        self.assertEqual({i["truck_id"] for i in demo["incidents"]}, {"T-01", "T-05"})
        self.assertTrue(
            all(
                i["confirmed_at"].startswith("2026-07-20T08:20")
                for i in demo["incidents"]
            )
        )
        review = self.client.post(
            "/api/assistant",
            json={
                "truck_id": "T-04",
                "start": "2026-07-20T08:25:00Z",
                "end": "2026-07-20T08:45:00Z",
            },
        ).json
        self.assertEqual(len(review["gaps"]), 1)
        self.assertEqual(review["view_evidence"]["truck_id"], "T-04")
        self.assertEqual(review["incidents"], [])
        simple = self.client.post(
            "/api/assistant", json={"question": "Review T-04"}
        ).json
        self.assertTrue(simple["fallback"])

    def test_direct_ingestion_open_projection_and_pagination(self):
        self.assertEqual(self.client.get("/api/live/open").status_code, 401)
        policy = self.post(
            "/api/live/policies",
            {"policy_id": "cargo", "version": "1", "name": "Synthetic", "upper_c": 8},
        )
        self.assertEqual(policy.status_code, 201)
        for truck in ("A", "B"):
            result = self.post(
                "/api/live/shipments",
                {
                    "truck_id": truck,
                    "shipment_id": "trip",
                    "policy_key": policy.json["policy"]["key"],
                    "started_at": "2026-01-01T08:00:00Z",
                },
            )
            self.assertEqual(result.status_code, 201)
        first_page = self.client.get("/api/live/fleet?limit=1", headers=self.auth).json
        self.assertEqual(first_page["next"], "A")
        self.assertEqual(self.store.data["trucks"]["B"]["last_at"], None)
        for time, value, expected in [
            ("00", 9, None),
            ("05", 10, None),
            ("10", 11, "opened"),
            ("10", 11, "duplicate"),
            ("15", 12, None),
        ]:
            result = self.post(
                "/api/live/readings",
                {
                    "truck_id": "A",
                    "shipment_id": "trip",
                    "at": f"2026-01-01T08:{time}:00Z",
                    "c": value,
                },
            )
            self.assertEqual(result.json.get("transition"), expected, result.json)
        self.assertEqual(
            len(self.client.get("/api/live/open", headers=self.auth).json["incidents"]),
            1,
        )
        self.assertEqual(
            len(
                self.client.get(
                    "/api/live/trucks/A/timeline?shipment=trip", headers=self.auth
                ).json["samples"]
            ),
            4,
        )
        for time, c in [("05", 12), ("02", 9)]:
            result = self.post(
                "/api/live/readings",
                {
                    "truck_id": "A",
                    "shipment_id": "trip",
                    "at": f"2026-01-01T08:{time}:00Z",
                    "c": c,
                },
            )
            self.assertEqual(result.status_code, 409)
        self.assertEqual(self.post("/api/live/trucks/A/close", {}).status_code, 409)
        recovery = self.post(
            "/api/live/readings",
            {
                "truck_id": "A",
                "shipment_id": "trip",
                "at": "2026-01-01T08:20:00Z",
                "c": 8,
            },
        ).json
        self.assertEqual(recovery["transition"], "recovered")
        self.assertEqual(
            self.client.get("/api/live/open", headers=self.auth).json["incidents"], []
        )
        self.assertEqual(
            self.client.get("/api/live/incidents", headers=self.auth).json["incidents"][
                0
            ]["status"],
            "recovered",
        )
        self.assertEqual(self.post("/api/live/trucks/A/close", {}).status_code, 200)
        self.assertEqual(
            [
                item["truck_id"]
                for item in self.store.due(datetime.now(timezone.utc), 10)
            ],
            ["B"],
        )

    def test_analyst_sign_in_logout_and_csrf(self):
        self.assertEqual(self.client.get("/api/live/alerts").status_code, 401)
        response = self.client.post(
            "/api/session", json={"name": "Analyst", "token": "incorrect"}
        )
        self.assertEqual(response.status_code, 401)
        response = self.client.post(
            "/api/session", json={"name": "Ops", "token": "secret"}
        )
        self.assertIn("HttpOnly", response.headers["Set-Cookie"])
        self.assertEqual(self.client.get("/api/session").json["analyst"]["name"], "Ops")
        self.assertEqual(self.client.get("/api/live/alerts").json["alerts"], [])
        self.assertEqual(
            self.client.post("/api/session/logout", json={}).status_code, 403
        )
        csrf = response.json["analyst"]["csrf"]
        self.assertEqual(
            self.client.post(
                "/api/session/logout", json={}, headers={"X-Frostiq-Csrf": csrf}
            ).status_code,
            200,
        )
        self.assertIsNone(self.client.get("/api/session").json["analyst"])
        self.assertEqual(self.client.get("/api/live/alerts").status_code, 401)

    def test_gemini_requires_auth_and_uses_deterministic_evidence(self):
        from unittest.mock import patch

        question = {"question": "Triage t-04 from 8:20 to 8:40"}
        with patch("frostiq.assistant.interpret") as model:
            model.return_value = (
                "t-04",
                "2026-07-20T08:20:00Z",
                "2026-07-20T08:40:00Z",
            )
            self.assertTrue(
                self.client.post("/api/assistant", json=question).json["fallback"]
            )
            auth = self.client.post(
                "/api/session", json={"name": "Ops", "token": "secret"}
            ).json
            self.assertTrue(
                self.client.post("/api/assistant", json=question).json["fallback"]
            )
            model.assert_not_called()
            result = self.client.post(
                "/api/assistant",
                json=question,
                headers={"X-Frostiq-Csrf": auth["analyst"]["csrf"]},
            ).json
            self.assertEqual(result["source"], "gemini")
            self.assertEqual(result["view_evidence"]["truck_id"], "T-04")
            self.assertEqual(
                result["view_evidence"]["start"], "2026-07-20T08:20:00.000000Z"
            )
            self.assertEqual(
                result["view_evidence"]["end"], "2026-07-20T08:40:00.000000Z"
            )
            self.assertEqual(len(result["gaps"]), 1)
            self.assertEqual(result["incidents"], [])
            model.assert_called_once()

    def test_replay_canonicalizes_unambiguous_truck_aliases(self):
        for alias in ("t-04", "T4", "truck 04"):
            response = self.client.post("/api/assistant", json={"truck_id": alias})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["view_evidence"]["truck_id"], "T-04")
        response = self.client.post("/api/assistant", json={"truck_id": "T-404"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Truck not found", response.json["error"])

    def test_assistant_verdict_severity_follows_evidence(self):
        cases = (
            ("T-01", "08:20", "critical"),
            ("T-04", "08:40", "warning"),
            ("T-01", "08:15", "warning"),
            ("T-03", "08:40", "clear"),
        )
        for truck, end, severity in cases:
            with self.subTest(truck=truck, end=end):
                outcome = self.client.post(
                    "/api/assistant",
                    json={
                        "truck_id": truck,
                        "start": "2026-07-20T08:00:00Z",
                        "end": f"2026-07-20T{end}:00Z",
                    },
                ).json
                self.assertEqual(outcome["severity"], severity)
