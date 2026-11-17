# Estado de costos — lectura del 17 de noviembre de 2026

Captura de lectura aproximadamente 11:37–11:42 UTC, cuenta AWS 414135856271, región operativa us-east-1. AWS CLI 2.40.3 y STS confirmaron la cuenta. No se desplegó, activó, pausó ni eliminó ningún recurso en esta revisión. El código/documentación de referencia es main `fa553f6`; una publicación posterior debe añadir su propio recibo, sin reinterpretar esta captura.

## Facturación observada: cuenta completa, atribución pendiente

Una consulta Cost Explorer `GetCostAndUsage` devolvió el intervalo **2026-11-01 inclusivo a 2026-11-17 exclusivo**: días completos hasta el 16 de noviembre. Métrica `UnblendedCost`, granularidad MONTHLY, agrupación SERVICE, excluyendo los tipos Credit/Refund. El resultado tiene **Estimated=true** y puede cambiar por latencia o ajustes de facturación. No incluye el día 17 ni representa una factura final o un mes completo.

La suma exacta, calculada con Python `Decimal` sobre los grupos, es **US$4.8885908629**; redondeada a cuatro decimales, **US$4.8886**. Es el gasto observado de **toda la cuenta**, que comparte otros proyectos/servicios. **No se puede afirmar que Connectivity haya costado esa cantidad**, ni sumar servicios compartidos y llamarlos costo del proyecto. No se extrapola una factura mensual con una muestra tan corta y no atribuida.

| Servicio informado por Cost Explorer | UnblendedCost USD |
|---|---:|
| Contact Center Telecommunications (service sold by AMCS, LLC) | 3.023988285 |
| Claude Haiku 4.5 (Amazon Bedrock Edition) | 0.979374385 |
| AWS Key Management Service | 0.2861231134 |
| Amazon Bedrock AgentCore | 0.151804163 |
| AWS Secrets Manager | 0.131654983 |
| Amazon Bedrock | 0.12389038 |
| Amazon Connect | 0.1165333331 |
| Amazon Relational Database Service | 0.0307864259 |
| Amazon Simple Storage Service | 0.0260181802 |
| Amazon Athena | 0.01655 |
| Amazon DynamoDB | 0.0008769395 |
| Amazon API Gateway | 0.000564 |
| Amazon Elastic Compute Cloud - Compute | 0.0001733368 |
| EC2 - Other | 0.0001499648 |
| Amazon Virtual Private Cloud | 0.000083335 |
| AmazonCloudWatch | 0.00002 |
| AWS CloudShell | 0.0000000382 |
| AWS CloudFormation | 0 |
| AWS Glue | 0 |
| AWS Lambda | 0 |
| Amazon Cognito | 0 |
| Amazon Lightsail | 0 |
| Amazon Simple Notification Service | 0 |
| Amazon Simple Queue Service | 0 |
| Amazon Transcribe | 0 |
| CloudWatch Events | 0 |
| Tax | 0 |

Servicios con valor 0 significan cargos 0 en esta respuesta, no ausencia garantizada de uso o costo futuro. No se consultaron datos de usuarios, contraseñas, tokens, valores de Secrets Manager ni contenido de mediciones.

## Controles leídos y límites de la conclusión

- `list-cost-allocation-tags --status Active` devolvió `[]`. No hay una etiqueta activa de facturación que permita atribuir retrospectivamente esta consulta al proyecto. Activarla más tarde tampoco demuestra atribución histórica.
- `describe-budgets` filtrado por nombres que contienen `connectivity`/`Connectivity` devolvió `[]`. No se verificó un presupuesto específico de Connectivity ni entrega de avisos 50/80/100%. Esto no prueba que no existan presupuestos genéricos de la cuenta.
- Athena workgroup `connectivity-copilot`: ENABLED, engine 3, `EnforceWorkGroupConfiguration=true`, límite **100000000 bytes por consulta**. Este límite no es un tope mensual; LIMIT limita filas devueltas y no bytes facturados.
- Scheduler: `connectivity-tenant-dispatch` y `connectivity-tenant-retention` ENABLED; `connectivity-probes` y `connectivity-analysis` DISABLED. No se cambió ningún estado.
- AgentCore endpoint DEFAULT: READY, liveVersion 9, última actualización informada 2026-11-16T23:15:18.076334+00:00. No se invocó el modelo ni el runtime en esta revisión.
- Alarmas `connectivity-copilot-collector-errors` y `connectivity-copilot-failure-queue`: estado OK en esta captura, ActionsEnabled=true, **AlarmActions=[]**. No tienen un destino de notificación configurado en las acciones leídas; esto no demuestra alarma operativa de extremo a extremo.
- Se observó el alias KMS `alias/connectivity-copilot-logs` apuntando a una clave. Este filtro no cuenta todas las claves del proyecto: las claves de CDK sin ese prefijo pueden no tener ese alias. No se consultó material criptográfico.

