"""Seed normalization and immutable replay snapshots."""

import json
import re
from collections import defaultdict

from .engine import (
    DEMO_POLICY,
    Conflict,
    active_status,
    advance,
    identifier,
    initial_state,
    iso,
    parse_time,
    temperature,
)


class Replay:
    def __init__(self, source):
        grouped = defaultdict(dict)
        for row in json.loads(source.read_text())["readings"]:
            truck = identifier(row["truck_id"])
            stamp = parse_time(row["timestamp"], demo=True)
            value = temperature(row["temperature_c"])
            if stamp in grouped[truck] and grouped[truck][stamp] != value:
                raise Conflict(
                    f"Conflicting demo readings for {truck} at {iso(stamp)}."
                )
            grouped[truck][stamp] = value
        if not grouped:
            raise ValueError("Seed data has no readings.")
        self.trucks = {
            truck: sorted(samples.items()) for truck, samples in grouped.items()
        }
        self.start = min(samples[0][0] for samples in self.trucks.values())
        self.end = max(samples[-1][0] for samples in self.trucks.values())

    def resolve_truck(self, value):
        if isinstance(value, str):
            name = value.strip().casefold()
            for truck in self.trucks:
                if truck.casefold() == name:
                    return truck
            alias = re.fullmatch(r"(?:t|truck)[ _-]*([0-9]{1,4})", name)
            if alias:
                suffix = int(alias[1])
                matches = [
                    truck
                    for truck in self.trucks
                    if (number := re.fullmatch(r"t-([0-9]{1,4})", truck.casefold()))
                    and int(number[1]) == suffix
                ]
                if len(matches) == 1:
                    return matches[0]
        available = ", ".join(sorted(self.trucks))
        raise ValueError(
            f"Truck not found in this replay. Available trucks: {available}."
        )

    def at(self, instant=None):
        stamp = instant or self.end
        if not self.start <= stamp <= self.end:
            raise ValueError("Replay time is outside the supplied dataset.")
        trucks, incidents = [], {}
        for truck, recordings in self.trucks.items():
            state = initial_state(truck, "seed-july", DEMO_POLICY, self.start)
            samples = []
            for observed, value in recordings:
                if observed > stamp:
                    break
                state, event, _ = advance(state, observed, value)
                if event:
                    incidents[event["id"]] = event
                samples.append({"at": iso(observed), "c": value})
            trucks.append({**active_status(state, stamp), "samples": samples})
        return {
            "at": iso(stamp),
            "start": iso(self.start),
            "end": iso(self.end),
            "trucks": trucks,
            "incidents": sorted(
                incidents.values(),
                key=lambda event: event["confirmed_at"],
                reverse=True,
            ),
        }
