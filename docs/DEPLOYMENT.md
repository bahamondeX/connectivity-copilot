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
