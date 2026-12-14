# Design notes

| Decision | Why | Cost |
|---|---|---|
| Collector writes each batch to disk before sending | Survives outages and restarts | Disk writes; oldest data is dropped after 5000 batches |
| API only authenticates, validates and enqueues | Slow storage or detection does not block devices | Data appears after a short delay |
| Redis Streams rather than Kafka | One small service is enough at this scale | One node; durability limited by AOF sync |
| At-least-once delivery, primary key (device, time) | A retry or redelivery cannot duplicate samples | A lost HTTP response still causes a resend |
| 429 when the backlog is full | Memory stays bounded and devices keep their own data | Check and add are not atomic, so the limit is soft |
| Dead-letter stream after 5 failed deliveries | A bad message cannot retry forever | Needs someone to watch the counter |
| Partial unique index on open incidents | Concurrent workers cannot open duplicates | |
| Rule-based detectors with a robust z-score | Explainable and testable | Thresholds are tuned by hand |
| LLM gets three read-only tools scoped to one incident | Limits what injected text in process names can do | It cannot ask wider questions |
| Daily model budget with a rule fallback | Bounded cost, works without a key | Fallback explanations are simple |

## Known limits
- Detector scores come from synthetic scenarios written alongside the detectors. They show the code
  behaves as designed, not how well it does on real machines.
- The LLM path is tested with a scripted model. Its real accuracy has not been measured.
- Each ingest request looks the device token up in Postgres. A short cache would cut latency.
- Rollups recompute the last day every minute. This will not scale to many devices.
- One shared admin key and one viewer key; there are no user accounts.
- A crash right after an incident commits skips its automatic investigation.

## Next steps
1. Run the collector on Windows for a week and record false alerts.
2. Score the AI investigator against the injected faults and compare it with the rules.
3. Replace the rollup job with TimescaleDB continuous aggregates.
