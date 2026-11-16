# Validation performed in the development workspace

- Python 3.12; 17 pytest tests passed.
- Nuxt 3.21.11 production build passed (Node 24.22.1).
- Replay insertion: first run 8 rows, repeat 0 rows, total remains 8.
- Parquet export: 8 rows, 4,830 bytes, zstd, UTC timestamp schema verified.
- Read-only RIPEstat query returned status=ok for 193.0.0.0/21 at
  2026-11-16T04:57:59.636736+00:00. This is public routing context, unrelated to the fixture target.
  Capture stored locally in ignored data/public/ripe-prefix.json; no customer data committed.
- No production target was probed. HTTP probe tested with controlled mocks; no live probe verified.
- No AWS resources created, no Bedrock calls, no GitHub Actions.
- Terraform CLI and Docker are unavailable here; Terraform provider validation, container build
  and deployed Lambda/AgentCore contract testing remain pending.

Tests cover URL allowlist and credential/port/query restrictions, private/mixed DNS rejection,
IP pinning without redirect/TLS bypass, timeout outcomes, idempotency, Parquet schema/counts,
replay/live separation, stale evidence, API bounds, fixed Athena query bounds, stable S3 raw keys,
bounded OpenSearch lexical search and LangChain tool input limits.
- Integrated HTTP smoke check passed with API + production Nuxt SSR in the same isolated
  network environment: 8 replay samples, stale labels and independent real RIPE context rendered.
  Long-running commands have isolated networks here; the test launched both servers together
  and stopped them afterward. No browser interaction/accessibility audit has been performed.

## Timing correction
- 21 tests passed after adding end_to_end_ms; Nuxt production build passed.
- Controlled clock: 25 ms DNS + 200 ms curl + 25 ms process overhead yields
  total_ms=200 and end_to_end_ms=250. Covered HTTP 200 and 503.
- Timeout keeps completed durations null; old rows remain null for the new metric.
- Parquet round-trip verifies nullable new field; diagnosis reports its sample count.
- No production probe or cloud operation was executed.
