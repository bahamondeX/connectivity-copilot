# Current architecture — Phase 1

See [README](../README.md) for the deployed diagram and [Phase 1 evidence](PHASE_1.md) for verification.

EventBridge runs a single reserved-concurrency Lambda every five minutes. For each of the two authorized hosts it records independent first-hop and follow-redirect HTTPS measurements. DNS answers must be public and approved; the actual connection is pinned to a validated address. Every redirect is revalidated; no external third-party target, query, credential, cookie or response body is retained. Transfer timing starts after response headers; it is not backend-only processing.

The collector stores an idempotent raw batch in S3, MERGEs deterministic row IDs into the existing Iceberg v2 table through Athena/Glue, then runs one paginated closed-window SELECT. Nullable additive fields preserve historical rows. All window rows supply deterministic aggregates; the model gets the same facts with a bounded selection of raw observations. A 50,000-row safety limit fails rather than publishing partial aggregates; future scale requires aggregate marts.

Immutable snapshots live under evidence/snapshots/query-id.json. The read-only tool only reads these snapshots. AgentCore/LangGraph invokes Bedrock Nova Lite on a 15-minute schedule and returns the same query/window provenance. FastAPI `/overview` joins cached facts to an analysis only when their IDs match. The Nuxt dashboard separates measurement kinds and displays pending when the new evidence has not yet been analyzed. Public refresh never invokes a probe or model.

CDK manages imported functions/roles/runtime, plus isolated backup/KMS/overview resources. Existing lake/catalog/workgroup/schedules/API remain referenced and are never recreated. Temporary caller credentials perform deploys; there are no persistent administrator deployment roles or GitHub dependencies. Source backups are distinct from raw/data retention. See RUNBOOK for pause, rollback and restore.

Not yet implemented: tenant identity/filtering, Cognito, arbitrary user hosts, ownership proof, quotas, structured LLM numeric verification, anomaly baselines, OpenSearch/MCP, proxy contract, multiregion public ingestion and large backfill. A region does not represent a country; HTTP timings do not establish BGP, jitter, packet loss, application correctness or cause. No user-flow, scanner or remediation claim.

Legacy local CLI/SQLite/Parquet code remains for labeled replay; its REST contract predates the cloud overview. Historical Terraform and pre-Phase-1 deploy helpers are not the active deployment path. Historical source manifests describe their dated inputs, not the current application.
