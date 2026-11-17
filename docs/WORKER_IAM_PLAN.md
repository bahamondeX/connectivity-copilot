# Plan guardado IAM del worker y flag MCP

Estado: generado y probado localmente; **ningún cambio IAM, CloudFormation o Lambda aplicado**. La fuente de identidad nueva es exclusivamente IAM Policy Autopilot, no una política de identidad escrita a mano. Se preserva la política existente sin cambios y se limita la intersección con una permissions boundary. Base de generación: main `8229d2d`; hashes exactos en `infra/worker_iam/provenance.json`.

## Evidencia de entrada y alcance

Lecturas de cuenta 414135856271/us-east-1 confirmaron:

- Rol existente `connectivity-copilot-tenant-worker`, logical ID `TenantWorkerRole` de ConnectivityCopilotTenants.
- Un solo inline `TenantResources`, cero managed policies adjuntas y sin permissions boundary.
- Trust y documento inline coinciden exactamente con el template live. El rol/trust se conserva por la instrucción explícita de este incremento, sin alterar otros roles ni recursos.
- El baseline generado detecta `athena:GetWorkGroup` y `dynamodb:ConditionCheckItem`. SAR oficial confirma scope workgroup/table; las referencias/definiciones están preservadas en `authorization-review.json`.

El delta solicitado son **dos nombres de acción y tres parejas acción/recurso**:

1. `athena:GetWorkGroup` → `arn:aws:athena:us-east-1:414135856271:workgroup/connectivity-copilot`.
2. `dynamodb:ConditionCheckItem` → `arn:aws:dynamodb:us-east-1:414135856271:table/connectivity-copilot-users`.
3. `dynamodb:ConditionCheckItem` → `arn:aws:dynamodb:us-east-1:414135856271:table/connectivity-copilot-hosts`.

No se agrega ConditionCheckItem a control, otro workgroup, otra tabla, IAM, secretos, proxy_events o nuevos prefijos S3. Las políticas/autorizaciones previas se copian exactamente, incluidas sus condiciones de prefijo S3 y permisos de escritura/mantenimiento existentes. Esta copia no añade una nueva autorización de borrado ni ejecuta mantenimiento.

## Generación reproducible

Se verificó `uvx` y `uvx iam-policy-autopilot@latest --version`: resolvió 0.4.0. Se usó un caché temporal aislado y la última generación tuvo telemetría deshabilitada. Comando completo desde la raíz del repositorio (las variables se expanden a rutas absolutas):

```sh
task_root="$(pwd)"
DISABLE_IAM_POLICY_AUTOPILOT_TELEMETRY=true \
UV_CACHE_DIR=/tmp/connectivity-iam-autopilot-cache \
uvx iam-policy-autopilot@latest generate-policies \
  "$task_root/deploy/tenant_workers.py" \
  "$task_root/copilot/tenant_store.py" \
  "$task_root/copilot/service_tokens.py" \
  "$task_root/copilot/identity.py" \
  "$task_root/.venv/lib/python3.12/site-packages/boto3/dynamodb/table.py" \
  "$task_root/.venv/lib/python3.12/site-packages/boto3/resources/action.py" \
  "$task_root/.venv/lib/python3.12/site-packages/botocore/client.py" \
  --region us-east-1 --account 414135856271 \
  --service-hints dynamodb athena s3 sqs kms cognito-idp bedrock-agentcore \
  --pretty > infra/worker_iam/autopilot-baseline.json
```

No usar `--upload-policies`. El resultado completo y sin edición está guardado en `autopilot-baseline.json`; no se adjunta solo ni se presenta como un policy mínimo ya acotado. El código SDK incluido resuelve operaciones de recursos/wrappers y puede ampliar el baseline estático; la boundary independiente limita esas salidas. El guard comprueba hashes del runtime, SDK, baseline, rol aprobado y revisión SAR. Un cambio requiere regeneración y revisión: no actualizar hashes para eludir una diferencia.

