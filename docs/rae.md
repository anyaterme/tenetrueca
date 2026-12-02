# Categoría RAEE en TRUEC@

## Entrega y puntos

La categoría activa RAEE se puede elegir en el formulario de publicación. El ciudadano ve el aviso de transferencia antes de enviar el artículo y en el detalle de la propuesta pendiente. El personal revisa la propuesta y puede aprobarla, pedir cambios o rechazarla. El operario comprueba físicamente la entrega aprobada y deposita el artículo aceptado en el contenedor de RAEE para su traslado a la planta de transferencia.

La aceptación guarda el destino de la entrega, la inspección, la operación y el movimiento por el importe vigente de la regla de entrega en una sola transacción. El bloqueo de la publicación, la recepción aceptada única y la referencia única del abono permiten repetir una confirmación. El formulario identifica el último intento visto por el operario para distinguir una retransmisión de una nueva inspección tras un rechazo.

La categoría tiene un destino para las publicaciones futuras. El inventario conserva el destino efectivo de cada entrega. El estado operativo «Recibido para transferencia» describe el momento de la recepción. El catálogo y las reservas comprueban también el destino guardado y las categorías del objeto y de la publicación. La ficha privada, la inspección, el registro de depósitos y los movimientos de puntos permiten reconstruir la entrega.

El ciudadano puede corregir la categoría en borradores y propuestas devueltas. El personal autorizado puede corregir una propuesta pendiente por las vías de edición existentes. Un cambio de destino tras la aprobación requiere devolver la propuesta a revisión. Tras la aceptación quedan protegidas la publicación, su categoría y el destino de la entrega. La moderación asistida recibe la clasificación final y aplica los criterios de recepción. El personal conserva la decisión cuando hay incidencias.

## Textos pendientes de aprobación

El aviso provisional en español está en la etiqueta de plantilla de publicaciones. Su traducción inglesa se mantiene en el catálogo gettext de la misma aplicación. Tras un cambio, actualizar el original y la traducción y recompilar el fichero MO. El cliente debe aprobar ambas versiones y la formulación de las FAQ antes de comunicar el nuevo procedimiento.

| FAQ oficial que revisar | Adaptación propuesta para validación editorial |
| --- | --- |
| ¿Cómo añado un producto? | Describir el flujo común hasta la entrega. Explicar que el operario dirige un RAEE al contenedor de transferencia y que solo los objetos de intercambio pueden quedar disponibles para otra persona. |
| ¿Qué productos puedo llevar al centro TRUEC@? / ¿Qué productos NO puedo llevar al centro TRUEC@? | Explicar por separado la recepción para transferencia y el intercambio. Conciliar con el cliente el texto actual sobre aparatos eléctricos, pequeños y grandes electrodomésticos y las demás restricciones existentes. |
| ¿Cómo consigo puntos? | Aclarar que el abono por objeto depende de la aceptación física. Registrar la propuesta y superar la revisión inicial son pasos previos al abono. |
| ¿Dónde puedo intercambiar mis productos? / ¿Cómo reservo un objeto? | Aclarar la diferencia de contenedor y que solo se pueden reservar los objetos disponibles de intercambio. |

La edición se hará en las FAQ oficiales publicadas. Tras aprobar el contenido ES/EN, revisar las correspondencias de fuentes y respuestas de `chatbot/knowledge/reviewed_faq.py`, el protocolo `chatbot/full_faq_protocol.py` y la interpretación de aparatos en `chatbot/full_faq_admission.py`. Actualizar las referencias de revisión y el corpus de evaluación que corresponda a esas FAQ. Probar preguntas sobre entregar, publicar, intercambiar y reservar, en ambos idiomas y con la FAQ despublicada o revisada. El filtro de categorías públicas ya excluye los destinos de transferencia de los enlaces del asistente. El aviso de la interfaz y esta propuesta editorial quedan fuera de las fuentes de respuesta.

## Despliegue propuesto

