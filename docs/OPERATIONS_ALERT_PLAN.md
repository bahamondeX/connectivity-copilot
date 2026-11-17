# Plan local de alertas y disponibilidad — Hito A

Preparado el 17 de noviembre de 2026. **Plan no aplicado**: no se crearon alarmas, métricas, topics, suscripciones, presupuestos, usuarios ni recursos. Las observaciones cloud provienen de la captura de [COST_STATUS.md](COST_STATUS.md); los nombres actuales de las funciones/colas se contrastaron con `infra/tenant_services.py` e `infra/authentication.py` de main. El responsable debe volver a comprobar el estado antes de publicar.

## Brecha comprobada y alcance

Las dos alarmas observadas, `connectivity-copilot-collector-errors` y `connectivity-copilot-failure-queue`, estaban OK pero tenían `AlarmActions=[]`. Son alarmas del flujo legacy y no demuestran vigilancia del worker privado actual. Un error no enviado a un destino confirmado no constituye una notificación entregada.

La ruta a cubrir es Scheduler → tenant-dispatcher → jobs/SQS → tenant-worker → Athena/evidencia → tenant-api → BFF/UI, además de tenant-tool → AgentCore/Bedrock y el nuevo consumidor Cauce cuando esté realmente desplegado. Los fallos de trabajo devueltos como `ReportBatchItemFailures` necesitan una señal de aplicación: una invocación Lambda exitosa puede contener un trabajo fallido. Un estado READY de AgentCore o un HTTP 200 de `/health` tampoco prueba un recorrido privado completo.

## Señales mínimas propuestas

Los umbrales siguientes son valores iniciales para revisión, no un SLO validado ni alarmas ya configuradas. La primera publicación debe medir ruido en tráfico real y mantener los límites de concurrencia/cadencia existentes.

| Señal / recurso | Métrica y dimensiones a verificar | Configuración inicial propuesta | Acción operativa |
|---|---|---|---|
| Worker privado | AWS/Lambda Errors, FunctionName=connectivity-copilot-tenant-worker | Sum≥1 en 5 minutos; ausencia de datos no prueba éxito | Revisar error code, artefacto y cola; detener solo nuevas tareas afectadas si se confirma fallo persistente. |
| Dispatcher | AWS/Lambda Errors y Throttles, FunctionName=connectivity-copilot-tenant-dispatcher | Sum≥1 en 10 minutos | Verificar schedule, permisos y cuota; no crear otro schedule ni aumentar frecuencia. |
| API privada | AWS/Lambda Errors, FunctionName=connectivity-copilot-tenant-api | Sum≥1 en 5 minutos | Revisar el backend antes de atribuir el problema a Google/UI. |
| Backlog | AWS/SQS ApproximateAgeOfOldestMessage, QueueName=connectivity-copilot-jobs | Maximum>900 segundos en dos periodos de 5 minutos | Revisar worker y trabajos bloqueados. No vaciar la cola ni borrar evidencia para resolver una alarma. |
| DLQ privada | AWS/SQS ApproximateNumberOfMessagesVisible, QueueName=connectivity-copilot-tenant-failures | Maximum≥1 en un periodo de 5 minutos | Revisar metadatos/redrive. Un redrive requiere comprobar idempotencia y causa; no reintentar masivamente. |
| Error HTTP | AWS/ApiGateway 5xx y Count, ApiId=vlmj7ea8uh; confirmar nombres/dimensiones emitidos | Al menos 3 respuestas 5xx en 5 minutos; mostrar volumen junto al ratio | Investigar integración. No tratar 401/403/404 esperados de pruebas de aislamiento como indisponibilidad. |
| Progreso de datos | Nueva métrica propia `EvidenceAgeSeconds`, más `EligibleEnabledHosts` | Age>900 solo cuando hay hosts habilitados elegibles y schedule activo | Diferenciar pausa legítima, ausencia de historia, fallo de consulta y datos viejos. Falta de métrica es desconocida, no edad 0. |
| Trabajos fallidos | Nueva métrica propia `JobFailures`, motivo limitado por enum y fase | Sum≥1 en 5 minutos, con deduplicación por intento de notificación | Cubrir fallos parciales SQS y Cauce, que pueden no aumentar Lambda Errors. |
| Informe del agente | Agregar de forma explícita `rejected_model_reports` del resultado verificado y `AnalysisFailures` | Mostrar contador/volumen; alerta por fallos persistentes, no por un fallback seguro aislado | Un fallback exacto es recuperación segura, no una prueba de indisponibilidad. El contador actual por respuesta no es una métrica CloudWatch desplegada. |
| Mantenimiento | Resultado de la ejecución diaria existente: éxito/fallo y antigüedad del último éxito | Alerta si hay fallo o falta la ejecución esperada más un margen revisado | Leer recibo y permisos. No repetir DELETE/VACUUM ni ampliar retención como respuesta automática. |

