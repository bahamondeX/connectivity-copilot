> Historical pre-deployment plan: the later deployment bundle reports active 5-minute collection and 15-minute analysis. See docs/DEPLOYMENT.md for the source synchronization record. The seven-day expiry proposed below was not implemented. CORS input remains a reusable exact-origin configuration.

# Existing-resource configuration

`cors.json` is declarative AWS CLI input for the existing project HTTP API, not a new API resource. Preserve both exact origins when importing the API into full IaC. Apply only after checking current API configuration:

```sh
aws apigatewayv2 get-api --region us-east-1 --api-id vlmj7ea8uh
aws apigatewayv2 update-api --region us-east-1 --cli-input-json file://infra/operations/cors.json
```

This configuration has not been applied in this revision: independent GET/OPTIONS checks already confirmed both origins. Do not use the old foundation Terraform to recreate live resources.

Before enabling periodic collection:
1. Restore AWS connector authentication and list AgentCore runtime endpoints; a prior endpoint creation has uncertain outcome. Do not blindly create another.
2. Package `copilot/agent_evidence.py` with the updated agent ZIP (Python 3.12 ARM64 dependencies), update the existing runtime and verify a real model response referencing its Athena query ID.
3. Configure a dedicated Scheduler role limited to the collector ARN. Start with rate(15 minutes), stable input `{"id":"<aws.scheduler.execution-id>","time":"<aws.scheduler.scheduled-time>"}`, two delivery retries and a one-hour event age limit. Give the demo an explicit seven-day end date.
4. Configure a delivery DLQ plus Lambda asynchronous failure handling separately: Scheduler delivery success does not mean the collector succeeded. Preserve collector reserved concurrency 1.
5. Add Lambda Errors/Throttles and missing successful-invocation alarms, SQS oldest-message alarms, and a CloudWatch dashboard. Notifications need an actual configured destination; alarms alone are not notifications.
6. Verify two scheduled batches, Iceberg IDs without duplicates, source timestamps, measured query scans and fresh dashboard evidence. Inspect IAM policy scope before activation.

No schedule, alarm or other cloud mutation was performed by this revision because the connector failed before returning read results.
