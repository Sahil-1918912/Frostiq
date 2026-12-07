"""Firestore production storage and a process-local test/development store."""

from copy import deepcopy
from threading import RLock

from .engine import Conflict, Policy, advance, initial_state, iso


def apply_reading(state, previous, stamp, value):
    if not state["active"]:
        raise Conflict("Truck has no active shipment.")
    if previous:
        if previous["c"] != value:
            raise Conflict("Conflicting readings at the same timestamp.")
        return state, None, "duplicate"
    return advance(state, stamp, value)


class MemoryStore:
    def __init__(self):
        self.lock = RLock()
        self.data = {name: {} for name in ("policies", "trucks", "incidents", "open")}
        self.samples = {}

    def page(self, name, limit, after=None):
        with self.lock:
            keys = sorted(key for key in self.data[name] if not after or key > after)[
                : limit + 1
            ]
            return deepcopy([self.data[name][key] for key in keys[:limit]]), keys[
                limit - 1
            ] if len(keys) > limit else None

    def put_policy(self, policy):
        with self.lock:
            if policy.key in self.data["policies"]:
                raise Conflict("That policy version already exists.")
            self.data["policies"][policy.key] = {**vars(policy), "key": policy.key}

    def assign(self, truck, shipment, policy_key, since):
        with self.lock:
            policy = self.data["policies"].get(policy_key)
            if not policy:
                raise KeyError("Policy not found.")
            old = self.data["trucks"].get(truck)
            if old and (old["active"] or (truck, shipment) in self.samples):
                raise Conflict(
                    "Close the active shipment before assigning a new shipment ID."
                )
            state = initial_state(
                truck,
                shipment,
                Policy(**{k: v for k, v in policy.items() if k != "key"}),
                since,
            )
            self.data["trucks"][truck] = state
            self.samples.setdefault((truck, shipment), {})
            return deepcopy(state)

    def close(self, truck):
        with self.lock:
            state = self.data["trucks"].get(truck)
            if not state:
                raise KeyError("Truck not found.")
            if state["open_incident"]:
                raise Conflict(
                    "The current incident must recover before closing this shipment."
                )
            state.update(active=False, due_at=None, pending=None)
            return deepcopy(state)

    def ingest(self, truck, shipment, stamp, value):
        with self.lock:
            state = self.data["trucks"].get(truck)
            if not state:
                raise KeyError("Truck not found.")
            if state["shipment_id"] != shipment:
                raise Conflict("Shipment does not match current assignment.")
            samples = self.samples.setdefault((truck, shipment), {})
            new, incident, action = apply_reading(
                state, samples.get(iso(stamp)), stamp, value
            )
            if action != "duplicate":
                samples[iso(stamp)] = {"at": iso(stamp), "c": value}
                self.data["trucks"][truck] = new
                if incident:
                    self.data["incidents"][incident["id"]] = incident
                    if incident["status"] == "open":
                        self.data["open"][incident["id"]] = incident
                    else:
                        self.data["open"].pop(incident["id"], None)
            return deepcopy(new), action

    def timeline(self, truck, shipment, limit):
        with self.lock:
            if truck not in self.data["trucks"]:
                raise KeyError("Truck not found.")
            samples = self.samples.get((truck, shipment), {})
            return deepcopy([samples[key] for key in sorted(samples)[-limit:]])

    def truck(self, truck):
        with self.lock:
            return deepcopy(self.data["trucks"].get(truck))

    def recent_alerts(self, limit):
        with self.lock:
            alerts = sorted(
                self.data["incidents"].values(),
                key=lambda incident: incident["confirmed_at"],
                reverse=True,
            )
            return deepcopy(alerts[:limit])

    def due(self, now, limit):
        with self.lock:
            states = [
                state
                for state in self.data["trucks"].values()
                if state["active"] and state["due_at"] and state["due_at"] < iso(now)
            ]
            return deepcopy(sorted(states, key=lambda state: state["due_at"])[:limit])