Las entradas son fuentes runtime Python/SDK; no se analizó CDK/Terraform como si fuera runtime. El Terraform histórico del repositorio no es la fuente de la infraestructura privada actual. Los helpers sin llamadas SDK directas no se usan para inferir permisos adicionales.

## Transformación local exacta

`scripts/worker_iam_guard.py` produce desde un template LIVE recién leído:

- Conserva íntegro `TenantResources` en el rol existente.
- Agrega un inline `AutopilotGeneratedBaseline` con el documento Autopilot sin editar.
- Agrega **solo al plan** `AWS::IAM::ManagedPolicy` logical ID `TenantWorkerBaselineBoundary`, cuyo documento es el inline anterior más las tres parejas solicitadas.
- Asigna ese managed policy como `PermissionsBoundary` del mismo rol, sin modificar trust, tags, RoleName, lifecycle, otros permisos ni recursos.
- Comprueba límites de tamaño managed/inline y rechaza drift, otra policy adjunta/inline, otra boundary, sustituciones de fuente, cambios de código/env no autorizados, recursos nuevos no previstos y cambioset incompleto/reemplazos.

La identidad anterior conserva sus grants; el baseline aporta las acciones nuevas; la boundary deja como máximo el conjunto previo más el delta exacto. Esta garantía estructural cubre las identity-based policies de este plan. No certifica por sí sola la autorización efectiva de AWS: SCP/session policies, resource policies y sus Deny aún pueden impedir operaciones. Las excepciones de resource-based grants directos a una sesión y `NotPrincipal`/Deny deben revisarse antes del apply; no afirmar una prueba IAM real por un test local.

Las nuevas líneas manuales pendientes de `baseline_worker_permissions` en `infra/tenant_services.py` **no son la fuente de identidad usada por este flujo**. No aplicar un synth amplio ni una actualización de role inline manual como sustituto. Tras el apply revisado, reconciliar la IaC con este managed boundary y baseline exactos antes de permitir futuros despliegues generales; el release de artefactos sigue siendo exclusivamente de código.

## MCP: cambio separado y explícito

La opción local `--enable-mcp` permite además **solo** `TenantApi.Environment.Variables.MCP_ENABLED="1"` en la Lambda existente `connectivity-copilot-tenant-api`. `mcp_flag_template` y `guard_mcp_flag` verifican esa operación de forma separada. El guard combinado exige un Modify adicional de TenantApi, Environment, sin reemplazo. Conserva todos los demás flags, en particular proxy management deshabilitado, además de código, timeout, rutas, JWT authorizer, roles y configuración OAuth.

El recibo registra valor/presencia previos del flag y su valor posterior. El código viejo puede ignorar la variable; activación funcional y autorización MCP deben verificarse con el artefacto efectivo y JWT reales. No se crean rutas ni se añade IAM por MCP. Existe `ANY /v1/{proxy+}` con autorización JWT; este documento no sustituye esa verificación.

## Preparación desde snapshots de lectura

El script local no crea cambiosets ni ejecuta AWS:

```sh
PYTHONPATH=. .venv/bin/python scripts/prepare_worker_iam.py \
  --template /tmp/live-tenants-template.json \
  --role /tmp/live-worker-role.json \
  --inline /tmp/live-worker-inline.json \
  --attached /tmp/live-worker-attached.json \
  --output /tmp/reviewed-worker-iam-plan \
  --enable-mcp
```

Los snapshots deben provenir de lecturas frescas: `cloudformation get-template --template-stage Original`, `iam get-role`, `iam list-role-policies`, `iam get-role-policy` y `iam list-attached-role-policies`. La forma del archivo role es `{Arn,Trust,Boundary,InlinePolicyNames}`; `InlinePolicyNames` se toma de la lectura real, no se presume. El archivo attached es la lista exacta de managed policies (esperada vacía). No capturar credenciales ni valores secretos. No reutilizar ciegamente los archivos temporales de esta sesión.

