<template>
  <main>
    <a href="/">← Inicio</a>
    <h1>Datos y retención</h1>
    <section class="evidence">
      <p>Guardamos tu correo, configuración y pruebas de propiedad de hosts, tiempos de sondas, estado HTTP, IP pública seleccionada y evidencia de análisis. No guardamos cuerpos, cookies, credenciales ni cabeceras de respuesta. No añadas secretos a rutas de URL.</p>
      <p>Las sondas tienen cuotas por usuario y un presupuesto global estimado. La pausa detiene la nueva colección. El borrado de host o cuenta revoca el acceso y solicita la eliminación física en cola.</p>
      <p>La política elimina mediciones de más de 30 días mediante mantenimiento diario. Los archivos crudos, evidencias y cachés vencen a los 30 días, incluidas las áreas del sistema anterior; sus versiones antiguas, después de un día. Los resultados temporales de Athena vencen a los siete días y las versiones antiguas del almacén Iceberg, a los siete días. S3 nunca expira los archivos actuales de Iceberg: su limpieza corresponde al mantenimiento de tablas. Las versiones, snapshots y procesos de eliminación tienen plazos separados y asíncronos; no prometemos borrado instantáneo.</p>
      <p>Los trabajos pendientes pueden conservar preguntas hasta siete días. La recuperación de DynamoDB conserva siete días. Los respaldos del código no contienen los datos de tus sondas. No existe todavía una tabla de agregados de 90 días.</p>
      <p>El soporte y el contacto de abuso siguen pendientes de configuración. El acceso con Google está verificado para la audiencia de prueba autorizada; aún no está disponible para el público general.</p>
    </section>
  </main>
</template>
