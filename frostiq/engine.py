"""Deterministic cold-chain policy and single-reading state transitions."""

import re
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from math import isfinite

IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")


class Conflict(ValueError):
    """The request conflicts with existing telemetry or configuration."""


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError(
            "Use 1–64 letters, digits, underscores or hyphens for identifiers."
        )
    return value


def parse_time(value, *, demo=False):
    if not isinstance(value, str) or len(value) > 40 or "T" not in value:
        raise ValueError("Provide an ISO 8601 timestamp.")
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            if not demo:
                raise ValueError("Live timestamps require an explicit timezone offset.")
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone(timezone.utc)
    except OverflowError as error:
        raise ValueError("Timestamp is outside the supported range.") from error


def iso(stamp):
    return stamp.isoformat(timespec="microseconds").replace("+00:00", "Z")


def temperature(value):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not -273.15 <= value <= 200
    ):
        raise ValueError(
            "Temperature must be a finite Celsius value between -273.15 and 200."
        )
    return float(value)


@dataclass(frozen=True)
class Policy:
    policy_id: str
    version: str
    name: str
    lower_c: float | None
    upper_c: float | None
    confirmation_minutes: float = 10
    max_gap_minutes: float = 8
    recovery_minutes: float = 0

    def __post_init__(self):
        identifier(self.policy_id)
        identifier(self.version)
        if (
            not isinstance(self.name, str)
            or not self.name.strip()
            or len(self.name) > 100
        ):
            raise ValueError("Policy name must contain 1–100 characters.")
        if self.lower_c is None and self.upper_c is None:
            raise ValueError("Provide at least one temperature limit.")
        for limit in (self.lower_c, self.upper_c):
            if limit is not None:
                temperature(limit)
        if (
            self.lower_c is not None
            and self.upper_c is not None
            and self.lower_c >= self.upper_c
        ):
            raise ValueError("Lower limit must be below the upper limit.")
        for value, minimum in (
            (self.confirmation_minutes, 1),
            (self.max_gap_minutes, 1),
            (self.recovery_minutes, 0),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not minimum <= value <= 1440
                or not isfinite(value)
            ):
                raise ValueError(
                    f"Policy durations must be between {minimum} and 1440 minutes."
                )

    @property
    def key(self):
        return f"{len(self.policy_id)}-{self.policy_id}-{self.version}"

    def direction(self, value):
        if self.upper_c is not None and value > self.upper_c:
            return "high"
        if self.lower_c is not None and value < self.lower_c:
            return "low"
        return None


DEMO_POLICY = Policy("replay", "1", "Seed replay · 10-minute confirmation", None, 8)
DEMO_POLICIES = (
    Policy("demo-sensitive", "1", "Illustrative sensitive cargo", 2, 8, 10, 8),
    Policy("demo-frozen", "1", "Illustrative frozen cargo", None, -15, 10, 8),
)


def initial_state(truck_id, shipment_id, policy, since):
    return {
        "truck_id": truck_id,
        "shipment_id": shipment_id,
        "policy": asdict(policy),
        "active": True,
        "started_at": iso(since),
        "last_at": None,
        "latest_c": None,
        "due_at": iso(since + timedelta(minutes=policy.max_gap_minutes)),
        "pending": None,
        "open_incident": None,
        "recovery_since": None,
    }


def active_status(state, at):
    last = parse_time(state["last_at"]) if state["last_at"] else None
    stale = state["active"] and bool(state["due_at"] and iso(at) > state["due_at"])
    return {
        **state,
        "status": (
            "inactive"
            if not state["active"]
            else "open"
            if state["open_incident"]
            else "pending"
            if state["pending"] and not stale
            else "in_range"
            if last
            else "awaiting"
        ),
        "freshness": "stale" if stale else "current" if last else "awaiting",
    }


def advance(previous, stamp, value):
    """Return updated state, an incident to upsert, and the lifecycle change."""
    state = deepcopy(previous)
    policy = Policy(**state["policy"])
    at = iso(stamp)
    if not state["active"]:
        raise Conflict("Truck has no active shipment.")
    if at < state["started_at"] or (state["last_at"] and at <= state["last_at"]):
        raise Conflict("Late or conflicting reading. The current state was preserved.")

    if state["due_at"] and at > state["due_at"]:
        state["pending"] = None
        state["recovery_since"] = None

    state.update(
        last_at=at,
        latest_c=value,
        due_at=iso(stamp + timedelta(minutes=policy.max_gap_minutes)),
    )
    direction = policy.direction(value)
    incident = state["open_incident"]
    if incident:
        if direction is None:
            state["recovery_since"] = state["recovery_since"] or at
            elapsed = stamp - parse_time(state["recovery_since"])
            if elapsed >= timedelta(minutes=policy.recovery_minutes):
                incident.update(status="recovered", recovered_at=at)
                state.update(open_incident=None, pending=None, recovery_since=None)
                return state, incident, "recovered"
        else:
            state["recovery_since"] = None
            if direction == incident["direction"]:
                extreme = max if direction == "high" else min
                incident["extreme_c"] = extreme(incident["extreme_c"], value)
                incident["last_breach_at"] = at
                return state, incident, None
        return state, None, None

    if direction is None:
        state["pending"] = None
        return state, None, None

    pending = state["pending"]
    if not pending or pending["direction"] != direction:
        pending = {"direction": direction, "since": at, "extreme_c": value}
        state["pending"] = pending
    extreme = max if direction == "high" else min
    pending["extreme_c"] = extreme(pending["extreme_c"], value)
    if stamp - parse_time(pending["since"]) < timedelta(
        minutes=policy.confirmation_minutes
    ):
        return state, None, None

    incident_id = sha256(
        "|".join(
            (
                state["truck_id"],
                state["shipment_id"],
                policy.key,
                direction,
                pending["since"],
            )
        ).encode()
    ).hexdigest()
    incident = {
        "id": incident_id,
        "truck_id": state["truck_id"],
        "shipment_id": state["shipment_id"],
        "direction": direction,
        "started_at": pending["since"],
        "confirmed_at": at,
        "last_breach_at": at,
        "recovered_at": None,
        "extreme_c": pending["extreme_c"],
        "status": "open",
        "policy": state["policy"],
    }
    state.update(pending=None, open_incident=incident)
    return state, incident, "opened"
