"""FrostIQ browser app and direct telemetry API."""

import os
from datetime import datetime, timedelta, timezone
from functools import wraps
from hmac import compare_digest
from pathlib import Path
from secrets import token_urlsafe

from flask import Flask, jsonify, render_template, request
from itsdangerous import BadData, URLSafeTimedSerializer
from werkzeug.exceptions import HTTPException

from .engine import (
    DEMO_POLICIES,
    Conflict,
    Policy,
    active_status,
    identifier,
    iso,
    parse_time,
    temperature,
)
from .replay import Replay
from .storage import FirestoreStore, MemoryStore

SEED = Path(__file__).resolve().parents[1] / "starter_kit/data/sensor_readings.json"


def now():
    return datetime.now(timezone.utc)


def body():
    value = request.get_json()
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object.")
    return value


def pagination():
    try:
        limit = int(request.args.get("limit", "50"))
    except ValueError as error:
        raise ValueError("Limit must be an integer from 1 to 100.") from error
    if not 1 <= limit <= 100:
        raise ValueError("Limit must be an integer from 1 to 100.")
    cursor = request.args.get("after")
    if cursor:
        identifier(cursor)
    return limit, cursor


def create_app(store=None):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 8192
    replay = Replay(SEED)
    if store is None:
        project = os.environ.get("FROSTIQ_PROJECT")
        store = (
            FirestoreStore(project, os.environ.get("FROSTIQ_DATABASE", "(default)"))
            if project
            else MemoryStore()
        )

    def token():
        return app.config.get("FROSTIQ_TOKEN", os.environ.get("FROSTIQ_TOKEN", ""))

    def session_data():
        signer = (
            URLSafeTimedSerializer(token(), salt="frostiq-analyst-v1")
            if token()
            else None
        )
        cookie = request.cookies.get("frostiq_session")
        if signer and cookie:
            try:
                return signer.loads(cookie, max_age=8 * 60 * 60)
            except BadData:
                pass
        return None

    def token_authorized():
        supplied = request.headers.get("X-Frostiq-Token")
        if supplied is None:
            supplied = request.headers.get("Authorization", "").removeprefix("Bearer ")
        secret = token()
        return bool(secret) and compare_digest(supplied.encode(), secret.encode())

    def csrf_authorized(analyst):
        return compare_digest(
            request.headers.get("X-Frostiq-Csrf", "").encode(), analyst["csrf"].encode()
        )

    def protected(view):
        @wraps(view)
        def guard(*args, **kwargs):
            if token_authorized():
                return view(*args, **kwargs)
            analyst = session_data()
            if analyst:
                if request.method not in {"GET", "HEAD"} and not csrf_authorized(
                    analyst
                ):
                    return jsonify(error="Refresh your session and try again."), 403
                return view(*args, **kwargs)
            return jsonify(error="Sign in or provide a valid device access token."), 401

        return guard

    @app.get("/api/session")
    def session_status():
        return jsonify(analyst=session_data())

    @app.post("/api/session")
    def sign_in():
        data = body()
        supplied = data.get("token")
        name = data.get("name", "Analyst")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
            raise ValueError("Enter an analyst name up to 60 characters.")
        if (
            not isinstance(supplied, str)
            or not token()
            or not compare_digest(supplied.encode(), token().encode())
        ):
            return jsonify(error="Incorrect analyst access token."), 401
        analyst = {"name": name.strip(), "csrf": token_urlsafe(24)}
        response = jsonify(analyst=analyst)
        response.set_cookie(
            "frostiq_session",
            URLSafeTimedSerializer(token(), salt="frostiq-analyst-v1").dumps(analyst),
            max_age=8 * 60 * 60,
            httponly=True,
            secure=bool(os.environ.get("K_SERVICE")) or request.is_secure,
            samesite="Strict",
        )
        return response

    @app.post("/api/session/logout")
    @protected
    def sign_out():
        response = jsonify(analyst=None)
        response.delete_cookie("frostiq_session")
        return response

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(Conflict)
    def conflict(error):
        return jsonify(error=str(error)), 409

    @app.errorhandler(ValueError)
    def invalid(error):
        return jsonify(error=str(error)), 400

    @app.errorhandler(KeyError)
    def missing(error):
        return jsonify(error=str(error.args[0])), 404

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.description), error.code

    @app.errorhandler(Exception)
    def unexpected(error):
        app.logger.exception("request_failed path=%s", request.path)
        return jsonify(error="The service could not complete this request."), 503

    @app.get("/")
    def index():
        return render_template(
            "index.html", gemini_enabled=bool(os.environ.get("FROSTIQ_GEMINI_MODEL"))
        )

    @app.get("/healthz")
    def health():
        return jsonify(status="ok")

    @app.get("/api/replay")
    def replay_data():
        point = request.args.get("at")
        return jsonify(replay.at(parse_time(point, demo=True) if point else None))

    @app.get("/api/demo/policies")
    def examples():
        return jsonify(policies=[vars(policy) for policy in DEMO_POLICIES])

    @app.get("/api/live/policies")
    @protected
    def policies():
        items, cursor = store.page("policies", *pagination())
        return jsonify(policies=items, next=cursor)

    @app.post("/api/live/policies")
    @protected
    def create_policy():
        data = body()
        allowed = set(Policy.__dataclass_fields__)
        if (
            not data.keys() <= allowed
            or not {"policy_id", "version", "name"} <= data.keys()
        ):
            raise ValueError(
                "Provide policy_id, version, name and at least one temperature limit."
            )
        data.setdefault("lower_c", None)
        data.setdefault("upper_c", None)
        policy = Policy(**data)
        store.put_policy(policy)
        return jsonify(policy={**vars(policy), "key": policy.key}), 201

    @app.post("/api/live/shipments")
    @protected
    def assign():
        data = body()
        truck, shipment = (
            identifier(data.get("truck_id")),
            identifier(data.get("shipment_id")),
        )
        policy = data.get("policy_key")
        if (
            not isinstance(policy, str)
            or not 1 <= len(policy) <= 140
            or "/" in policy
            or policy in (".", "..")
        ):
            raise ValueError("Provide a valid policy key.")
        since = parse_time(data["started_at"]) if "started_at" in data else now()
        if since > now():
            raise ValueError("Start time cannot be in the future.")
        return jsonify(truck=store.assign(truck, shipment, policy, since)), 201

    @app.post("/api/live/trucks/<truck>/close")
    @protected
    def close(truck):
        return jsonify(truck=store.close(identifier(truck)))

    @app.post("/api/live/readings")
    @protected
    def ingest():
        data = body()
        truck, shipment = (
            identifier(data.get("truck_id")),
            identifier(data.get("shipment_id")),
        )
        stamp = parse_time(data.get("at"))
        if stamp > now() + timedelta(minutes=2):
            raise ValueError("Reading is too far in the future.")
        state, action = store.ingest(truck, shipment, stamp, temperature(data.get("c")))
        return jsonify(truck=active_status(state, now()), transition=action)

    @app.get("/api/live/fleet")
    @protected
    def fleet():
        items, cursor = store.page("trucks", *pagination())
        stamp = now()
        return jsonify(
            at=iso(stamp),
            trucks=[active_status(state, stamp) for state in items],
            next=cursor,
        )

    @app.get("/api/live/open")
    @protected
    def open_incidents():
        items, cursor = store.page("open", *pagination())
        return jsonify(incidents=items, next=cursor)

    @app.get("/api/live/incidents")
    @protected
    def history():
        items, cursor = store.page("incidents", *pagination())
        return jsonify(incidents=items, next=cursor)

    @app.get("/api/live/alerts")
    @protected
    def recent_alerts():
        return jsonify(alerts=store.recent_alerts(100))

    @app.get("/api/live/trucks/<truck>")
    @protected
    def truck_state(truck):
        state = store.truck(identifier(truck))
        if state is None:
            raise KeyError("Truck not found.")
        return jsonify(truck=active_status(state, now()))

    @app.get("/api/live/due")
    @protected
    def due():
        limit, _ = pagination()
        stamp = now()
        return jsonify(
            trucks=[active_status(state, stamp) for state in store.due(stamp, limit)]
        )

    @app.get("/api/live/trucks/<truck>/timeline")
    @protected
    def timeline(truck):
        shipment = identifier(request.args.get("shipment"))
        return jsonify(samples=store.timeline(identifier(truck), shipment, 200))

    @app.post("/api/assistant")
    def assistant():
        data = body()
        truck_id = data.get("truck_id")
        start = data.get("start")
        end = data.get("end")
        source = "rules"
        if "question" in data:
            from .assistant import interpret

            analyst = session_data()
            if not token_authorized() and not (analyst and csrf_authorized(analyst)):
                return jsonify(
                    fallback=True,
                    message="Sign in to ask Gemini, or use the replay controls.",
                )
            selected = interpret(
                data["question"],
                truck_id,
                start,
                end,
                os.environ,
                app.logger,
                available_trucks=sorted(replay.trucks),
            )
            if selected is None:
                return jsonify(
                    fallback=True,
                    message="Use the truck and time controls to review the same evidence.",
                )
            truck_id, start, end = selected
            source = "gemini"
        truck = replay.resolve_truck(truck_id)
        begin = parse_time(start, demo=True) if start else replay.start
        finish = parse_time(end, demo=True) if end else replay.end
        if not replay.start <= begin <= finish <= replay.end:
            raise ValueError("Choose a start and end within the replay dataset.")
        view = replay.at(finish)
        row = next(entry for entry in view["trucks"] if entry["truck_id"] == truck)
        relevant = [
            item
            for item in view["incidents"]
            if item["truck_id"] == truck
            and (not item["recovered_at"] or item["recovered_at"] >= iso(begin))
        ]
        samples = row["samples"]
        gaps = [
            {"from": earlier["at"], "to": later["at"]}
            for earlier, later in zip(samples, samples[1:])
            if later["at"] >= iso(begin)
            and parse_time(later["at"]) - parse_time(earlier["at"])
            > timedelta(minutes=row["policy"]["max_gap_minutes"])
        ]
        if row["freshness"] == "stale" and samples:
            gaps.append({"from": samples[-1]["at"], "to": iso(finish)})
        incomplete = bool(gaps) or not samples
        pending = row["status"] == "pending"
        if relevant:
            verdict, severity = "Confirmed temperature incident", "critical"
        elif pending:
            verdict, severity = "Breach pending confirmation", "warning"
        else:
            verdict, severity = "No confirmed temperature incident", "clear"
        if incomplete:
            verdict += " · Telemetry warrants review"
            if not relevant:
                severity = "warning"
        return jsonify(
            source=source,
            verdict=verdict,
            severity=severity,
            incidents=relevant,
            gaps=gaps,
            status=row["status"],
            latest_c=row["latest_c"],
            last_at=row["last_at"],
            view_evidence={"truck_id": truck, "start": iso(begin), "end": iso(finish)},
        )

    return app
