# Demo privada de Connectivity Copilot — cinco minutos

Guion preparado con main `fa553f6` y lecturas AWS del 17 de noviembre de 2026, aproximadamente 11:37–11:42 UTC. Es un procedimiento reproducible con condiciones, no un recibo de haber ejecutado hoy todos los pasos. Ver [DEPLOYMENT.md](DEPLOYMENT.md) para la publicación efectiva y [COST_STATUS.md](COST_STATUS.md) para facturación/límites.

## Estado que puede afirmarse al preparar la demo

- El registro más reciente de despliegue confirma login real Google→Cognito→dashboard y el botón directo, preservando la identidad y los dos hosts existentes. Sigue siendo la audiencia Google de prueba autorizada; no demuestra acceso Google público general ni entrega real de confirmación a una nueva cuenta.
- La lectura AWS de esta revisión confirma AgentCore DEFAULT 9 READY y dispatch/retención activos, con schedules legacy deshabilitados. READY no demuestra por sí solo una invocación exitosa, frescura de datos ni coincidencia de código con los nuevos commits.
- El repositorio ya contiene incrementos de informes verificados, series, Cauce y baselines revisados localmente. **Esta captura no certifica su publicación**. Solo mostrarlos como activos después de comprobar la versión efectiva y sus respuestas reales.
- No se probó aquí un colector Cauce real, una propiedad DNS/archivo nueva, OpenSearch, un escaneo Lighthouse ni backfill. No confundir pruebas sintéticas locales con una integración desplegada.

## Preparación antes de iniciar el cronómetro

1. Confirmar release/rollback y dominio privado `https://connectivity.oscarbahamonde.com`. Abrir la sesión Google autorizada de demo sin proyectar credenciales ni pantallas con tokens. Si solicita una acción humana, detener ese paso; no crear otra identidad ni omitir controles.
2. Usar los hosts previamente autorizados `https://oscarbahamonde.com/` y `https://voz.oscarbahamonde.com/`. Revisar su estado de propiedad real; no presentarlos como verificados si la prueba está pendiente. No añadir hosts ajenos ni ejecutar sondas manuales repetidas para la presentación.
3. Esperar previamente el intervalo de colección autorizado; comprobar una ventana UTC reciente y un `query_id`. Guardar solo un registro de evidencia no sensible para el presentador: hora, consulta, conteos agregados y versión. No descargar datos de otros usuarios.
4. Si se mostrará el agente, preparar una sola solicitud dentro de la cuota y esperar su resultado **antes** del cronómetro. La cola, la rotación de ventanas y la latencia del modelo no tienen una duración garantizada. Refrescar la vista no debe iniciar sondas ni un modelo.
5. Comprobar que diagnóstico, agente e informe tipado —si existe— usan la misma consulta. Un agente de otra ventana no sirve como sustituto. Un fallback verificado es un resultado válido y debe identificarse; un texto histórico sin verificador conserva su limitación.
6. Mostrar Cauce solo con namespace propio, host realmente verificado, contrato exacto, lote real procesado y trabajo `done` con evidencia consultable. Un token de ingesta no debe generarse ni mostrarse durante una grabación; si se necesita, crearlo fuera de pantalla, copiarlo a un destino seguro y ocultarlo de inmediato. No guardarlo en comandos, historial, capturas o documentos.
7. Mostrar baselines solo si la respuesta efectiva contiene `diagnosis.baselines` con `schema_version=baseline-1` y ventanas/fuentes reales. `insufficient_history`, `stale_current` o ausencia de grupos es una limitación demostrable, no una anomalía fabricada.

## Recorrido de cinco minutos

