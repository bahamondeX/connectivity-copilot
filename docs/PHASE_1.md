# Phase 1 — deployed and verified (2026-11-16)

Public demo: https://connectivity.oscarbahamonde.com . Machine-readable receipts: [evidence/phase1.json](evidence/README.md).

## Implemented and tested

- Local Git preserves the complete original history, starting from verified ee36f17. `make ci` passes Ruff, formatting, mypy (28 files), and 83 pytest checks. The pre-push hook was executed successfully. No GitHub Actions, static credentials, Git integration or CodeBuild.
- CDK imported the existing three Lambda functions, four roles and single AgentCore runtime without replacing them. Post-import drift check: IN_SYNC, zero drifted resources. The original lake, Glue table, Athena workgroup, API and schedules were referenced. The unrelated `oscar-assistant` stack remained UPDATE_COMPLETE with its original 2026-11-14 update timestamp.
- Separate first-hop and follow-redirect measurements, up to five redirects. Public DNS is checked and the selected address pinned on each hop; only the two authorized hosts and HTTPS/443 are allowed. Tests cover private/metadata/CGNAT/multicast/IPv6, mixed DNS, rebinding across redirects, redirect loops, unauthorized destinations and response size.
- Real observation: portfolio first hop HTTP 302 / status redirect; following the relative `/es` reaches HTTP 200. Voice returns HTTP 200. This is a synthetic HTTP observation, not proof of all application flows. Both kinds are shown separately in the deployed dashboard.
- Iceberg gained nullable `measurement_kind`, `final_url`, `redirect_count`, `transfer_ms` and `schema_version`. Existing rows remain queryable with null new fields; old records are treated as first-hop only at read time. Phase timings sum completed hops in follow mode. Header completion is not wire first-byte or application-only execution time.
- One closed 24-hour SELECT reads all Athena pages. Full-window deterministic aggregates are frozen in an immutable snapshot; the LLM gets those same facts and a bounded sample. `/overview` never pairs different query IDs. New collection displays pending analysis until the 15-minute analysis catches up.
- Tool role can only GetObject under evidence prefixes. Collector writes only its required raw/results/evidence/public prefixes and can delete only Iceberg files under warehouse/measurements. Real forbidden reads under both execution roles returned AccessDenied; simulated forbidden GetObject/PutObject were denied. Temporary verification Lambdas were deleted.
- The final complete `make deploy` exited 0: CI → pinned fresh Linux packages → reviewed change sets → additive migration → CDK deploy → four real observations → AgentCore analysis → versioned KMS backup → both schedules restored ENABLED. The first Scheduler resume issue was fixed and regression-tested; removal of CDK's stateless telemetry marker is the sole removal exception.
- Default AgentCore endpoint is READY on version 6. Artifact hashes and every packaged application source file match the local repository. Repeated builds yielded identical hashes. Nuxt built locally (Node26) and in Vercel (Node22), using npm11.20.0. Deployment dpl_BegafhegfK1LN4ncjsFQDrviTQvE is READY and aliased to the custom domain. Browser verification showed four measurement groups, the closed Athena window and explicit pending state.
- `make backup` creates a complete verified Git bundle plus source-only ZIP in a private, versioned SSE-KMS bucket. A specified S3 version was downloaded, SHA256 verified, cloned to an isolated directory and passed git fsck. Backup receipt includes object versions; raw customer data is not included.

## Final evidence

Complete deployment verification at 17:44 UTC used Athena query `5ee00378-a9f0-459c-9a49-6015768d2973` for both deterministic and AgentCore analysis: 158 samples. Ingestion MERGE: `53462bdc-17e8-4c61-b575-f2e2ed835ad2`. Subsequent scheduled windows will naturally have other IDs. See the JSON receipt for the separately timed live check, exact windows, bytes scanned, model facts and hashes. This remains a small continuous dataset, not a Big Data benchmark.

## Cost and limits

- Core target/rough estimate: US$10–30/month at the two-host 5-minute / model 15-minute cadence, including the backup key. No attributable actual invoice amount was obtained; neither zero spend nor a hard spending cap is claimed.
- Incremental fixed component: one backup KMS key starts at US$1/month, prorated hourly, plus requests; rotation can add charges later. [Official KMS pricing](https://aws.amazon.com/kms/pricing/).
- 30-day cadence: 8,640 collector batches × four observations = 34,560 observations; 2,880 analyses reuse evidence instead of querying again. Collector runs MERGE + SELECT, about 17,280 Athena queries/month before retries/manual use. At the 10MB minimum and US$5/TB reference, roughly US$0.86/month for those query minimums; actual larger scans and other service costs add to this estimate. [Official Athena pricing](https://aws.amazon.com/athena/pricing/).
- OpenSearch, backfill and CodeBuild were not enabled. Their trial budgets are not consumed by this phase. No invented administrator/alarm/abuse email; notification delivery is pending a real destination. Configure budget alerts and costly-component switches before enabling the trials.
- Raw/aggregate tenant retention and account deletion are future phases. Source backups use 90-day current / 30-day noncurrent retention; do not apply object expiration directly to live Iceberg files.

## Pending

The inspected model prose still called bounded examples “partial evidence” despite complete window aggregates and described first-hop transport results as successful; these wording defects are recorded, not treated as verified application availability. Phase 3 must enforce structured claims and semantic/numeric validation.

Phase 2 authentication, host verification, tenant isolation, quotas and dynamic dispatch; Phase 2B real proxy contract/integration; Phase 3 structured numeric verifier; later anomaly baselines, MCP, OpenSearch and volume. The proxy repository was not modified. The public Phase 1 cached demo is not a production multiuser security boundary. The local legacy SQLite API/CLI remains available for replay; the Phase 1 frontend uses the deployed `/overview` contract, not the old local API.

GitHub push remains a manual follow-up; local commits and S3 bundles are authoritative. Stop after Hito A before spending on Hito B as instructed.

## Resumen de cinco líneas

1. Implementado: redirecciones separadas, fases en Iceberg, evidencia compartida, IAM acotado, CDK y respaldo KMS.
2. Probado: 83 tests, Ruff/mypy/hook, flujo AWS real, denegaciones IAM, restauración Git y dashboard HTTPS.
3. Evidencia: consulta 5ee00378… compartida, 158 muestras; AgentCore DEFAULT versión 6 READY; schedules ENABLED.
4. Pendiente: seguridad multiusuario y resto del Hito A; OpenSearch/backfill apagados; push GitHub manual.
5. Costo real atribuible: no determinado; estimado núcleo US$10–30/mes, nueva clave KMS US$1/mes más uso.
