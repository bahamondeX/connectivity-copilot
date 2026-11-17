# Validation — Phase 1, 2026-11-16

The current results supersede earlier local-only validation notes. See [PHASE_1.md](PHASE_1.md) and [exact receipts](evidence/README.md).

- make ci: Ruff and format passed; mypy passed across 28 source files; 83 pytest tests passed.
- Actual pre-push pre-commit invocation passed. Hooks are bypassable convenience checks; deployment independently gates on CI.
- Nuxt production build passed locally and on Vercel; public custom-domain browser rendering verified separate first-hop/follow groups and closed-window Athena identity.
- CloudFormation IMPORT adopted eight existing resources; drift IN_SYNC, zero drifted. Full make deploy exited 0 after tested Scheduler and telemetry-marker fixes. Both schedules enabled afterwards.
- Live collection added four rows, Athena MERGE succeeded, AgentCore DEFAULT6 READY analyzed the same read query/window with 158 rows in the final deployment verification. Exact numbers are point-in-time, not current totals.
- IAM forbidden reads actually returned AccessDenied under tool and collector roles; forbidden GetObject/PutObject simulated as denied. Temporary test functions were deleted. No forbidden writes were attempted.
- Every packaged application source file and artifact hash matched local source. Repeated builds produced the same ZIP hashes.
- Versioned SSE-KMS source bundle downloaded, SHA256 checked, cloned in an isolated generated directory and passed git fsck. This tests source recovery, not restoration of customer lake data.

No claim of multiuser isolation, numeric LLM verifier, active pentest, broad availability, large-volume throughput or actual attributed billing is made. Those checks belong to later authorized phases. The proxy repository was untouched.