| Tiempo | Acción observable | Explicación y criterio |
|---|---|---|
| 0:00–0:45 | Abrir login y entrar con Google autorizado al dashboard privado. | “Cognito valida la sesión. Este usuario de prueba conserva su espacio existente.” Si ya hay sesión, indicarlo; no afirmar un login nuevo desde una pantalla previamente abierta. |
| 0:45–1:30 | Mostrar los hosts existentes y su estado real de propiedad/colección. | “Las sondas son pasivas y acotadas. Sin propiedad probada no se habilita la ruta ampliada.” No pulsar eliminar, borrar cuenta o cambiar el estado global. |
| 1:30–2:30 | Mostrar conteos, tipo de medición, última muestra y ventana UTC. Abrir las series si están publicadas. | “Primer salto y destino seguido son cohortes distintas; nulos no son ceros.” Indicar filas cargadas frente a total y origen/región. No afirmar disponibilidad de todos los flujos a partir de HTTP 302. |
| 2:30–3:30 | Abrir evidencia desde el mismo `query_id` y comprobar una muestra y el agregado correspondiente. | “El servidor aporta la evidencia; el modelo no escoge otro tenant ni SQL arbitrario.” Mostrar hora y métrica reales. Un enlace404/410 o una ventana distinta detiene la afirmación, no se oculta. |
| 3:30–4:15 | Mostrar informe del agente preparado para esa ventana. | Si hay informe tipado: hechos, hipótesis, cobertura, estado verified/fallback y límites. Si solo hay `answer` antiguo: decir “texto sin verificación numérica de Fase 3” y no presentarlo como informe verificado. No atribuir causa raíz ni backend-only/BGP. |
| 4:15–5:00 | Elegir una extensión realmente activa: evidencia de trabajo Cauce o baseline; si no, explicar limitaciones y control de costos. | Cauce: resultado `done` y evidencia propia, sin secretos. Baseline: muestras históricas/actuales y estado real, incluida historia insuficiente. Cerrar con hechos comprobados y pendientes de la publicación, sin declarar todo el alcance completo. |

## Si algo no está listo

- Login bloqueado: mostrar la página pública `/demo`, que está rotulada **ejemplo sintético sin datos reales**, y reportar el bloqueo. Esta página no consulta AWS y no es un replay de ingesta, autenticación o agente.
- No hay ventana fresca: mostrar antigüedad o “sin datos”. No insertar una medición inventada, reconstruir nulos ni acelerar la cadencia para ocultarlo.
- Análisis pendiente o consulta distinta: mostrar el estado pendiente. Una captura previa se puede enseñar solo con fecha y etiqueta de grabación anterior; no sustituye una prueba actual.
- Cauce/baselines no desplegados: omitir la interacción y explicar el estado local. No usar un fixture como si hubiese salido del colector real.
- Cuota, error o límite de gasto: mostrar el error y continuar la explicación con evidencia ya disponible. No elevar cuotas o gastos durante la demo.

## Checklist de cierre Hito A

| Control | Evidencia necesaria | Estado en esta revisión |
|---|---|---|
| Google→Cognito→UI privada | Recibo del login real y la identidad preservada | Documentado como verificado en DEPLOYMENT; no repetido por esta tarea. Audiencia de prueba. |
| Registro nativo/email | Entrega y confirmación reales a una cuenta autorizada | No comprobado aquí; no sustituir con confirmación administrativa. |
| UI→API→datos→agente nuevos | Release efectiva, consulta compartida, métricas y ventanas reales | Pendiente de recibo de la nueva publicación; DEFAULT 9 READY leído. |
| Aislamiento y seguridad | Pruebas negativas JWT/tenant/SSRF y checks de la release | Hay evidencia previa y pruebas locales; requieren revisión junto al artefacto efectivo. |
| Historial y propiedad | Historia preservada y prueba DNS/archivo real por host | Migración previa documentada; no se comprobó una nueva propiedad en esta tarea. |
| Cauce completo | Colector real→ingesta→consumidor→Athena/evidencia, mismo usuario/namespace, retries/dedup | Pruebas locales disponibles; integración efectiva no comprobada aquí. |
| Baselines | Consulta acotada real, historia suficiente o estado insuficiente visible | Implementación local disponible; activación/datos efectivos no comprobados aquí. |
| IAM y reversión | Diff revisado sin recursos ajenos, respaldo restaurable y hashes/versión anterior | Validar con el recibo de despliegue del responsable; esta tarea no modificó infraestructura. |
| Retención/borrado | Política aprobada y recibos de operaciones concretas | Retención ENABLED leído; operación manual previa documentada. No se ejecutó ni amplió borrado aquí. |
| Costos y alertas | Atribución y avisos 50/80/100% entregados, kill switches comprobados | Gasto de cuenta leído; atribución proyecto pendiente, sin budgets con nombre Connectivity y alarmas leídas sin acciones. |
| Hito B | Confirmación y presupuestos verificables antes de OpenSearch/backfill | No se activa por este guion. MáximosUS$25 prueba OpenSearch y US$15 backfill; objetivo core US$10–30/mes. |

Hito A no queda certificado por este documento. El responsable debe adjuntar los recibos reales de publicación/verificación y resolver los controles pendientes antes de afirmar cierre completo. Nunca incluir secretos, tokens, contenido de usuarios o pruebas de otros servicios en el paquete de demo.
