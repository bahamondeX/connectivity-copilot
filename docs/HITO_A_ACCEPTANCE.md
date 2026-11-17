# Hito A: lista de aceptación trazable al alcance aprobado

Esta lista extrae los dos documentos originales leídos íntegramente de Library
el2026-11-17. No acredita despliegues ni convierte fixtures en evidencia real.
Cada casilla debe adjuntar estado **implementado / probado / pendiente**, commit,
comando y recibo de entorno real cuando corresponda. No se marca ninguna aquí
como terminada sin esa revisión del responsable.

Fuentes autoritativas:

- **S1**, `Pasted text(1).txt`, versión0,139líneas,
  `libfile_fde3_f-a48b4a0e46bc8191861ee1ff3ae9b2f1_933d7d7691588191949981b105876f26`.
- **S2**, `Pasted text(2).txt`, versión0,64líneas,
  `libfile_fde3_f-10d1a16b23808191aa20654e51c2fc40_933d7d7691588191949981b105876f26`.

Texto exacto de S2, HITO A:

> Fase 1 → Fase 2 (núcleo seguro: Cognito, hosts, SSRF, aislamiento, cuotas) → Fase 2B (contrato de ingesta del proxy) → Fase 3 → Fase 4 (mínimo viable) → Fase 6 en rebanada fina (OpenSearch con Lighthouse y hallazgos de un host verificado + un servidor MCP con las tools de solo lectura) → Fase 7 (login, Mis hosts, series de tiempo, análisis estructurado) → `docs/DEMO_SCRIPT.md` y modo demo de solo lectura con datos de ejemplo.

S2 mantiene las reglas de S1 y modifica hitos/presupuestos/contrato del proxy.
Instrucciones posteriores explícitas del dueño prevalecen, por ejemplo registro
público confirmado y correo administrador ya aportado. Esta lista no vuelve a
imponer invitación ni autoriza cambiar decisiones posteriores de retención.

## Reglas transversales (S1 reglas, S2 reglas/entrega)

- [ ] Cada número de dashboard/agente se rastrea a consulta Athena o documento
  OpenSearch real; se distingue dato real, fixture/replay, estimación y ausencia.
- [ ] Identidad sale exclusivamente de JWT/token de servicio verificado; no es
  argumento que el LLM pueda elegir. Cuerpos, logs y reportes son datos no fiables.
- [ ] Tests negativos por REST, tools, MCP, IDs adivinados, SQL/DSL y SSRF.
- [ ] Demo disponible entre fases, historial preservado, commits y respaldo real.
- [ ] Sin GitHub Actions, GitHub OIDC/webhooks/apps; sin editar repo del proxy.
- [ ] Presupuesto/cuotas/interruptores documentados, sin permisos amplios para
  hacer pasar un canary. Resumen por fase de cinco líneas y costos reales frente
  a estimados. No anunciar Big Data, streaming, búsqueda o causalidad inexistente.

## Fase1: higiene y confianza (S1 Fase1, S2 ajuste Fase1)

- [ ] Fuente Git y despliegue/respaldo comparados; cambios en commits revisables.
- [ ] `make ci` Ruff/mypy/pytest y hook pre-push; despliegue local/AWS sin GitHub.
- [ ] Build reproducible y `make deploy` ejecuta checks, CDK y respaldo versionado
  git bundle+ZIP a S3/KMS. Rollback y recursos existentes preservados.
- [ ] IAM de sondas/tools limitado por acciones/prefijos; denegación fuera del
  prefijo demostrada, no solo una política declarada.
- [ ] Primera respuesta y recorrido hasta cinco redirects medidos por separado;
  SSRF/DNS revalidado por salto, 3xx sin destino no demuestra éxito final.
- [ ] DNS/TCP/TLS/headers/transferencia persistidos con semántica documentada.
- [ ] Motor y agente comparten consulta, ventana y query_id de evidencia.

## Fase2: núcleo seguro (S1 2.1–2.6, S2 cuotas/decisiones)

