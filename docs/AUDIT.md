# Connectivity Copilot — Fase 0: auditoría y plan sujeto a aprobación

Fecha: 16 de noviembre de 2026. Evidencia principal capturada entre 14:28 y 14:37 UTC.
Repositorio auditado: `bahamondeX/connectivity-copilot`, `main` en
[`ee36f1756d0150912e1c8357132adcc2bdd98927`](https://github.com/bahamondeX/connectivity-copilot/commit/ee36f1756d0150912e1c8357132adcc2bdd98927).
Especificación leída completa: Library `libfile_fde3_f-a48b4a0e46bc8191861ee1ff3ae9b2f1_933d7d7691588191949981b105876f26`, 139 líneas.

**Resultado:** existe una demo real y funcional, de un solo propietario y dos objetivos fijos. No es todavía una plataforma multiusuario ni una demostración de Big Data. La sincronización pendiente con GitHub ya fue resuelta; esa premisa de la especificación está desactualizada. Antes de aceptar hosts de otros usuarios hacen falta autenticación, autorización, aislamiento y controles de abuso aplicados en el servidor y los workers.

**Alcance de esta fase:** consultas de lectura a GitHub, AWS, S3 y resultados públicos ya calculados; inspección del dashboard; ejecución local de los tests existentes con mocks. No se editaron fuentes de la aplicación, no se desplegó, no se invocaron colectores, modelos ni escáneres, no se iniciaron consultas Athena y no se cambiaron recursos AWS. Los cron jobs ya existentes continuaron operando. El único entregable nuevo es este documento; las copias de referencia y resultados temporales son material de inspección.

## 1. Convenciones y alcance probatorio

- **CONFIRMADO:** código o lectura actual respalda la afirmación, con el alcance indicado.
- **REFUTADO:** evidencia actual contradice la afirmación; no significa que nunca haya sido cierta.
- **NO APLICA:** el componente o superficie no existe en el flujo actual.
- **NO COMPROBADO:** no se obtuvo evidencia suficiente; no se sustituye por una suposición.

Los conteos siguientes pertenecen a una captura, no son constantes del producto. No se hicieron pruebas de carga, penetración, envío de email ni aislamiento contra producción. No se leyó ningún valor de secreto. Las cabeceras HTTP se inspeccionaron con verificación TLS habilitada. Un fallo inicial del almacén de certificados de Python local se resolvió usando curl con su almacén válido; no se deshabilitó TLS.

## 2. Repositorio y stack real

El árbol remoto tiene **52 archivos** y no contiene `.github/` ni workflows. Se recuperaron 51 archivos de referencia y se verificó su hash Git exacto contra el árbol; `frontend/package-lock.json` se identificó por SHA/tamaño pero no se descargó ni se recompiló el frontend en esta fase.

| Ruta | Implementación actual |
|---|---|
| `copilot/` | Sonda local curl, SQLite, exportación Parquet con PyArrow, CLI, FastAPI local, diagnóstico determinista LangGraph y contratos cloud con clientes inyectados. |
| `deploy/` | Handlers reales de Lambda y AgentCore; helpers de evidencia, redirecciones y frescura; scripts operativos y manifiestos. |
| `frontend/` | Nuxt 3/Vue 3/TypeScript; una pantalla en `app.vue`; no Next.js ni QuickSight. |
| `sql/` | Plantillas Iceberg y migración de `end_to_end_ms`. La plantilla usa `connectivity`, mientras el despliegue real usa `connectivity_copilot`. |
| `infra/main.tf` | Scaffold Terraform parcial; no CDK, no gestión completa de la infraestructura activa. |
| `infra/operations/` | CORS y un runbook histórico, parcialmente superado por el despliegue posterior. |
| `tests/` y `deploy/test_*.py` | Siete archivos de pruebas, 39 casos al parametrizar. |
| `docs/` | Arquitectura, validación histórica, estado, despliegue y manifiesto de sincronización. |

Versiones verificadas: Lambda Python 3.12; frontend declarado Nuxt `^3.17.5` y Vue `^3.5.13`, proyecto Vercel con Node 22.x. El lock Python declara FastAPI 0.163.1, LangGraph 1.2.22 y PyArrow 24.0.0. `langchain-aws`, `boto3`, `mangum` y `bedrock-agentcore` están como extras cloud con rangos, sin lock completo de despliegue. El runtime usa `ChatBedrockConverse` y **Nova Lite `us.amazon.nova-lite-v1:0`**, no Claude. LangGraph ejecuta `retrieve → explain`; no hay supervisor multiagente.

**CONFIRMADO:** faltan Makefile, CDK, pre-commit/pre-push, ruff/mypy configurados, `evals/` y un contrato Pydantic de salida del agente. **NO APLICA:** no existe una integración activa de GitHub Actions que debamos eliminar. Vercel devuelve `link=null` y `gitRepository=null`; no se observó conexión Git que condicione el despliegue de este proyecto. Eso no audita todas las integraciones de la cuenta.

## 3. Git frente al despliegue y el backup

| Componente | Evidencia y conclusión |
|---|---|
| GitHub sin sincronizar | **REFUTADO.** `main` apunta a `ee36f17`, cuyo commit incorpora el bundle desplegado. |
| Colector activo | **CONFIRMADO.** `cloud_runtime.collect`, SHA de código `R3vN/BXLkGQEA6qMeOz5IcwXLDeffPVSr+Y13qAqu6w=`; coincide con el manifiesto Git y con el ZIP SHA-256 `477bcdfc15cb90640403aa8c78ecf921cc172c379f7cf552afe635dea02abbac`. |
| API activa | **CONFIRMADO.** `api_runtime.handler`, SHA `OoPeRvKGwkyvUgAM6omE5ax7DYirP9osUz/4c9G87Ok=`; coincide con el manifiesto y ZIP `3a83de46f286c24caf52000cea8984e5ac7b0d88ab3fda2c533ff873d1bcece9`. |
| AgentCore | **CONFIRMADO.** Runtime `connectivity_copilot-335t2IFSMl`, versión 4, endpoint único `DEFAULT`, `READY`; apunta a `artifacts/agent-55e27c57fe7fe063.zip`. El ZIP local verificado tiene el SHA declarado y sus entrypoints/helpers coinciden con Git. No se volvió a invocar el modelo para comprobarlo. |
| Tool Lambda | **DIFERENCIA CONFIRMADA.** Sigue usando el ZIP v1, SHA `a2tZGKYQ7fufbTtRxTaGWDmYA1DJj9FetRiNbDupX6E=`. El AST de la función `tool()` es igual al del código actual, pero el ZIP completo no es la misma revisión que el colector. No afirmar que todos los paquetes activos sean byte a byte idénticos a un único árbol. |
| Backup S3 | **CONFIRMADO.** Se leyó `artifacts/deployment-source-20261116.zip`, versión `kjKRaCEwy9IL_bzUUiL.i56jl4iUlC9.`: sus 17 archivos `deploy/` coinciden exactamente con Git. `docs/DEPLOYMENT.md` difiere de forma explicada: Git añadió notas de sincronización. Es un backup parcial de fuentes, no un `git bundle` ni el repo completo. |
| Dependencias y compilados completos | **NO COMPROBADO** como build reproducible desde cero. Los scripts parchean ZIPs v1 preexistentes; no reconstruyen todo desde lock y fuente. No se descargaron nuevamente todos los binarios cloud en esta fase; se verificaron referencias activas, hashes y los ZIPs locales ya disponibles. |

`copilot/agent_evidence.py` y `deploy/evidence.py` son implementaciones distintas conservadas en el repo; el agente desplegado utiliza la segunda. Tener ambas dificulta entender qué cubren los tests y qué se ejecuta en producción. `docs/VALIDATION.md` y varios comentarios de Terraform/SQL describen etapas anteriores: no deben leerse como estado actual.

No se verificó un checkout Git local completo con historial utilizable para `git bundle` en esta Mac. La copia `audit-reference/` es una referencia de lectura, no reemplaza el repositorio de desarrollo.

## 4. Infraestructura y flujo confirmados

Cuenta verificada: `414135856271`; región `us-east-1`.

```text
Scheduler (5 min) → Lambda collector → S3 raw → Athena MERGE → Iceberg/Glue
                                                   ↓
                          lectura acotada → diagnóstico determinista → S3 cache

Scheduler (15 min) → collector/analyze → AgentCore/LangGraph
                      → Lambda tool → otra consulta Athena → Nova Lite → S3 cache

Nuxt en Vercel → API Gateway HTTP API → FastAPI Lambda → S3 cache
```

- Bucket `connectivity-copilot-414135856271-us-east-1`: **versioning activado**, cuatro controles de acceso público activados, cifrado predeterminado **SSE-S3/AES256**, no KMS para este bucket.
- Glue: solo una tabla, `connectivity_copilot.measurements`. Metadatos Iceberg **v2**, formato **Parquet**, compresión **ZSTD**, partición real `day(observed_at)` y 35 snapshots en la captura. `PartitionKeys=null` de Glue no implica que Iceberg no tenga particiones: se comprobó su metadata JSON.
- Esquema: 16 columnas; no incluye `user_id`, `host_id` ni `scope`. No se encontraron marts materializados ni una vista `hourly` desplegada en esa base. Las medianas actuales se calculan en Python sobre filas recientes de Athena.
- Athena: engine 3, workgroup `connectivity-copilot`, límite por consulta **100.000.000 bytes**, resultados SSE-S3 y métricas activadas. Ese límite no es un presupuesto mensual.
- Colector: 512 MB/180 s; tool: 256 MB/90 s; API: 256 MB/15 s; Lambda x86_64 sin VPC asociada. AgentCore usa despliegue de código Python y red `PUBLIC`, con acceso IAM; no confundirlo con un endpoint anónimo del dashboard.
- Schedules `connectivity-probes` y `connectivity-analysis`: activos, cada 5 y 15 minutos respectivamente, sin fecha de finalización. Usan **nombre de schedule + scheduled-time**, no execution-id, como identidad de lote. Retry máximo 2 y edad máxima 300 s; DLQ existente. No se repitió ninguna invocación para la auditoría.
- Alarmas de error y DLQ: estado `OK`, **sin acciones SNS**. Logs Lambda con 14 días de retención; logs AgentCore con 14 días y KMS dedicado.
- Dashboard HTTPS: HTTP 200; proyecto Vercel `READY`. Su protección está configurada como `all_except_custom_domains`, por lo que no protege este dominio propio.

**CONFIRMADO:** Iceberg es real. **REFUTADO:** que la captura actual demuestre Big Data. Hay decenas de muestras, no millones. **NO APLICA al despliegue actual:** OpenSearch, MCP/Gateway, Cognito, hosts DynamoDB, RIPE Atlas/RIS/OONI/IODA/Globalping como ingesta productiva, sondas multirregión, Nuclei/ZAP/Lighthouse, SSE del agente y telemetría real de voz. Hay contratos mock y un helper RIPEstat local; no equivalen a esas integraciones.

## 5. Verificación de los ocho hallazgos solicitados

Captura API a las **14:32:15 UTC**: 70 filas, límite 500, `truncated_possible=false`; 35 por objetivo. La inspección del navegador unos minutos después mostró 36 por objetivo porque la ingesta siguió funcionando.

| Hallazgo | Estado | Evidencia y precisión |
|---|---|---|
| a. Solo tablas, sin series de tiempo | **CONFIRMADO** | `frontend/app.vue:9–18`: tarjetas, tabla, texto y JSON; sin gráficos. HTML y navegador lo corroboran. |
| b. 302 en el 100% y no seguir redirects | **CONFIRMADO para la captura** | `oscarbahamonde.com`: **35/35 HTTP 302**. `cloud_runtime.py:70–79` hace un GET del primer salto, sin seguir Location. No implica 100% para siempre ni disponibilidad del destino. Los registros nuevos usan `redirect`; algunos antiguos conservan `ok`. El dashboard no muestra una columna de código/redirect, aunque sí publica la limitación. |
| c. Markdown crudo e idioma distinto | **CONFIRMADO** | `app.vue:17` interpola `agent.answer` como texto, CSS `white-space:pre-wrap`. Se ven `**Estado Observado:**` y guiones literales. UI inglesa, prompt/respuesta española; no selector de idioma. La interpolación escapa HTML: cambiar a render Markdown requiere sanitización. |
| d. Consultas y ventanas distintas | **CONFIRMADO para consultas independientes; REFUTADO para una duración nominal diferente** | Determinista: `add4845a-1229-482d-8b03-02ae0c0d4556`, 14:29:20 UTC. Agente: `e282d446-9c85-4757-81cb-86ebfef6d6b2`, 14:30:44 UTC. Ambos SQL tienen las mismas últimas 24 horas y LIMIT 500, pero `current_timestamp` se evalúa en ejecuciones separadas. En esta captura ambos recibieron las mismas 70 filas y escanearon 34.814 bytes; en otra ventana pueden diferir. |
| e. No validar números LLM contra hechos | **CONFIRMADO** | Grafo `retrieve → explain`; devuelve `response.content` sin Pydantic ni nodo verificador. En esta captura las medianas 220,56 y 871,87 ms sí coinciden por redondeo con los hechos; no se observó una discrepancia numérica que permita afirmar que ya alucinó cifras. Falta el control preventivo. |
| f. Volcado de todos los IDs | **CONFIRMADO dentro de un bloque colapsado; REFUTADO como JSON expandido por defecto** | `app.vue:15` usa `JSON.stringify(data,null,2)` en `<details>`. Incluye los IDs de todas las filas retornadas, query IDs y estadísticas. No son necesariamente todos los registros históricos. No hay drill-down por propietario. |
| g. Sin p95/p99, disponibilidad y baseline | **CONFIRMADO** | `diagnosis.py:14–25` calcula conteos y medianas. No hay detector estadístico ni contrato de disponibilidad. Tener `failed=0` no convierte un 302 no seguido en aplicación disponible. |
| h. Dashboard/API públicos | **CONFIRMADO** | Acceso al dominio sin sesión y API con cuatro rutas `AuthorizationType=NONE`. CORS restringido y throttling no son autenticación. Esto no demuestra que AgentCore ni S3 sean públicos. |

Los dos `GetQueryExecution` se leyeron; no se ejecutó nuevo SQL. Los SQL existentes eran exactamente:

`SELECT * FROM connectivity_copilot.measurements WHERE observed_at >= current_timestamp - INTERVAL '24' HOUR ORDER BY observed_at DESC LIMIT 500`.

Con dos hosts cada cinco minutos hay **576 observaciones/día**: después de llenar 24 horas, LIMIT 500 ya puede recortar la ventana sin cambiar la carga. El flag actual lo anuncia, pero no se presenta con suficiente prominencia en la UI. Las métricas de 24 horas deben calcularse sobre la ventana completa; el límite debe afectar al detalle, no al agregado.

## 6. Ubicación de los hosts fijos y parametrización necesaria

| Lugar | Estado actual | Cambio necesario después de aprobar |
|---|---|---|
| `deploy/cloud_runtime.py:14,54,105` | `TARGETS` fijo; allowlist dentro de `probe`; colector recorre los dos hosts. | Dispatcher desde DynamoDB y mensajes SQS con host/slot; worker verifica propietario, habilitación, perfil, cuota y autorización de nuevo. Nunca aceptar una URL que sugiera el LLM. |
| `copilot/probe.py`, CLI y `config.example.json` | Ruta local ya permite URLs en allowlist manual; no se conecta al modelo de usuarios. | Reutilizar validaciones seguras, unificar la implementación cloud/local y separar autorización administrativa de verificación técnica del dominio. |
| Scheduler/IAM | Un colector global; payload no incluye URL, lo cual reduce abuso externo. | Scheduler fijo del dispatcher; leases/idempotencia por host/slot, backpressure y cuotas globales/por destino. No crear un cron por usuario sin necesidad. |
| Iceberg, SQL y raw/cache S3 | Filas sin tenant; prefijos `raw/measurements/` y `public/*.json` globales; query fija sin host/usuario. | Añadir `user_id`, `host_id`, `scope`, versión de sonda y timestamps; migración administrada; cachés y rutas de evidencia aisladas. Preservar historial antes de cambiar lecturas. |
| `deploy/agent_runtime.py:16`, `cloud_runtime.py:125` | Tool consulta todos los hosts; pregunta de análisis fija; sin identidad autenticada. | Contexto tenant verificado del servidor y sobre de evidencia único; el modelo no recibe autoridad para elegir user_id. |
| UI | No tiene hosts fijos en lógica de control: los renderiza desde la API. Los dominios también aparecen en fixtures/tests/docs. | CRUD y selectores contra API autenticada; no basta sustituir el array en Vue. Fixtures quedan como replay explícito. |
| CDK | **NO APLICA:** no existe. | Primero mapear/importar recursos existentes, con Retain y revisión de diff; no recrear el bucket ni la tabla por cambiar a CDK. |

Cambiar únicamente `TARGETS` a entrada de usuario sería inseguro: seguirían faltando autoridad por tenant, cuotas, propiedad y aislamiento en todos los demás límites.

## 7. Seguridad y modelo de amenazas

| Riesgo/control | Estado comprobado | Prioridad |
|---|---|---|
| Sesión y aislamiento | Sin JWT, usuarios, roles de producto, filtro tenant o verificación de propietario. Hoy solo hay datos públicos de los dos objetivos autorizados; **no apto para datos privados de terceros**. | P0 antes de multiusuario |
| Rate limiting | HTTP API tiene 2 req/s y burst 10 a nivel de stage. Sin cuota por usuario, por host/destino ni login. La API sirve caché: un refresh no inicia un scan ni un LLM. | P0 al abrir registro |
| IAM API | Rol separado; solo GetObject en `public/*` y logs. Adecuado para el caso de caché actual. | Conservar y adaptar |
| IAM tool | Rol separado y workgroup acotado, pero permite **PutObject en warehouse, raw y public**, además de resultados. El código de tool es de lectura; los permisos no lo son estrictamente. Un compromiso del proceso podría sobrescribir evidencia/caché. Limitar escritura a resultados Athena. | P1 ahora; P0 con tenants |
| IAM colector | Puede leer/escribir/borrar raw, warehouse, public y resultados; actualizar Glue e invocar AgentCore. Es funcional para su trabajo combinado, pero se deben separar dispatcher, worker, writer y análisis al crecer. | P1 |
| SQL | La tool actual usa SQL fijo, horas int 1–168 y LIMIT 500. **NO APLICA** una inyección SQL del LLM hoy porque no recibe SQL libre. La ampliación debe conservar queries parametrizadas o AST/allowlist; SELECT-only textual no basta para aislamiento. | P0 futuro |
| SSRF actual | Dos hosts exactos; valida todas las respuestas DNS con `is_global`, conecta a IP validada y verifica TLS. Sin redirects. Reduce el riesgo actual. | Control parcial |
| Multicast/rangos especiales | **CONFIRMADO:** solo `is_global` es insuficiente. En Python local, `224.0.0.1` y `ff02::1` tienen `is_global=True` y `is_multicast=True`. No se intentó conectar a esas IPs. Rechazar explícitamente rangos especiales IPv4/IPv6, además de validar protocolo/puerto/IDN y una denylist de la propia plataforma. | P0 antes de hosts arbitrarios |
| DNS rebinding | Pinning de la IP evita una segunda resolución en esa conexión. No constituye una defensa completa para nuevos redirects, verificación well-known, herramientas de navegador y workers futuros. Todos deben compartir la política. | P0 futuro |
| Timeouts/abuso | Socket 8 s, cuerpo máximo 1 MiB; la resolución DNS depende del timeout exterior de Lambda, no de un límite específico pequeño. GET/HEAD son pruebas activas de bajo impacto, no captura pasiva. Aun sin Nuclei pueden abusarse si se multiplican usuarios/hosts. | P0 futuro |
| Propiedad de hosts | **NO APLICA como flujo actual:** no hay registro arbitrario ni escáner público. Antes de activarlo: TXT/well-known con token por host, caducidad y nueva validación para perfiles de mayor impacto. También rate limit global por destino y opt-out. | P0 futuro |
| Prompt injection | El colector lee el cuerpo pero no guarda ni envía cuerpo, cookies o cabeceras al modelo. El prompt advierte tratar evidencia como datos. **No es una garantía general** al incorporar reportes/textos externos. Faltan límites, schemas y evals de esos flujos. | P0 con textos/tools nuevas |
| Datos e IDs expuestos | Dominios, IPs seleccionadas, tiempos, UUID y query IDs accesibles en caché pública. Un query ID no concede permisos AWS por sí mismo, pero debe quedar autorizado por dueño en el producto nuevo. | P0 con tenants |
| Secretos | No se encontraron patrones de claves AWS/private keys/client secrets en fuentes inspeccionadas. Solo se leyeron nombres de variables de entorno, y MODEL_ID por ser no secreto. **NO COMPROBADO:** todo el historial Git, todos los binarios o secretos de la cuenta. ARNs, bucket names y IDs no son credenciales. | P1 |
| Cifrado/retención | Bucket versionado SSE-S3; logs AgentCore KMS; logs Lambda cifrado administrado por servicio, 14 días. Backup KMS requerido por la especificación todavía falta; también retención y borrado tenant end-to-end. | P1; P0 de privacidad |
| Alarmas y emergencia | Alarmas sin acciones; falta SNS, alarma de frescura, cuotas y kill switch de producto. Deshabilitar schedules es un control operativo manual, no un endpoint por tenant. | P1 |
| Headers/sesiones | HSTS presente; no se observaron CSP, X-Frame-Options ni X-Content-Type-Options en la captura HTML. No hay cookies de sesión del producto todavía. | P1 antes de autenticación |
| Dependencias/build | ZIPs heredados y extras sin lock completo; no se hizo SCA ni pentest en esta fase. Tests no demuestran seguridad del despliegue completo. | P1 |

El modelo multiusuario debe considerar atacantes externos y usuarios registrados maliciosos, takeover por linking de identidad, acceso cruzado por IDs/S3/SQL/MCP, abuso de sondas y presupuestos, y prompt injection persistente en textos. La frontera de autorización está en API/tools/workers y datos, no en instrucciones al modelo.

## 8. Tests y disponibilidad

**CONFIRMADO ahora:** `39 passed in 5.18s`, Python 3.12.8, snapshot Git verificado, comando:

`PYTHONPATH=.:deploy AWS_EC2_METADATA_DISABLED=true AWS_DEFAULT_REGION=us-east-1 LANGCHAIN_TRACING_V2=false python -m pytest -q -p no:cacheprovider`.

Se usó un venv temporal con `requirements.lock` más boto3 1.44.3 para importar el handler mockeado; no se editó el lock. La selección inicial automática de Python 3.10 falló correctamente por el mínimo >=3.11 y se sustituyó por 3.12. No es un fallo de producción.

Cobertura funcional existente: allowlists, IP privada/DNS mixto, pinning/TLS, tiempos y timeout, replay/idempotencia local, Parquet, límites API/SQL, contratos S3/OpenSearch mock, evidencia acotada, frescura y clasificación de redirects. No se midió porcentaje de cobertura: **39 tests no significa 100% de código cubierto**.

Faltan pruebas de JWT/CSRF/linking, aislamiento A/B, host ownership, IPv6/multicast/IDN/redirects seguros, abuso/cuotas, dispatcher SQS real, borrado tenant, verificador numérico, evals adversariales y recuperación del writer. El build Nuxt pasó en la sincronización anterior; **no se recompiló** en esta auditoría. Página/HTTP API disponibles ahora no equivalen a un SLA medido ni a un pentest aprobado.

## 9. Deuda priorizada: impacto frente a esfuerzo

Estimaciones de trabajo de ingeniería, no cotización ni garantía; varias tareas se solapan.

| Orden | Trabajo | Impacto | Esfuerzo orientativo |
|---|---|---|---|
| 1 | Sobre de evidencia único: ventana cerrada, query_id/dataset_version y agregados de ventana completa; mismo input al determinista y LLM. | Alto: confianza y trazabilidad | 6–10 h |
| 2 | Salida estructurada + verificación determinista de cifras, cobertura y referencias; render coherente. | Alto: confianza de la demo | 10–18 h |
| 3 | Build reproducible, unificar helpers y empaquetado, lock cloud, Make/CI local, importar infraestructura existente sin reemplazos. | Alto: cambios seguros | 16–24 h |
| 4 | Cognito/BFF/CSRF, contexto tenant y filtros/cachés aislados, tests negativos, migración admin. | Crítico antes de usuarios reales | Parte central de Fase 2: 32–56 h |
| 5 | Workers con política SSRF común completa, propiedad, cuotas/kill switch, due index y leases. | Crítico antes de URLs de terceros | Incluido en Fase 2; no un parche de 1 h |
| 6 | Reducir permisos de tool; retención/borrado, alarmas útiles y límites de costo. | Alto | 4–8 h dentro de fases 1/2/8 |
| 7 | Redirect de extremo a extremo, campos faltantes de fase, versión de sonda. | Alto para interpretar el 302 | 4–8 h dentro de Fase 1 |
| 8 | Gráficos y p95/p99 con volumen mínimo; baseline con cold start explícito. | Medio/alto | Fases 4 y 7 |
| 9 | Fuente pública real + backfill >10 M medido, compactación y DQ. | Alto para la narrativa Big Data | 28–48 h, condicionado a acceso/licencia |
| 10 | OpenSearch/MCP y herramientas activas verificadas. | Alto para requisitos del stack; más superficie y costo | 32–56 h, condicionado a alcance |

Otros defectos de confianza: `Refresh evidence` solo refresca `/diagnosis`, no `/agent`; la UI no muestra los nuevos flags de frescura/truncación del agente; el estado vacío aún dice que no hay programación; falta vista explícita de redirects y origen de las métricas. No hay percentiles, deduplicación de los dos helpers de evidencia ni reconcilación completa en los scripts de schedules. Los datos originales históricos no deben rellenarse con tiempos inventados al migrar.

## 10. Plan ajustado propuesto — NO ejecutado

Mantener las fases solicitadas, con entregas pequeñas y demo funcionando. Los cambios se hacen después de aprobación, un cambio coherente por commit con tests; ningún paso depende de GitHub Actions, OIDC, GitHub Apps o webhooks. El push sigue siendo manual. El pre-push local previene errores accidentales, pero es eludible con opciones de Git; no es una frontera de seguridad.

| Fase | Alcance y criterio de salida | Trabajo | Costo incremental orientativo |
|---|---|---:|---|
| 1 | Inventario/import de recursos en CDK, Retain y diff sin reemplazar datos; Make/ruff/mypy/pytest/pre-commit, lock/build desde fuente, backup completo versionado/KMS; medición primer salto y final separados; evidencia única. Demo actual preservada. CodeBuild apagado/opcional. | 16–24 h | US$1–4/mes por backup/KMS/storage pequeño; CodeBuild excluido. |
| 2 | Cognito contraseña primero, Google desacoplado; BFF/cookies HttpOnly/SameSite/CSRF; users/hosts DynamoDB; CRUD y UI mínima autenticada, verificación, dispatcher+SQS/workers, cuotas y kill switches; contexto JWT y aislamiento completo, migración de historial/admin, demo replay pública separada. No diferir seguridad a Fase 7. | 32–56 h | US$2–10/mes para beta pequeña con batching; no incluye aumento ilimitado de uso. |
| 3 | Pydantic, nodo verificador, idioma, evidencia compartida y presupuestos por usuario; evals deterministas offline y juez LLM manual con límite. Nada de ejecutar acciones propuestas por texto. | 16–24 h | US$0–8/mes según análisis y modelo; evals de pago separados. |
| 4 | p50/p95/p99 y disponibilidad con contrato; baseline MAD/CUSUM y tool tipada, mínimo de muestras/cold start. Distinguir simulación y anomalía real. | 12–20 h | US$0–3/mes bajo el supuesto beta. |
| 5 | Validar cinco fuentes y licencias; empezar una de punta a punta y sumar las otras sin llamarlas equivalentes. Global context separado, dos regiones adicionales y Globalping sujeto a autorización/cuotas. Backfill >10 M real, DQ, compactación y comparación de escaneo. | 28–48 h | Reserva US$5–25/mes; backfill acotado US$5–30 una vez como estimación, a medir y limitar; proveedores/licencias pueden cambiar la decisión. |
| 6 | OpenSearch con filtro tenant y textos permitidos; MCP/Gateway con identidad autenticada; herramientas REST/evidence y SSE. Nuclei/ZAP/Lighthouse requieren host verificado y perfiles de bajo impacto por herramienta. Contratos y pruebas A/B en todas las rutas. | 32–56 h | No cerrado sin modalidad/región/carga. Reserva US$10–60 para prueba acotada; un servicio permanente puede superar ampliamente ese rango. No prometer encajarlo todo en US$30. |
| 7 | Series, waterfall, filtros, drill-down autorizado, render estructurado, i18n y accesibilidad; panel admin y demo replay. Login y hosts mínimos ya funcionan desde Fase 2. | 20–32 h | AWS adicional US$0–3/mes; hosting/BFF Vercel sujeto a su plan. |
| 8 | Powertools, métricas/frescura, SNS confirmado, presupuestos, protección de borde compatible, retención/export/borrado, runbooks y guion de 5 min; make seed/demo/backup/destroy seguro sin borrar ajenos. | 16–24 h | US$1–5/mes básico; WAF añade al menos su propia estructura de ACL/reglas/requests y servicios de borde si se elige. |

**Total orientativo completo: 172–284 horas** de ingeniería y validación, aproximadamente 4–7 semanas a 40 h/semana, sin esperar aprobaciones externas. No es razonable prometer las ocho fases seguras en 48–72 horas. Un corte para entrevista debe aprobar un subconjunto explícito, por ejemplo Fase 1 y agente/UI confiables; una beta multiusuario segura requiere completar sus controles, aunque se reduzcan fuentes y gráficos.

### Decisiones técnicas a cerrar antes de implementar

1. **Evidencia:** generar un sobre inmutable con ventana absoluta, conteos de ventana completa, métricas y referencias; guardarlo por tenant/run. El LLM y el determinista consumen ese mismo sobre. Limitar filas en el prompt sin recortar métricas. Publicar solo evidencia autorizada.
2. **Sesión y JWT:** preferencia por BFF Nuxt y cookies HttpOnly en el mismo origen. API y tools verifican el contexto de servicio/usuario; no se transporta autoridad en argumentos del modelo. Para access tokens Cognito validar `client_id`, firma/iss/exp/token_use y scopes; `aud` en access tokens solo existe con resource binding, mientras el ID token usa aud del app client. No aplicar una comprobación incorrecta a todos los JWT. No validar `sub` como UUID rígido.
3. **Linking Google:** vincular identidad social por su subject mediante Cognito y atributos confiables, con email verificado y protección frente a takeover; no fusionar cuentas solo por texto de email. Preferir linking con reautenticación antes de automatizar casos ambiguos. Password login no depende de Google.
4. **DynamoDB:** claves por propietario y host; índice de próximos vencimientos con buckets temporales, leases y conditional writes. No escanear toda la tabla indefinidamente. Idempotencia por host/slot, que además evita recontar costo en reintentos.
5. **Lakehouse:** raw por tenant/fuente/fecha; tablas tenant y global claramente diferenciadas. Evaluar `day + bucket(user_id)` frente a partición por usuario usando cardinalidad/tamaño medidos. Batching de escrituras y compaction; no un MERGE y un archivo pequeño por cada host si podemos agrupar. Añadir contadores/calidad/linaje.
6. **Autorización SQL:** preferir catálogo de consultas y parámetros enumerados antes que SQL libre. Filtros de tenant y límites son del servidor; datos globales se acceden por ruta/tabla explícita. Un prefijo S3 o un partition key no sustituyen autorización. Pruebas negativas para REST, MCP, tools y evidencia.
7. **Borrado:** Iceberg DELETE no elimina inmediatamente snapshots, objetos versionados ni backups. Detener nuevos trabajos, borrar/anonimizar y expirar copias según SLA explícito. Los tokens/credenciales se revocan y los workers revalidan el usuario antes de medir.
8. **OpenSearch:** preferencia a evaluar NextGen scale-to-zero para búsqueda esporádica, con límites y apagado; no confundir cero en reposo con cero si se consulta cada 15 minutos. No hacer un clon innecesario de todos los Parquet. API pública de acceso tenant siempre autenticada.
9. **Borde:** AWS WAF admite API Gateway REST API, no se debe asumir asociación directa con la HTTP API actual. Elegir rate limiting de aplicación/borde compatible, CloudFront o migración justificada. No introducir NAT permanente o un cluster caro sin modelo de costos.
10. **Infra existente:** importar/mapear con cuidado antes de `cdk deploy`, preservar bucket/tabla/historial y rollback. `make destroy` limitado al proyecto y con política de retención explícita, no una eliminación automática del historial por conveniencia.

### Interpretación de rendimiento y datos vivos

En la captura, `voz` tenía end-to-end de **191,07 a 3165,06 ms**, no el rango anterior 206–1445. Es una ventana y una métrica concreta, no prueba de degradación de red. Los campos por fase permiten investigar hipótesis, pero no demostrar jitter de audio, usuarios afectados ni causa raíz. El baseline por hora necesita suficientes días/muestras; antes de eso debe declarar “sin baseline”. Replay/offline es un respaldo etiquetado, no una simulación vendida como incidente real.

## 11. Viabilidad de costos y límites de las estimaciones

Los rangos de la tabla son estimaciones de diseño, **no precios de una configuración ya seleccionada, no factura actual y no sumas automáticamente garantizadas**. Se conserva el objetivo US$10–30/mes para el núcleo pequeño, no para todo el producto sin cuotas. No se consultó una factura atribuible al proyecto; falta asignación de costos verificable.

Supuesto para presupuestar beta: hasta 10 usuarios, hasta 3 hosts cada uno, intervalo mínimo 5 min, inicialmente una región y análisis bajo demanda con caché, máximo sugerido 2 por usuario/día. Eso serían hasta **259.200 observaciones/30 días**, calculadas como `10 × 3 × 12 × 24 × 30`, todavía no Big Data. Mantener análisis cada 15 min por cada tenant elevaría a **28.800 análisis/mes**; no asumir el costo de la demo actual para ese uso.

En el núcleo actual: 8.640 colectas y 2.880 análisis cada 30 días; unos 20.160 queries Athena contando dos por colecta y uno por análisis. A US$5/TB y mínimo facturable 10 MB, el piso ilustrativo ronda US$1/mes solo de consultas, antes de mayor escaneo, modelos y otros servicios. El ahorro depende de batching/caché y métricas de bytes reales.

Referencias oficiales revisadas:

- [Cognito](https://aws.amazon.com/cognito/pricing/): Lite/Essentials publican 10.000 MAU gratuitos para acceso directo/social, sujeto a la cuenta/organización. No comprobaron aquí disponibilidad restante ni aplicabilidad a todos los planes. El email predeterminado tiene cuotas; SES propio exige verificar identidad y resolver sandbox. [Email Cognito](https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-email.html).
- [DynamoDB](https://aws.amazon.com/dynamodb/pricing/): on-demand por operaciones/almacenamiento; evitar Scan recurrente sin diseño de índice. [Secrets Manager](https://aws.amazon.com/secrets-manager/pricing/): referencia US$0,40/secreto/mes más llamadas, sin leer el secreto en chat.
- [OpenSearch](https://aws.amazon.com/opensearch-service/pricing/): NextGen documenta scale-to-zero tras inactividad; Classic y managed tienen otro perfil. Como sensibilidad, **2 OCU combinadas × 730 h × US$0,24 = US$350,40/mes** de compute bajo esa tarifa de referencia; es un escenario, no una afirmación del mínimo de la colección que elegiremos. Verificar tarifa regional y horas activas antes de aprobar la opción.
- [WAF](https://aws.amazon.com/waf/pricing/): estructura de referencia US$5/ACL-mes, US$1/regla-mes y cargos por requests, sin incluir borde ni reglas adicionales. [Recursos soportados](https://docs.aws.amazon.com/waf/latest/developerguide/waf-chapter.html).
- [Athena](https://aws.amazon.com/athena/pricing/), [Lambda](https://aws.amazon.com/lambda/pricing/), [AgentCore](https://aws.amazon.com/bedrock/agentcore/pricing/), [Bedrock](https://aws.amazon.com/bedrock/pricing/) y [KMS](https://aws.amazon.com/kms/pricing/) para recalcular con uso medido. El modelo actual es Nova Lite; cambiar a Claude requiere precio, permisos y evaluación nuevos.

Cada módulo nuevo debe tener un interruptor y cuotas; Budgets es una alerta, no un corte duro. La protección real requiere límites de solicitudes, concurrencia, bytes por consulta, tokens por análisis, retención y un kill switch aplicado antes de consumir servicios. Planear cargos de retención/versiones/backups, transferencias entre regiones, logs y hosting; no tratar créditos o free tier como garantizados.

## 12. Ocho preguntas para la aprobación — sin ejecutar fases posteriores

1. **Plazo y alcance:** ¿cuándo necesitas el siguiente corte y priorizamos una demo de entrevista confiable o la beta multiusuario completa? Propongo aprobar hitos pequeños, sin prometer las ocho fases en 72 horas.
2. **Presupuesto:** ¿US$10–30/mes es un tope del núcleo o también debe cubrir OpenSearch, fuentes, backfill y tres regiones? Necesito un límite separado para la prueba de OpenSearch/backfill antes de elegir esos componentes.
3. **Acceso inicial/admin:** ¿beta por invitación o registro abierto, y qué email verificado será el administrador? Recomiendo invitación inicialmente; no hace falta compartir una contraseña.
4. **Google OAuth:** ¿ya tienes un proyecto y cliente OAuth de Google o necesitas que documentemos su creación a tu cargo? Harán falta Client ID, Secret guardado en Secrets Manager, consentimiento/test users y callbacks autorizados; **no enviar el Secret por chat**. El acceso con contraseña puede avanzar sin ello.
5. **Dominio de autenticación:** ¿mantenemos `connectivity.oscarbahamonde.com` y callback `/auth/callback`, usando inicialmente el dominio administrado de Cognito, o quieres un subdominio de login propio? Solo la segunda opción añade DNS/certificado específicos; debemos cerrar las URLs antes de configurar Google.
6. **Emails:** ¿qué dirección recibe alarmas SNS y cuál será el remitente/contacto de soporte y abuso? Un remitente propio requiere identidad SES/DNS y posible salida de sandbox; la suscripción SNS requiere confirmación del receptor.
7. **Cuotas y pruebas:** ¿apruebas como punto de partida 10 usuarios, 3 hosts por usuario, 5 min mínimos, una región y 2 análisis por usuario/día, con herramientas activas deshabilitadas hasta verificar el host? Debe acordarse también un límite global por destino para evitar abuso agregado.
8. **Retención/borrado:** ¿cuánto conservar datos crudos, agregados y backups, y en qué plazo debe completarse el borrado de cuenta incluyendo snapshots/versiones? Propongo discutir 30 días de raw y 90 de agregados; el borrado físico de copias requiere una política específica, no prometer inmediatez.

## 13. Referencias de código y límites finales

Fuentes fijadas al commit auditado:

- [Frontend](https://github.com/bahamondeX/connectivity-copilot/blob/ee36f1756d0150912e1c8357132adcc2bdd98927/frontend/app.vue), [API desplegada](https://github.com/bahamondeX/connectivity-copilot/blob/ee36f1756d0150912e1c8357132adcc2bdd98927/deploy/api_runtime.py).
- [Colector/tool](https://github.com/bahamondeX/connectivity-copilot/blob/ee36f1756d0150912e1c8357132adcc2bdd98927/deploy/cloud_runtime.py), [agente](https://github.com/bahamondeX/connectivity-copilot/blob/ee36f1756d0150912e1c8357132adcc2bdd98927/deploy/agent_runtime.py), [diagnóstico](https://github.com/bahamondeX/connectivity-copilot/blob/ee36f1756d0150912e1c8357132adcc2bdd98927/copilot/diagnosis.py).
- [Evidencia](https://github.com/bahamondeX/connectivity-copilot/blob/ee36f1756d0150912e1c8357132adcc2bdd98927/deploy/evidence.py), [schedules](https://github.com/bahamondeX/connectivity-copilot/blob/ee36f1756d0150912e1c8357132adcc2bdd98927/deploy/configure_schedule.py), [despliegue documentado](https://github.com/bahamondeX/connectivity-copilot/blob/ee36f1756d0150912e1c8357132adcc2bdd98927/docs/DEPLOYMENT.md).
- [Claims de access token Cognito](https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-using-the-access-token.html), [linking de identidades](https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pools-identity-federation-consolidate-users.html).

Las licencias/cuotas actuales de las cinco fuentes públicas se verificarán antes de su selección de Fase 5, no se dan por aprobadas por esta auditoría. No se probó explotación, aislamiento multiusuario inexistente ni disponibilidad bajo carga. No se inició un pentest ni se modificó la protección de Vercel.

**Detención explícita:** Fase 0 terminada. No se autoriza por inferencia implementar fases 1–8: la sección ENTREGA de la especificación exige esperar la aprobación del usuario tras esta auditoría.

## Phase 1 closure — 2026-11-16

The preceding findings describe the Phase 0 snapshot. Phase 1 has since deployed: separate bounded redirects and phase fields, shared closed-window evidence, paginated reads, same-query overview, local quality, prefix-scoped IAM, CDK import and KMS source backups. See [PHASE_1.md](PHASE_1.md) and [evidence/phase1.json](evidence/README.md) for exact tested state and remaining scope. Full make deploy exited 0; 83 tests/Ruff/mypy/hook passed; actual forbidden S3 reads were denied and source restore verified. The LLM numeric verifier and multiuser security are still pending, not retroactively confirmed by shared provenance.
