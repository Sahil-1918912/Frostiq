# FrostIQ V2 | Event-driven cold-chain monitoring

**Status:** Proposed production architecture. The deployed console is the seed-replay workflow described in [the implementation guide](IMPLEMENTATION.md). Capacity and cost figures below are sizing assumptions or test targets.

[Architecture diagram](architecture.svg) · [PlantUML source](architecture.puml)

## 1. What V2 must do

- Register up to 10,000 trucks and evaluate only trucks with active shipments that produce readings, plus freshness checks that are actually due.
- Select a deterministic temperature policy for the cargo and shipment. Apply the same rules engine to every policy.
- Show the dispatcher a fast, paginated list of open incidents. Notify only when a heat or cold excursion becomes a confirmed open incident. Pending, stale-only, and resolved states remain visible where relevant in the console.
- Absorb simultaneous arrivals with a queue, preserve correctness through duplicate deliveries and downtime, and explain each incident with the exact policy and evidence used.

## 2. GCP deployment and data flow

| Stage | GCP components | Work performed |
|---|---|---|
| **Ingest** | Authenticated Cloud Run API → Pub/Sub telemetry topic | Verify device identity and its active shipment assignment. Validate the reading, normalize event time to UTC, and publish with an ordering key of tenant + truck. Rate-limit devices and accept only after Pub/Sub acknowledges publication. |
| **Detect** | Authenticated Pub/Sub push → Cloud Run detector → Firestore | Read one active truck/shipment state document and its effective policy. Apply the rules to the next sample and update state transactionally. Commit incident state, its open-list projection, and an outbox entry together on an alert transition. Acknowledge only after commit. |
| **Detect silence** | Cloud Scheduler → Cloud Run due-check endpoint | Query a sharded index of **active, due** states. Check only those states, with a bounded page size. A new reading updates its due time. Inactive trips and trucks already marked stale are excluded. |
| **Notify** | Firestore outbox → Eventarc → Cloud Run notification handler | On an open event, look up the incident and send one open-only notification using a stable delivery key. A scheduled reconciliation query looks for pending outbox entries missed by the trigger. |
| **Serve** | Cloud Run console/API → Firestore open-incident index | Give the dispatcher the open queue, incident detail, and evidence timeline. Optionally add a short-lived hot cache after measuring traffic. Ask FrostIQ can navigate and explain this same evidence. |
| **Archive and recover** | Cloud Storage archive, Pub/Sub dead-letter topic, Cloud Logging and Monitoring | Archive source telemetry separately from the detector using a fan-out subscription. Monitor age, failures and lag. Quarantine late or invalid records as appropriate and reconcile affected trucks. |