- [ ] Registro confirmado, recuperación, contraseña y Google/PKCE/Cognito reales;
  vinculación segura de mismo correo verificado conserva sub e historial.
- [ ] JWT validado en cada request; cookies HttpOnly/Secure/SameSite, CSRF, roles
  y rutas privadas. Google no bloquea la vía nativa.
- [ ] CRUD de hosts por usuario, instrucciones de prueba TXT/archivo y estado real;
  prueba no inventada para migración de los dos dominios originales.
- [ ] URL/puertos/IDN normalizados; DNS/IP público fijado; metadata/IPv4/IPv6/rangos
  no públicos bloqueados y redirects revalidados. Lista propia bloqueada.
- [ ] Sin proof: solamente DNS y una petición HTTP GET/HEAD pasiva por intervalo.
  Proof requerido para Nuclei/ZAP/Lighthouse, mayor frecuencia o volumen externo.
- [ ] User-Agent/contacto real, límites de tiempo/bytes y opt-out aplicable.
- [ ] Cuotas iniciales10usuarios/3hosts/5min/2análisisdiarios y pausas por usuario/
  admin; cualquier cambio configurado tiene justificación y prueba de límite.
- [ ] Dispatcher/SQS/DLQ/backpressure/concurrencia e idempotencia host+slot reales.
- [ ] Iceberg user_id/host_id/scope y filtros del servidor; SELECT-only acotado;
  aislamiento A/B y rechazo de SQL/selector LLM en todas las superficies.
- [ ] Migración sin pérdida demostrada por consultas; borrado de host/cuenta
  alcanza todos los almacenes según política vigente, sin afirmar borrado físico
  antes de verificar snapshots, archivos y versiones.

## Fase2B: contrato e integración real del proxy (S2 ocho entregables)

- [ ] INGEST_CONTRACT/OpenAPI reales: JSONL, versión, evolución, límites,
  respuestas parciales/códigos, compresión si realmente soportada.
- [ ] Tokens máquina distintos del login: hash, namespace único, scope mínimo,
  rotación/revocación/cuotas; identidad del log nunca confiere autoridad.
- [ ] At-least-once y dedupe namespace+instance+event; orden no garantizado,
  pérdidas y cobertura visibles. ACK perdido/reintentos probados.
- [ ] Esquema publicado por Cauce verificado; cardinalidad y redacción/rechazo de
  secretos, cookies, querystrings y cuerpos antes de almacenamiento.
- [ ] Tabla proxy_events Iceberg aislada; cero/desconocido/no-aplicable distintos.
- [ ] Asignación explícita namespace/route/upstream al host propio, no inferida.
- [ ] Tests autenticación, cruce namespace, duplicados, parciales, límites,
  redacción; salida de colector real hasta AWS/UI antes de decir compatible.
- [ ] Uso de evidencia del proxy sin atribuir headers exclusivamente a backend,
  inferir saltos de Internet desde HTTP ni afirmar causa no respaldada; evals.

## Fase3: agente confiable (S1 Fase3, S2 ajuste)

- [ ] Salida tipada summary/findings/hypotheses/recommendations/limitations y IDs.
- [ ] Verificador numérico determinista con tolerancia explícita, descarte/fallback
  correcto y métrica de rechazo medida, no solo contadores declarados.
- [ ] Idioma es/en coincide entre UI, request, agente y render final.
- [ ] Contexto por usuario/host, presupuesto de tools/tokens y protección frente a
  prompt injection en hosts y logs del proxy.
- [ ] Siete escenarios de evals y ataques A/B/SQL/prompt; modo determinista en CI,
  juez LLM manual bajo tope cuando se ejecute. Hipótesis no pasan como hechos.

## Fase4 mínima: analítica real (S1 Fase4, S2 HitoA)

- [ ] Baseline host/vantage con datos históricos y tamaño mínimo; arranque frío
  dice sin baseline. MAD/z robusto y cambio de nivel donde implementados.
- [ ] p50/p95/p99/disponibilidad/errores/varianza con fórmula, fuente y cobertura;
  no mezclar primero/final, sonda/proxy, región/país ni tiempos incompatibles.
