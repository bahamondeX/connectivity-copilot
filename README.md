![Connectivity Copilot · Observabilidad con evidencia](docs/assets/connectivity-cover.svg)

# Connectivity Copilot

[English](README.en.md) · [Abrir Connectivity](https://connectivity.oscarbahamonde.com) · [Ficha ES](docs/Connectivity-Copilot-ES.pdf) · [Brief EN](docs/Connectivity-Copilot-EN.pdf)

Connectivity Copilot organiza observaciones sintéticas de una URL HTTPS para ayudarte a investigar un síntoma sin confundir una señal parcial con una causa confirmada. El espacio privado agrupa mediciones y evidencia por cuenta, y sus informes asistidos por IA remiten a la evidencia cuando está disponible.

### Qué puedes evaluar

- **Ruta HTTPS.** Compara observaciones de sondas y revisa su alcance, ventana y origen. Una redirección de primer salto no prueba el destino ni un flujo de usuario.
- **Evidencia de navegador.** Lighthouse describe una corrida de laboratorio cuando está disponible, no experiencia de usuarios reales.
- **Diagnóstico con trazabilidad.** La arquitectura asocia los informes con la consulta de origen. Sin evidencia de servidor no se atribuye un problema al servidor.

**Disponible:** aplicación en producción y espacio privado. **En validación:** nueva navegación del panel de diagnóstico y aceptación de todas las vistas con una sesión real. Las capturas de candidatos no acreditan funcionalidad publicada. La telemetría continua del proxy no es parte del canary histórico publicado.

### Cómo funciona

```mermaid
flowchart LR
  H[Dominio autorizado] --> P[Sondas HTTPS]
  P --> S[S3 y tablas Iceberg]
  S --> A[Athena: evidencia por cuenta]
  A --> W[Panel privado Nuxt]
  A --> G[LangGraph y Bedrock en AgentCore]
  G --> W
```

El acceso requiere autenticación, y el alcance de la medición depende de la verificación de propiedad. No es un escáner de vulnerabilidades y no aplica cambios automáticos.

### Ingeniería y operación

- [Arquitectura](docs/ARCHITECTURE.md) · [Runbook](docs/RUNBOOK.md) · [Decisiones y límites](docs/DECISIONS.md)
- [Canary y registro del release](docs/PRODUCTION_CANARY_UI_RELEASE.md) · [Auditoría](docs/AUDIT.md) · [Política de evidencias privadas](docs/evidence/README.md)
- [Referencia de desarrollo y publicación](docs/DEVELOPMENT.md)

El código fuente de este repositorio es privado. La aplicación y la ficha se pueden compartir por separado.
