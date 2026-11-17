# Current status

See [verified release](PRODUCTION_CANARY_UI_RELEASE.md) for the latest deployment
and [private receipt policy](evidence/README.md) for excluded operational evidence.

The production landing and Cognito registration entrypoints are deployed at
https://connectivity.oscarbahamonde.com. Anonymous login/signup/Google redirects
and private-route denial have been verified. Fresh email confirmation and full
Google exchange remain untested; the existing Google test audience is unchanged.

The synthetic proxy canary passed all three query phases and exact evidence
comparison. Independent observation and final readback confirmed inactivity.
Shared proxy functions and schedules remain disabled. This does not claim
continuous ingestion, production throughput, OpenSearch or large-scale backfill.

Historical phase reports below this directory describe their own observation
times and may contain superseded blockers. GitHub publication excludes private
receipts and local-only history. No GitHub Actions are used.