Salida: `desired-template.json` y `receipt.json`, ambos locales y con `applied=false`. El script rechaza sobrescribir un plan existente. Fue ejecutado con snapshots reales de lectura y produjo el plan combinado, con roundtrip de rollback verificado. El template completo contiene la configuración operativa del proyecto y se conserva local; el repositorio guarda solo el rol aprobado y metadatos no secretos, no datos de usuarios.

## Aplicación reservada al responsable

1. Revisar/commitear la fuente y verificar cuenta, permisos del operador, stack estable y ausencia de drift. Repetir lecturas de rol, inline, adjuntos, boundary y template; no usar una fecha/hash obsoletos.
2. Preparar el plan y crear un changeset CloudFormation UPDATE sin ejecutar. Verificar el template asociado al changeset contra el hash de `desired-template.json`, toda la paginación, stack ID/última actualización y que nadie cambió el estado entre preparación y ejecución.
3. Llamar `guard_iam_delta(current,desired,all_changes,enable_mcp=True)`; o pasar `--changes` al preparador usando un nuevo directorio. Esperado: Add Boundary + Modify TenantWorkerRole y, solo con el flag solicitado, Modify TenantApi.Environment; ningún reemplazo. El guard local **no obtiene** páginas/nonce ni ejecuta el changeset: esa responsabilidad permanece en el runner del responsable.
4. Aplicar solo tras revisión/autorización y conservar recibos de cambioset/stack/role readback. No usar `put-role-policy` manual, no crear un rol nuevo, no mezclar con artefactos o proxy management.
5. Verificar readback efectivo del boundary, inline/trust idénticos y el delta exacto. Después probar una lectura bounded GetWorkGroup y la reserva baseline con usuario/host propios; documentar IAM denied, quota_blocked e historia insuficiente como resultados distintos. No falsificar disponibilidad si persiste un Deny externo.
6. La actualización IAM/flag debe completarse **antes** de preparar el changeset de artefactos: su guard congela nonce/hash del stack y rechaza IAM/env. Volver a preparar artefactos si cambió el stack. Probar auth MCP primero y luego el flujo completo con el nuevo código; no presentar el flag como prueba funcional.

## Reversión y pruebas locales

`rollback_template(fresh_current,receipt)` restaura únicamente el rol previo y quita del template la boundary nueva. Se rebasa sobre estado actual fresco: conserva una publicación de código posterior, todos los demás recursos y el flag MCP. No publicar el antiguo template completo como rollback después de otro release.

`rollback_mcp_flag(fresh_current,receipt)` revierte independientemente solo presencia/valor del flag MCP y conserva código/configuración posteriores. La ejecución de ambas reversiones requiere revisión de cambioset y lectura fresca igual que el avance; el recibo no es autorización para deshacer recursos ajenos.

26 pruebas locales comprueban copia exacta de permisos/condiciones/trust, baseline generado intacto, tres parejas exactas, drift IAM/inputs, rechazos de wildcard/código/trust/env/recursos, páginas faltantes/reemplazos y rollback que conserva código posterior. Las pruebas MCP cubren el único flag y rechazo de proxy flag/código/timeout/trust. La ejecución completa de `make ci` pasó: Ruff/format, mypy, 479 pruebas Python aprobadas, 8 omitidas y 16 pruebas Node aprobadas; no se ejecutaron operaciones AWS de escritura, simulaciones pagadas, invocaciones de modelo, probes ni borrados.

Fuentes primarias: [permissions boundaries e intersección](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_boundaries.html), [SAR Athena](https://servicereference.us-east-1.amazonaws.com/v1/athena/athena.json), [SAR DynamoDB](https://servicereference.us-east-1.amazonaws.com/v1/dynamodb/dynamodb.json). SAR se utilizó únicamente para la excepción de boundary/acciones nombradas; no sustituyó la generación Autopilot del source.