- [ ] Tool Lambda/contrato y uso del agente contrastados contra consultas reales;
  dispersión de voz explicada solo hasta lo que los datos permiten sostener.
- [ ] El mínimo real implementado se identifica; cualquier parte completa de S1
  diferida se lista explícitamente, sin declarar toda la Fase4 terminada.

## Fase6 rebanada fina: no omitir integración (S1 Fase6, S2 HitoA)

- [ ] Un host realmente verificado produce un reporte Lighthouse real bajo worker
  aislado/egress/SSRF/cuotas; JSON importado no atestiguado no sustituye esa prueba.
- [ ] OpenSearch contiene hallazgos reales del host verificado, filtros obligatorios
  tiempo/host/user y prueba A/B; modalidad/costo razonados, no mock/local-only.
- [ ] Servidor MCP autenticado expone tools de solo lectura con contrato, cuotas,
  salida acotada, aislamiento y sin argumentos de identidad/SQL/DSL libres.
- [ ] El catálogo exigido en S1 Fase6.3 incluye Athena de solo lectura con guards
  de2.5, OpenSearch y anomalías; registrar qué tool real cubre cada capacidad y qué
  falta. No anunciar herramientas con backend ausente ni llamar mart a una tool
  de detección de anomalías que no existe.
- [ ] **El agente consume esas tools por MCP/AgentCore Gateway** (S1 Fase6.3).
  Tener `/v1/mcp` disponible no demuestra que el agente lo consuma.
- [ ] Lectura MCP de snapshots propios de sondas pasivas puede funcionar sin proof:
  S1 2.3.4 permite observación pasiva; 2.5/6.3 exigen aislamiento, no proof general.
  Sin proof se excluye follow_redirects y todo proxy/richer source; coverage lo dice.
- [ ] Búsqueda/proxy/Lighthouse conservan sus gates estrictos; ningún modo de
  lectura dispara escaneo ni hace un fallback activo.
- [ ] Presupuesto experimento OpenSearch≤US$25total, alertas50/80/100 y kill switch
  verificados antes de componente costoso. No crear colección para rellenar casilla.
- [ ] Elementos OpenSearch/Lighthouse/Gateway aún no reales se marcan PENDIENTES;
  la rebanada no se declara completa solamente por transporte local o contratos.

## Fase7 rebanada y demostración (S1 Fase7, S2 HitoA)

- [ ] Login/registro/Google/recovery y Mis hosts con cuota, estado de prueba, alta,
  pausa y acciones de eliminación claramente identificadas.
- [ ] Series reales por host/vantage/ventana, percentiles, baseline/anomalías cuando
  existen, fases/redirects diferenciados y estados vacío/error honestos.
- [ ] Análisis estructurado legible en es/en, evidencias colapsadas/drilldown y
  query_id correcto, fechas/zonas/ARIA/teclado básicos.
- [ ] DEMO_SCRIPT de cinco minutos reproducible: registro, host/prueba real,
  análisis, aislamiento; evidencia/costos y limitaciones narrados con precisión.
- [ ] Modo demo de solo lectura con datos sintéticos/replay identificados, útil
  offline; nunca presentar replay como usuario/dataset/integración productiva.

## Cierre y frontera HitoB (S2, instrucciones posteriores del dueño)

- [ ] Adjuntar evidencia de despliegue/funcionamiento, costos medidos atribuibles,
  pendientes y rollback. HitoA no se cierra por una captura de UI solamente.
- [ ] Conservar checkpoint antes de gastos HitoB salvo autorización posterior que
  resuelva ese gasto concreto. No asumir permiso de sobrepasarUS$25OpenSearch o
  US$15backfill por instrucciones generales de trabajar autónomamente.
- [ ] Fuentes públicas, >10Mfilas/backfill, multirregión, Phase6/7 completas y Phase8
  completa permanecen alcance HitoB y no se ejecutan al redactar esta lista.
- [ ] Contactos de alarma/abuso, privacidad y borrado siguen políticas confirmadas;
  no inventar direcciones, estados de prueba ni autorizaciones externas.