class FirestoreStore:
    def __init__(self, project, database):
        from google.cloud import firestore

        self.db = firestore.Client(project=project, database=database)
        self.transactional = firestore.transactional

    def collection(self, name):
        return self.db.collection(f"frostiq_v2_{name}")

    def page(self, name, limit, after=None):
        collection = self.collection(name)
        query = collection.order_by("__name__").limit(limit + 1)
        if after:
            query = query.start_after({"__name__": collection.document(after)})
        docs = list(query.stream())
        return [doc.to_dict() for doc in docs[:limit]], docs[limit - 1].id if len(
            docs
        ) > limit else None

    def put_policy(self, policy):
        from google.api_core.exceptions import AlreadyExists

        try:
            self.collection("policies").document(policy.key).create(
                {**vars(policy), "key": policy.key}
            )
        except AlreadyExists as error:
            raise Conflict("That policy version already exists.") from error

    def assign(self, truck, shipment, policy_key, since):
        ref = self.collection("trucks").document(truck)
        policy_ref = self.collection("policies").document(policy_key)

        @self.transactional
        def update(transaction):
            policy = policy_ref.get(transaction=transaction).to_dict()
            old = ref.get(transaction=transaction).to_dict()
            shipment_ref = ref.collection("shipments").document(shipment)
            exists = shipment_ref.get(transaction=transaction).exists
            if not policy:
                raise KeyError("Policy not found.")
            if exists or old and old["active"]:
                raise Conflict("Close the active shipment and use a new shipment ID.")
            state = initial_state(
                truck,
                shipment,
                Policy(**{k: v for k, v in policy.items() if k != "key"}),
                since,
            )
            transaction.set(ref, state)
            transaction.create(shipment_ref, {"started_at": iso(since)})
            return state

        return update(self.db.transaction())

    def close(self, truck):
        ref = self.collection("trucks").document(truck)

        @self.transactional
        def update(transaction):
            state = ref.get(transaction=transaction).to_dict()
            if not state:
                raise KeyError("Truck not found.")
            if state["open_incident"]:
                raise Conflict(
                    "The current incident must recover before closing this shipment."
                )
            state.update(active=False, due_at=None, pending=None)
            transaction.set(ref, state)
            return state

        return update(self.db.transaction())

    def ingest(self, truck, shipment, stamp, value):
        truck_ref = self.collection("trucks").document(truck)
        reading_ref = (
            truck_ref.collection("shipments")
            .document(shipment)
            .collection("readings")
            .document(iso(stamp))
        )

        @self.transactional
        def update(transaction):
            state = truck_ref.get(transaction=transaction).to_dict()
            if not state:
                raise KeyError("Truck not found.")
            if state["shipment_id"] != shipment:
                raise Conflict("Shipment does not match current assignment.")
            existing = reading_ref.get(transaction=transaction).to_dict()
            new, incident, action = apply_reading(state, existing, stamp, value)
            if action != "duplicate":
                transaction.create(
                    reading_ref, {"shipment_id": shipment, "at": iso(stamp), "c": value}
                )
                transaction.set(truck_ref, new)
                if incident:
                    transaction.set(
                        self.collection("incidents").document(incident["id"]), incident
                    )
                    open_doc = self.collection("open").document(incident["id"])
                    if incident["status"] == "open":
                        transaction.set(open_doc, incident)
                    else:
                        transaction.delete(open_doc)
            return new, action

        return update(self.db.transaction())

    def timeline(self, truck, shipment, limit):
        ref = self.collection("trucks").document(truck)
        if not ref.get().exists:
            raise KeyError("Truck not found.")
        samples = ref.collection("shipments").document(shipment).collection("readings")
        return [
            doc.to_dict()
            for doc in reversed(
                list(
                    samples.order_by("at", direction="DESCENDING").limit(limit).stream()
                )
            )
        ]

    def truck(self, truck):
        return self.collection("trucks").document(truck).get().to_dict()

    def recent_alerts(self, limit):
        query = (
            self.collection("incidents")
            .order_by("confirmed_at", direction="DESCENDING")
            .limit(limit)
        )
        return [document.to_dict() for document in query.stream()]

    def due(self, now, limit):
        from google.cloud.firestore_v1.base_query import FieldFilter

        query = (
            self.collection("trucks")
            .where(filter=FieldFilter("due_at", "<", iso(now)))
            .limit(limit)
        )
        return [doc.to_dict() for doc in query.stream()]