## Precios oficiales consultados, no gasto medido

| Componente | Referencia verificada | Aplicación correcta |
|---|---|---|
| Athena on-demand SQL | US$5/TB en el ejemplo oficial | Usar bytes facturados y mínimo/redondeo aplicables; el límite por consulta no garantiza el gasto mensual. |
| AgentCore Runtime microVM v1 | US$0.0895/vCPU-h y US$0.00945/GB-h | Solo esa modalidad. La página también distingue v2 y otras modalidades; no asumir v1 o utilización constante sin comprobar la configuración efectiva. Bedrock se cobra aparte. |
| KMS | US$1/clave-mes base en los ejemplos | Referencia de un mes completo, más solicitudes/rotación aplicable. No es una estimación completa de todas las claves del proyecto ni el cargo observado de esta captura. |
| Cost Explorer API | US$0.01 por solicitud a la vista primaria | La consulta de costos puede generar un pequeño cargo posterior que todavía no aparece en este intervalo. No se activó granularidad horaria. |
| Bedrock | Precio según modelo, región/modalidad y tokens | No se fija un precio Nova a partir de un texto dinámico no verificado ni se trata todo el gasto Bedrock de la cuenta como Connectivity. |

Fuentes oficiales consultadas el 17 de noviembre de 2026: [Athena](https://aws.amazon.com/athena/pricing/), [AgentCore](https://aws.amazon.com/bedrock/agentcore/pricing/), [KMS](https://aws.amazon.com/kms/pricing/), [Cost Explorer](https://aws.amazon.com/aws-cost-management/aws-cost-explorer/pricing/), [Bedrock](https://aws.amazon.com/bedrock/pricing/). Las tarifas/listas no son una cotización contractual ni incluyen por sí solas impuestos, tráfico, descuentos, Vercel o dominio.

## Presupuestos autorizados y condición de avance

| Concepto | Límite acordado | Estado honesto |
|---|---:|---|
| Core | Objetivo US$10–30/mes | Planeación, no factura real ni corte automático. Atribución del proyecto y notificaciones pendientes. |
| Prueba OpenSearch | Máximo US$25 total | No se activa por esta revisión. Confirmación del Hito B, contador atribuible, avisos 50/80/100% y kill switch comprobado antes de gastar. |
| Backfill | Máximo US$15 una vez | No se ejecuta por esta revisión. Mismos prerrequisitos; no se declara >10Mfilas sin recibo reproducible. |

No debe cerrarse el control financiero de Hito A como verificado solo porque el total agregado actual sea pequeño. El siguiente paso es acordar y configurar atribución/avisos con destinos confirmados bajo el proceso de despliegue del responsable, verificar su entrega y medir costos de los flujos nuevos. Esta tarea deja esos controles sin cambios.

## Reproducción de lectura y cálculo

```sh
aws sts get-caller-identity --query '{Account:Account}'
aws ce get-cost-and-usage --region us-east-1 \
  --time-period Start=2026-11-01,End=2026-11-17 \
  --granularity MONTHLY --metrics UnblendedCost \
  --group-by Type=DIMENSION,Key=SERVICE \
  --filter '{"Not":{"Dimensions":{"Key":"RECORD_TYPE","Values":["Credit","Refund"]}}}' \
  --output json > /tmp/connectivity-cost-by-service.json
```

```python
import json
from decimal import Decimal
with open('/tmp/connectivity-cost-by-service.json') as stream:
    result = json.load(stream)
amounts = [Decimal(group['Metrics']['UnblendedCost']['Amount'])
           for window in result['ResultsByTime'] for group in window['Groups']]
print(sum(amounts))
```

Revisar la fecha UTC antes de repetir y adaptar el final exclusivo al último día completo. Mantener el resultado en un archivo local; no incorporar credenciales o datos de usuarios al repositorio. Las consultas de costos tienen su propio precio.
