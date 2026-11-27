![Connectivity Copilot · Evidence-first observability](docs/assets/connectivity-cover.svg)

# Connectivity Copilot

[Español](README.md) · [Open Connectivity](https://connectivity.oscarbahamonde.com) · [English brief](docs/Connectivity-Copilot-EN.pdf) · [Ficha ES](docs/Connectivity-Copilot-ES.pdf)

Connectivity Copilot organizes synthetic observations of an HTTPS URL to help investigate symptoms without treating partial signals as confirmed causes. A private workspace groups measurements and evidence by account, and AI-assisted reports refer back to the evidence when available.

### What you can investigate

- **HTTPS path.** Compare probe observations and review their scope, time window and vantage point. A first-hop redirect does not establish that its target or a user journey worked.
- **Browser evidence.** Lighthouse describes a lab run when available, not real-user experience.
- **Traceable diagnosis.** The architecture links reports to their source query. Without server evidence, it does not attribute a problem to the server.

**Available:** production application and private workspace. **In validation:** redesigned diagnostic navigation and acceptance of every view with a live session. Candidate screenshots are not evidence of production functionality. Continuous proxy telemetry is not part of the historical published canary.

### How it works

```mermaid
flowchart LR
  H[Authorized domain] --> P[HTTPS probes]
  P --> S[S3 and Iceberg tables]
  S --> A[Athena: account-scoped evidence]
  A --> W[Private Nuxt dashboard]
  A --> G[LangGraph and Bedrock on AgentCore]
  G --> W
```

Workspace access requires authentication, and measurement scope depends on ownership verification. Connectivity is not a vulnerability scanner and does not make automated changes.

### Engineering and operations

- [Architecture](docs/ARCHITECTURE.md) · [Runbook](docs/RUNBOOK.md) · [Decisions and limits](docs/DECISIONS.md)
- [Canary and release record](docs/PRODUCTION_CANARY_UI_RELEASE.md) · [Audit](docs/AUDIT.md) · [Private evidence policy](docs/evidence/README.md)
- [Development and publication reference](docs/DEVELOPMENT.md)

This source repository is private. The application and the brief can be shared separately.