The archive and optional cache are outside the alerting decision path. Archive retention, storage format, and delivery lag can be tuned independently. [Pub/Sub Cloud Storage subscriptions](https://docs.cloud.google.com/pubsub/docs/cloudstorage) [Cloud Run event triggers](https://docs.cloud.google.com/run/docs/function-triggers) · [Firestore event delivery to Cloud Run](https://docs.cloud.google.com/eventarc/standard/docs/run/route-trigger-cloud-firestore)

## 3. Dynamic policies for different cargo

Use an approved, versioned shipment policy. A sensor stream can reveal an unusual change, while the cargo specification determines what constitutes a breach.

| Policy field | Purpose |
|---|---|
| Tenant, policy ID, version, effective UTC time | Identifies the exact rule set and prevents changes from silently rewriting earlier decisions. |
| Lower and upper Celsius limits | Enables cold and/or warm breach detection. Limits are inclusive in range by default. Above the upper limit or below the lower limit is out of range. |
| Breach duration by direction | Defines how long qualifying observations must persist before a heat or cold incident opens. |
| Expected cadence and maximum evidence gap | Defines a telemetry interruption and the longest gap allowed within a pending sequence. |
| Recovery rule | Defaults to an observed in-range sample. Policies may require a shorter recovery band or a configured recovery dwell if field data warrants it. |
| Shipment assignment and effective period | Associates a truck or monitored compartment with the approved policy during transport. |

**Demo policy:** the deployed seed replay uses an upper limit of 8°C, a 10-minute confirmation, and a gap strictly greater than 8 minutes. These are demo assumptions. No universal cargo limits are inferred or assigned.

**Selection and transitions**

1. An authorized operator or shipment integration assigns a validated policy before dispatch. The worker resolves the assignment effective at the reading's event time. Multiple compartments use separate monitored keys only where separate sensors identify them. Mixed cargo requires an approved combined range or separate monitoring. An incompatible or missing assignment becomes a data-quality item, with no invented temperature verdict.
2. Policy versions are immutable. An effective version change resets an unconfirmed sequence to avoid mixing evidence under different thresholds. An already-open incident keeps its policy version for recovery until it closes or an authorized operator records an explicit disposition. A version change by itself is not a recovery observation. The new version is used for subsequent incidents after that disposition or recovery.
3. Keep thermal state and telemetry freshness separate. For example, a stale truck can retain an open warm incident. A missing sensor report cannot confirm overheating or show recovery.
4. The rule engine receives a typed policy and calibrated sensor values. Gemini can interpret dashboard queries and explain committed evidence, but cannot publish or edit policy. Any future anomaly baseline produces a separately labeled finding.

## 4. How processing scales with activity

**The truck registry is not a work queue.** Activating a shipment enrolls a monitoring state and its first freshness deadline. Each accepted reading triggers work for its truck. Ending the trip removes it from due checks. Preserve open incident history and require an explicit operational disposition for an unresolved incident at closeout. The system does not infer thermal recovery from a trip ending.

- **100 reporting trucks:** at one sample every five minutes, the average is about **0.33 telemetry events/s**. Run only those event-driven evaluations and any due checks for active assignments. Shared services still have platform, storage, logging, and scheduler costs.
- **10,000 reporting trucks:** the same cadence yields **33.3 events/s on average**. If all 10,000 report at once, Pub/Sub buffers the burst. A one-minute drain target would require **at least about 167 successful evaluations/s** without new traffic, or **about 200/s** if 33.3 new events/s continue. These are arithmetic sizing targets, not measured capacity.
- **Cloud Run workers:** use request-driven scaling with minimum instances set to zero initially. Pick concurrency and max instances by load test so Firestore and the downstream provider stay within capacity. During a peak, backlog age is the primary signal. Increase drain capacity or smooth device schedules with jitter if needed.
- **Per-truck parallelism:** Pub/Sub ordered push allows one outstanding message per ordering key, so different trucks can run concurrently. Queue order reflects publish order. Validate event time in the worker. For V2, events older than the committed event-time cursor go to reconciliation rather than rewinding state or issuing retroactive pages. Move to a pull-based consumer or explicit reorder buffer if field evidence warrants tighter late-data handling.
- **Silence detection:** indexed due checks work only on active states whose deadline has passed. These checks are necessary even when no reading arrives. They are not a recurring full-fleet scan. With minute-level scheduling, freshness appears on the next scheduler tick and may be delayed by backlog. Recheck due time and shipment revision inside the transaction to avoid marking a truck stale when a new reading arrived.
- **Firestore access:** distribute truck state across distinct document keys. Shard the due index by a stable hash and avoid unnecessary sequential timestamp indexes, especially for raw telemetry. Store raw history outside the operational state collection, and load-test transaction latency, index write behavior, and contention before choosing limits.

[Pub/Sub ordered delivery](https://docs.cloud.google.com/pubsub/docs/ordering) · [Cloud Run autoscaling](https://docs.cloud.google.com/run/docs/about-instance-autoscaling) · [Firestore best practices](https://docs.cloud.google.com/firestore/native/docs/best-practices)

## 5. Open-incident read model and cache

**Firestore is authoritative.** Commit the incident and its open-list projection in the same transaction. Key the projection by tenant and incident ID. Keep fields needed for a console row: truck, shipment, severity, freshness, confirmation time, and evidence reference. Use a tenant-scoped index and stable pagination. Update rows only when their displayed information changes, and remove the projection on observed recovery or an explicit authorized disposition. Historical incident records remain available.

**Add cache only where it saves work.** Begin with the indexed projection and short-lived, bounded in-memory caching for repeated console reads if load testing shows a benefit. Cache projected incident details by tenant and incident ID, gated by authorization, and cache open-list pages by tenant, filter, and cursor with a short lifetime. Treat cache misses or errors as a Firestore read. If immediate close visibility is required, read the authoritative open list on demand without caching it.

**Shared cache option:** add Memorystore only if multiple service instances generate enough duplicate reads to justify its provisioned cost. Invalidate or update tenant-scoped cache keys on committed incident changes. Use revision checks and a short TTL as a safety net against delayed invalidation. Keep alert eligibility, incident state, and notification delivery independent of cache contents. Target a short, measured staleness budget and show an as-of timestamp on cached views.

## 6. Open-only notifications and idempotency

| Event | Durable result | Page the dispatcher? |
|---|---|---|
| First above/below-limit sample or an unconfirmed pending sequence | Update the affected truck's active state. | No. |
| First confirmed transition into open incident | Atomically write incident, open projection, and one outbox event. | Yes, once per incident and channel. |
| Another violating sample or a stale flag on an open incident | Update evidence or the display projection as needed. | No. |
| Stale telemetry with no confirmed incident | Surface a telemetry attention item. | No temperature page. |
| Observed recovery or explicit disposition | Remove from the open list and keep history. | No opening notification. |

Use device-assigned stable event IDs and a deduplication window covering the configured redelivery period, alongside an event-time guard. Reuse an incident ID derived from the monitored key, shipment, breach direction, policy version, and episode start. In a single Firestore transaction, check the event/state version and conditionally create the incident and outbox entry. A worker retry after commit then completes without opening another incident.

The notification handler checks that the incident is still open immediately before sending. If it already closed, mark the pending notification skipped. There is a race if the incident closes after a send is accepted, so messages carry their confirmation time and link to current status. Use an atomic delivery claim plus a stable incident/channel key and an idempotent provider where possible. If the provider cannot deduplicate a send accepted just before a crash, delivery is at-least-once and duplicates remain possible. Keep failed deliveries and recovery paths visible.

## 7. Security, operations, and proof of capacity

- Authenticate devices and bind identities to tenant, truck, and active assignment. Require IAM-authenticated service calls and separate service accounts for ingest, detector, console, and notification. Apply operator authorization to Firestore-backed reads. Cloud Storage archives are private with access scoped to job roles and organization retention rules.
- Track accepted events, hot-key skew, oldest unacknowledged message age, ingest-to-decision latency, retry counts, dead-letter volume, outbox age, and notification latency. Correlate by event and incident ID. Keep raw telemetry and credentials out of routine logs.
- Retry transient work through Pub/Sub. Let permanent malformed events enter quarantine and protect state against replay duplicates. A poison message or dead-letter event marks that truck's coverage for reconciliation; it does not block all other trucks.
- Test with **10,000 registered / 100 active**, **all 10,000 sending in one burst**, and **all idle**. Check that no detector evaluations run for inactive trucks. Count due-check reads separately. Measure cache hit rate and freshness only if the cache is enabled.
- Inject duplicate and late events, concurrent freshness checks, policy changes mid-episode, a worker crash after transaction commit, notifier downtime, and cache eviction. Verify that the open queue comes back from durable state and that repeat readings never create another page.
- Start implementation with Pub/Sub, Cloud Run detection, the Firestore projection/outbox, and the active due index. Prove correctness and benchmark those components before adding a shared cache or choosing a higher-throughput subscriber.

**Panel summary:** We scale by readings and due checks, not by the number of registered trucks. Each active reading evaluates one truck against its assigned cargo policy. Firestore keeps the authoritative incident and open queue. The cache makes repeated console views faster, while one durable open transition drives notifications.