1. Obtener aprobación de la funcionalidad y de los textos para su puesta en servicio. Probar la misma versión de la web y del worker en preproducción sobre una copia de la base. Comprobar que el servidor conserva las migraciones históricas locales, incluida `catalog.0005_favorite`, y revisar si existe una categoría previa cuyo nombre o slug coincida con la denominación anterior RAE o con RAEE.
2. Utilizar el despliegue completo con la copia de seguridad de base de datos, configuración y archivos. Con la web y el worker detenidos, revisar `python manage.py migrate --plan`. `catalog.0006_rae_destination` incorpora el esquema con valor inicial de intercambio. `catalog.0007_seed_rae` crea la categoría o detiene el proceso si hay una coincidencia ambigua que pueda reclasificar datos históricos. `catalog.0008_rename_rae_to_raee` actualiza el nombre y el slug de esa misma categoría y conserva las referencias de las entregas.
3. Aplicar las migraciones, comprobar `python manage.py migrate --check`, recoger estáticos y arrancar la web y el worker con la misma versión. Comprobar salud, selector de categorías, aviso y filtros de catálogo. Validar el circuito de puntos con datos de prueba en preproducción.

## Reversión

Con los servicios detenidos y una copia verificada, revisar `python manage.py migrate catalog 0005_favorite --plan`. Si la categoría está sin usar, ejecutar esa reversión **con el código nuevo disponible**, restaurar la versión anterior de la web, del worker y de los estáticos y comprobar la salud del servicio. Para revertir únicamente el cambio de denominación, el destino de migración es `catalog.0007_seed_rae`.

Si existen propuestas o entregas RAEE, la migración bloquea la retirada de sus campos. Conservar el esquema y las protecciones de visibilidad, desactivar la categoría para nuevas altas si procede y preparar una corrección hacia delante. Una restauración integral desde copia requiere acordar cómo conservar o conciliar la actividad posterior, incluidas las entregas y los puntos.

## Archivos de la entrega

Las rutas siguientes parten de la raíz del repositorio Django.

| Área | Archivos |
| --- | --- |
| Categorías y catálogo | `catalog/models.py`, `catalog/admin.py`, `catalog/views.py`, `catalog/migrations/0006_rae_destination.py`, `catalog/migrations/0007_seed_rae.py`, `catalog/migrations/0008_rename_rae_to_raee.py` |
| Publicaciones | `publications/models.py`, `publications/views.py`, `publications/templatetags/__init__.py`, `publications/templatetags/publication_destinations.py`, `publications/locale/en/LC_MESSAGES/django.po` y su `django.mo` |
| Formularios y presentación | `templates/publications/_transfer_notice.html`, `preparation_review.html`, `publication_detail.html`, `publication_form.html` y `publication_list.html` en el mismo directorio. En `static/js/`, `publication_destination.js`, `preparation_review.js` y `publication_form.js` |
| Revisión | `assistant/forms.py`, `assistant/preparations.py`, `assistant/rules.py`, `assistant/services.py`, `assistant/snapshots.py`, `moderation/recommendations.py`, `moderation/services.py`, `templates/moderation/detail.html` y `templates/moderation/queue.html` |
| Recepción, operaciones y reservas | `inventory/admin.py`, `inventory/forms.py`, `inventory/services.py`, `inventory/views.py`, `templates/inventory/reception_detail.html`, `templates/inventory/reception_queue.html`, `operations/admin.py`, `reservations/models.py`, `reservations/services.py`, `reservations/views.py` |
| Pruebas | `assistant/tests/test_preanalysis.py`, `catalog/tests/test_rae_migration.py`, `core/tests/test_seed_demo.py`, `inventory/tests/test_rae.py`, `moderation/tests/test_recommendations.py`, `publications/tests/js/test_transfer_notice.cjs` |
| Distribución y documentación | `.gitignore` permite versionar las migraciones y este documento. `chatbot/staging_migrations.json` incorpora sus huellas para el control de integridad en preproducción. `docs/rae.md` contiene la propuesta editorial y el procedimiento de despliegue y reversión. |