Los nombres de un nuevo consumidor Cauce, su namespace de métricas y sus dimensiones deben descubrirse en la release efectiva antes de definir alarmas. Este documento no inventa una función productiva ni un namespace AgentCore. Para SQS, los conteos/edades son aproximados y la edad puede reiniciarse al mover un mensaje a DLQ; observar backlog y DLQ conjuntamente.

## Disponibilidad: qué medir sin presentar un falso SLA

1. Liveness público de `/health`: una solicitud pasiva de baja frecuencia comprueba solo API/lambda accesible. No certifica Google, identidad, Athena, agente ni toda la aplicación.
2. Recorrido privado: sesión de prueba autorizada → BFF → overview → evidencia de la misma consulta. Puede leer caché, sin iniciar sondas, análisis ni escrituras. Su credencial, si se automatiza más adelante, deberá tener almacenamiento seguro y rotación; no se incorporará a IaC, logs o repositorio.
3. Recorrido agente: reutilizar el último resultado preparado y su query ID. Una invocación pagada aparte y acotada verifica el modelo, dentro de cuota y con recibo; no ejecutar modelos cada vez que se sondee disponibilidad.
4. Recorrido Cauce: namespace propio y trabajo real con estado final/evidencia. Un fixture o un GET de metadatos no prueba ingesta/consumo. Mantener explícitos pending, failed, empty, cancelled y query_unavailable.
5. Una medición HTTP 302 no prueba el destino final ni un flujo de negocio. La colección first_hop y follow_redirects permanece separada; no cambiar su alcance para mejorar una métrica de disponibilidad.

## Notificaciones, presupuesto y privacidad

- Destinos: utilizar solo destinos explícitamente confirmados para alarmas. La dirección de administrador existente no se transforma automáticamente en un nuevo contacto de soporte/abuso. No incluir placeholders operativos ni inventar destinatarios.
- Antes de activar acciones, comprobar topic/policy/subscription y su confirmación; luego recibir una notificación de prueba controlada. Documentar hora, canal y resultado sin publicar correo, token o contenido del usuario.
- Métricas propias con cardinalidad acotada: dimensiones Deployment/Component/Outcome y motivos de un enum fijo. No usar user_id, email, target, host_id, namespace_id, query_id, texto de modelo, URL, token o prompt como dimensión o mensaje de alerta. Los detalles privados quedan en el sistema autorizado.
- Reutilizar permisos de métricas/logs estrictamente necesarios para la función que emite. No añadir acciones Athena/S3/DynamoDB ni permisos amplios a un role de alarmas. No cambiar políticas de otros proyectos.
- Etiquetado y presupuesto: esta captura no tiene etiquetas activas de facturación ni presupuesto con nombre Connectivity. Preparar atribución y avisos 50/80/100% antes del gasto adicional. El objetivo core US$10–30/mes no es un corte técnico; los máximos OpenSearch US$25 total y backfill US$15 una vez requieren confirmación específica de Hito B y kill switches verificados.
- Cotizar alarmas, métricas propias, logs, consultas y cualquier sonda antes de aplicar. No activar detailed route metrics, trazas de alto volumen, OpenSearch o un nuevo servicio permanente por este plan. No se ofrece aquí una cifra mensual sin cantidad/modalidad/región efectivas.

## Aplicación y prueba propuestas, separadas de este documento

1. Revisar diff IaC exacto: agregar solo observabilidad de los recursos Connectivity existentes, sin reemplazos, cambios de datos ni permisos ajenos; comprobar presupuesto y destino.
2. Publicar primero señales sin acciones. Descubrir las métricas emitidas y comprobar que un estado pausado, una cola vacía y un tenant sin hosts no generan falsa indisponibilidad.
3. En fixtures/staging aislado, probar: error de worker, fallo parcial de lote, consulta denegada, respuesta 5xx, backlog/DLQ, cancelación y fallback del agente. No introducir fallos en producción, no deshabilitar DNS/red ni llenar la cola productiva.
4. Confirmar recepción del mensaje de prueba y luego habilitar acciones para las alarmas revisadas. Registrar que un cambio de estado de alarma no significa que se haya entregado la notificación.
5. Verificar recuperación a estado saludable y ausencia de duplicados de notificación. Probar rollback quitando solo las acciones/reglas nuevas; preservar schedules, colas, historial y alarmas previas.
6. Adjuntar recibo de release, métricas, entrega, costos y rollback al checklist Hito A. Hasta entonces, este plan sigue pendiente y no corrige la brecha de notificación por sí mismo.

Fuentes primarias verificadas el 17 de noviembre de 2026: [métricas Lambda](https://docs.aws.amazon.com/lambda/latest/dg/monitoring-metrics-types.html), [métricas SQS](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-available-cloudwatch-metrics.html), [HTTP API metrics](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-metrics.html) y [precios CloudWatch](https://aws.amazon.com/cloudwatch/pricing/). Los umbrales son decisiones propuestas del proyecto, no recomendaciones numéricas atribuidas a AWS.
