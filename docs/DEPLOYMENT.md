# AWS deployment evidence — 2026-11-16

Region: us-east-1. Project resources are isolated from existing applications.

## Verified live
- Private encrypted S3 bucket: connectivity-copilot-414135856271-us-east-1.
- Glue database connectivity_copilot; genuine Iceberg measurements table with day(observed_at) partitioning and Parquet data.
- Athena engine 3 workgroup connectivity-copilot, 100 MB query scan cap.
- Lambda collector, read-only evidence tool, cached FastAPI API. Reserved concurrency 1/3/3 and log retention 14 days.
- API: https://vlmj7ea8uh.execute-api.us-east-1.amazonaws.com/health
- One manual collection against explicitly authorized public homepages. No redirect following, private addresses, credentials, query strings, body persistence or port scanning.
- oscarbahamonde.com: HTTP 302; voz.oscarbahamonde.com: HTTP 200. Observations around 06:48 UTC. Single AWS vantage, not country-level or user experience measurements.
- Iceberg DDL query 5ea4bcd2-dadb-4de2-8cbc-b0e31117143a; MERGE ce9a59a1-67e9-4ee3-9992-b5b53d30dadf; SELECT 0aaf3bc3-fb50-4b03-970e-104ce4266d59.

## Deployed but incomplete
AgentCore runtime connectivity_copilot-335t2IFSMl was READY. Code uses LangGraph, LangChain Bedrock Converse and an evidence Lambda. A model answer has NOT been verified. Runtime endpoint creation outcome is uncertain after connector runtime interruption; inspect before retrying.

No EventBridge schedule is active. No OpenSearch resource exists. Current evidence contains TWO real rows, not a Big Data benchmark. No multi-region, RIPE routing correlation or Globalping measurements have been integrated into this cloud pipeline.

## Domain blocker
Authoritative DNS is ns1.nameslink.com / ns2.nameslink.com, outside the accessible AWS/Vercel DNS accounts. Vercel project connectivity-copilot was created. The requested connectivity.oscarbahamonde.com domain is unverified. Vercel requested TXT _vercel.oscarbahamonde.com = vc-domain-verify=connectivity.oscarbahamonde.com,77aaf8866988bb5d15dd. Obtain the current routing target from Vercel before editing DNS. Do not modify the existing root or voz records.

## Code and deployment reproducibility
Actual deployed handlers live in deploy/: cloud_runtime.py, api_runtime.py, agent_runtime.py. The existing infra/main.tf is an unused partial foundation, not a complete record of deployed resources. Lambda ZIP uses Python 3.12 x86_64 dependencies; AgentCore ZIP uses Python 3.12 aarch64 dependencies. Resources were created through the AWS connector, not Terraform. Do not apply Terraform blindly over them.

## Operations still required
Verify AgentCore endpoint/invocation, narrow tool S3 write policy to Athena results only, add lifecycle retention, idempotent EventBridge scheduling plus failure queue and alarms, and publish measured costs. Stop duplicate writes by retaining stable event IDs. No GitHub Actions.

Pricing has not yet been verified; do not interpret this deployment as a cost quotation. There is no continuously provisioned OpenSearch cluster. AgentCore invocation, Lambda, Athena scanning, S3 storage/requests, logs and API Gateway remain billable usage. Avoid enabling high-frequency collection before measuring actual execution and query scan sizes.

## Final publication verification
Vercel deployment dpl_7jPBvXHwTLTUH3j13gKSViEtgExB is READY, built from GitHub commit 6f8027ec7698750a8728db4d0b7c3c3b385cd2a5. https://connectivity-copilot.vercel.app returned HTTP 200 and rendered the actual voz target, stale evidence label and pending AgentCore notice. API health and measurements returned HTTP 200. These are HTTP/content checks, not a visual browser audit.

Vercel recommends CNAME connectivity -> 468635ba06c1de69.vercel-dns-017.com. in the existing oscarbahamonde.com DNS zone, alongside the TXT verification above. The custom domain remains unconfigured.

An attempted SSO protection change was denied by automatic review; it was not executed or bypassed. Existing project protection remains unchanged. Despite the configured protection, an unauthenticated HTTP fetch of the production alias returned the application at verification time.

AWS read calls repeatedly returned "Authentication for AWS Core was requested and accepted. Retry this tool call now." after retries. This prevents further reliable cloud verification. The uncertain AgentCore endpoint operation must be inspected before retrying.

## Illustrative cost calculation, not current billing
For a future 15-minute cadence over 30 days: 2,880 collector runs. Assuming 512 MB and 30 seconds/run, Lambda compute is approximately USD 0.72 before free tier, using USD 0.0000166667/GB-second. Two Athena queries/run at 10 MB billed minimum cost about USD 0.288; at 100 MB/query approximately USD 2.88. Calculated with Python, with decimal MB/TB for the illustrative scan calculation.

Sources checked: https://aws.amazon.com/lambda/pricing/ and https://aws.amazon.com/athena/pricing/ (USD 5/TB scanned). These figures exclude request charges, S3, Glue catalog, CloudWatch, API Gateway, transfer, Vercel, AgentCore and model tokens. They are partial component estimates, not a total quote. Actual durations/scanned bytes, retention and usage must be measured. No schedule is active and no monthly bill has been retrieved.

## Follow-up: model evidence correction
The agent no longer slices serialized JSON at 45,000 characters. It retains query ID, time window, query limit, source truncation flag and explicit received/included/omitted counts. Summaries cover every returned row, while individual records are selected newest-first within a valid JSON budget. Summaries do not imply complete window coverage when Athena's 500-row limit is reached. Oversized metadata fails closed. The API response includes the same coverage fields.

28 tests pass, including 500-row evidence exceeding the context limit, exact summary calculations, provenance preservation, empty data and metadata-budget failure. This fix is source-only until the existing AgentCore runtime is repackaged and updated; include copilot/agent_evidence.py in that ZIP. No cloud data was changed.

A renewed AWS STS/GetCallerIdentity and ListAgentRuntimeEndpoints read attempt ended in tool runtime replacement without results. No creation was repeated and no new schedule was enabled. SSO remained untouched. Exact CORS origins and the guarded operational continuation are recorded under infra/operations.
