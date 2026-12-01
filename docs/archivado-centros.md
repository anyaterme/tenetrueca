# Archivado y traslado de puntos limpios en TRUEC@

## Entrega local

Administración puede retirar de la operativa un punto limpio y transferir sus recursos abiertos a otro centro. La acción está en **Backoffice → Puntos limpios → Archivar y trasladar**. El estado Archivado es permanente en las interfaces ordinarias. Los centros temporalmente inactivos conservan su tratamiento anterior.

El tag local anotado `pre-archivado-puntos-limpios-20261201` apunta a `28261185b9d6174895b5deb397c722f89ec32b13`. Se creó antes de editar, a partir de una instantánea del árbol de trabajo de la rama `openai`, que ya contenía cambios de RAEE y permisos individuales. La instantánea incluye los archivos pendientes que Git permite versionar. El índice y la rama de desarrollo conservaron su estado.

## Permisos y flujo de trabajo

La cuenta debe estar activa, pertenecer al equipo y al grupo **Administración** y tener concedido individualmente el permiso **Puede archivar y trasladar puntos limpios**. La migración inicial concede el permiso a los administradores que cumplen esos criterios y registra un evento por cuenta. Un superusuario técnico puede concederlo o revocarlo en Django Admin, en los permisos individuales del usuario. El asistente consulta la concesión directa, incluso para superusuarios. La consulta del histórico sigue el permiso existente de consulta de centros y los apartados de ciudadanos y personal respetan sus respectivos permisos.

1. Seleccionar un destino distinto, activo y operativo. Si falta otro centro disponible, la pantalla explica por qué no puede continuar.
2. Revisar el impacto sobre inventario, publicaciones, reservas, ciudadanos y personal. La opción inicial desactiva las asignaciones del origen. El traslado de roles requiere elegirlo expresamente. Un conflicto de Gestión se identifica antes de la confirmación.
3. Introducir un motivo y marcar las dos confirmaciones relativas al traslado físico y al archivado definitivo. **Archivar y trasladar** abre la ficha histórica con el resultado, los recuentos, el centro de destino y el informe de auditoría.

El histórico permite buscar por nombre o dirección y filtrar por destino y fechas. La ficha distingue el primer destino y el que se alcanza siguiendo la cadena de traslados. Incluye inventario conservado, artículos y propuestas trasladados, propuestas finalizadas, inspecciones, recogidas, reservas cerradas, operaciones RAEE, ciudadanos y asignaciones. Las listas tienen paginación. El informe identifica el evento de auditoría, el responsable, el motivo, las confirmaciones, la decisión sobre el personal, los identificadores, las fechas de caducidad anteriores y nuevas y el estado agregado de los avisos.

## Tratamiento de datos

| Registro | Traslado y evidencia |
| --- | --- |
| Inventario activo | Se actualiza el centro de la misma fila y se libera la ubicación interna. Se conservan referencia, propietario, fotografías, validación e historial. El inventario finalizado queda asociado a su centro. |
| Publicaciones | Se asigna explícitamente el destino operativo a los expedientes abiertos, también con cuentas suspendidas. El envío original y las decisiones se conservan en su auditoría. Las solicitudes cerradas sin inventario conservan la asignación que tenían al archivar. Esa asignación documenta el momento del cierre. |
| Ciudadanos | Los ciudadanos activos cambian de punto habitual. Las cuentas inactivas o suspendidas conservan su asociación. Al reactivarlas, se sigue la cadena de traslados y se comprueba que el último centro esté operativo. Si está temporalmente cerrado, debe seleccionarse un centro disponible. |
| Reservas | Se mantienen la fila, referencia pública, QR y fecha de creación. El nuevo vencimiento corresponde al instante registrado del archivado más siete días. Una reserva ya vencida se cierra con el proceso de caducidad en el origen. Las recogidas completadas conservan su centro real. |
| Personal | Las asignaciones del origen se desactivan. Si se autoriza trasladarlas, se conserva el rol y se reutiliza la asignación del destino si ya existía. El informe conserva los identificadores de origen y destino. Las cuentas mantienen su estado. |
| RAEE | Los expedientes abiertos siguen en el destino. La recepción física conserva su centro e inspección. El inventario recibido y pendiente de ir a planta puede trasladarse. Recepción permite registrar la entrega efectiva en planta, con evento y estado final. Los RAEE finalizados permanecen en el histórico y continúan excluidos de intercambio y reservas. |
| Puntos | El traslado no genera movimientos. La recepción aceptada y la recogida efectiva siguen utilizando sus servicios habituales. |
| Directorio público y asistente | El archivado retira el centro de la consulta pública compartida por el mapa, el directorio y las fuentes de centros del chatbot. El catálogo y los selectores siguen sus criterios de actividad y disponibilidad. |

## Esquema, auditoría y concurrencia

Las migraciones versionadas son `locations.0004_center_archive`, `locations.0005_archive_permission`, `publications.0003_center_archive`, `reservations.0003_center_archive` y `catalog.0009_center_archive`.

- `RecyclingCenter.archived_at` distingue el archivo de la inactividad. Una restricción de base de datos exige que un centro archivado esté inactivo. Django Admin impide el borrado físico de centros.
- `CenterArchive` conserva una operación por origen, con claves protegidas, su propio informe y un enlace protegido al evento de auditoría. Los identificadores de los recursos trasladados quedan en la instantánea aunque vuelvan a cambiar de centro.
- `Publication.routed_center` conserva la asignación explícita después de un cierre. `Reservation.closed_center` identifica el centro de cancelación o caducidad. Para datos anteriores, la migración utiliza evidencias de cierre enlazadas a la reserva por su identificador público. Ante evidencias ausentes o contradictorias, la presentación indica «Sin constancia».
- `ReusableObject` admite el estado de transferencia RAEE finalizada. Los registros anteriores mantienen su estado. Si un traslado a planta se hizo físicamente y quedó sin registrar, el personal debe contrastarlo antes de confirmar el cierre.
- `ArchiveNotice` conserva una comunicación por operación y ciudadano, con control de intentos, error y fecha de envío.

El servicio adquiere un bloqueo transaccional exclusivo de PostgreSQL para el archivado. Los flujos de escritura afectados adquieren el bloqueo compartido antes de tomar sus bloqueos de filas. Pueden operar en paralelo entre sí. Una vez adquirido el bloqueo de archivado, se verifican el permiso vigente, el origen, el destino, las reservas y el conjunto de recursos. La firma de la vista previa está ligada al usuario, centros y decisión sobre personal. Se coteja una huella de identificadores, estados, asignaciones, inspecciones, vencimientos y datos relevantes de los centros. Si cambian, el administrador debe revisar el nuevo resumen.

El archivado, el movimiento de registros, el evento y la cola de avisos se confirman en una transacción. El origen único y la firma permiten devolver el mismo resultado ante una confirmación repetida. La protección de concurrencia cubre los servicios de la aplicación. Una intervención externa con SQL directo necesita su propia coordinación. No se ha hecho una prueba de carga con volúmenes de producción.

## Comunicaciones y seguimiento

El correo agrupa, según corresponda, el nuevo centro habitual, artículos pendientes, reservas, dirección, horario, fecha límite y validez del QR. Usa la configuración de correo del proyecto, la preferencia de idioma y las plantillas ES/EN. La entrega se inicia tras el commit. Los fallos quedan en la cola y se pueden consultar en el informe.

Para reintentar los correos pendientes de una operación, sustituir 42 por su identificador en este comando.

```sh
docker exec tenetrueca_app python manage.py retry_archive_notices --archive 42
```

El comando sin filtro revisa todas las operaciones. Se puede ejecutar desde el programador existente. La combinación de fila única, bloqueo, estado de envío y Message-ID estable evita repetir correos que ya constan como enviados. SMTP puede aceptar un correo y perder la confirmación antes de que la aplicación persista el resultado. Ante una interrupción de ese tipo, conviene contrastar el Message-ID con los registros del proveedor antes del reintento. La validación usó el backend de correo de pruebas.

## Validación manual en local

1. Utilizar una base de pruebas con centros ficticios A, B y C, una cuenta de Administración con permiso individual y un ciudadano. Comprobar que una cuenta sin el permiso no puede abrir el asistente.
2. Crear una publicación en revisión, otra aprobada, un artículo de intercambio recibido con reserva y un RAEE recibido. Guardar el QR, la referencia de inventario, la fecha de caducidad y el saldo.
3. Abrir el asistente para A y elegir B. Revisar los grupos y probar ambas políticas de personal en operaciones independientes. En otra sesión, modificar una de las reservas antes de confirmar y verificar que el asistente solicita una nueva revisión.
4. Confirmar únicamente para el centro ficticio. Revisar la ficha de A, los registros conservados, el informe y la ubicación en B. Comparar los puntos y probar el QR original con personal autorizado en B. El descuento se produce al retirar el artículo.
5. Archivar el centro ficticio B hacia C y reactivar una cuenta suspendida de A. Verificar el destino actual C y ambos informes históricos. Comprobar también el mapa, catálogo, filtros operativos y seguimiento RAEE.
6. Para revisar el correo, usar el backend local de pruebas. Las pruebas automatizadas ejercitan el fallo y el reintento sin contactar con ciudadanos.

Las capturas con datos ficticios están en [la carpeta de capturas](archivado-centros/). Incluye destino, impacto, confirmación, histórico y ficha en escritorio, y confirmación e histórico en móvil.

## Despliegue futuro y recuperación

La base Docker local recibió las cinco migraciones. Se verificaron las identidades y los indicadores de actividad de los centros, el número de movimientos y su suma antes y después. La tabla de archivados quedó vacía y quedaron auditadas tres concesiones individuales de permiso.

Tras aprobar y publicar la revisión de código que corresponda, utilizar el **actualizador completo** del proyecto. El script comprueba el árbol del servidor, detiene aplicación y worker, guarda copia de PostgreSQL y archivos, actualiza código, reconstruye, comprueba y ejecuta migraciones, recoge estáticos y vuelve a arrancar los servicios. Desde la raíz de instalación, el ejecutable del repositorio es `bash app/deploy/update.sh`. Confirmar la copia recuperable y la revisión prevista antes de iniciar el mantenimiento.

Comprobar el esquema y la configuración tras el futuro despliegue con estos comandos.

```sh
docker exec tenetrueca_app python manage.py showmigrations locations catalog publications reservations
docker exec tenetrueca_app python manage.py migrate --check
docker exec tenetrueca_app python manage.py check
```

Comprobar portada, catálogo y mapa, la nueva pestaña Histórico y el acceso al primer paso del asistente con una cuenta autorizada. Estas comprobaciones pueden realizarse sin confirmar ningún archivado.

El tag permite inspeccionar o recuperar el **código** previo. Antes del primer archivado puede revertirse el despliegue con la revisión y copia compatibles, revisando las concesiones iniciales. Una vez ejecutado un archivado, el tag por sí solo no recupera centros, ubicaciones, reservas, asignaciones, correos ni movimientos posteriores. La migración de permisos incorpora una comprobación que detiene su reversión cuando ya hay traslados. Para recuperar datos, detener escrituras, conservar una copia del estado actual, restaurar una copia consistente de PostgreSQL y archivos en un entorno aislado, y conciliar operaciones posteriores, entregas físicas, puntos y avisos emitidos antes de autorizar la recuperación. Los mensajes ya entregados y los movimientos físicos requieren coordinación operativa.

## Resultados de validación

| Comprobación | Resultado local |
| --- | --- |
| Suite completa de Django en PostgreSQL y Docker | 1023 pruebas superadas, incluidas 17 específicas del archivado. |
| JavaScript | 59 pruebas superadas. |
| Actualizadores | 14 pruebas superadas, incluida la prueba opcional con Gunicorn real en un contenedor desechable sin red. |
| Migraciones y comprobaciones de Django | Cinco migraciones aplicadas, sin migraciones pendientes, sin diferencias de modelos y sin incidencias en el chequeo del sistema. |
| HTTP local | Tras recargar la aplicación, localhost:8082 devolvió 200 en salud, portada, catálogo y CSS de centros. Histórico y asistente redirigieron al inicio de sesión al acceder sin autenticar. |
| Interfaz | Cinco pantallas renderizadas con datos ficticios en Chrome a 320, 390 y 1440 px, sin desbordamiento horizontal. Siete capturas guardadas. |
| Servicios externos | Pruebas de chatbot con proveedores simulados y correos de prueba en memoria. |

Los casos específicos cubren centro vacío, ciudadanos activos y suspendidos, reactivación A → B → C, publicaciones abiertas y cerradas, artículos reservados, QR original en destino, puntos, reservas caducadas y canceladas, las dos decisiones de personal, deduplicación y conflictos de Gestión. Cubren RAEE pendientes, recibidos y finalizados, las fuentes públicas de centros del chatbot, los permisos por URL y perfil, destinos inválidos, el último centro, el borrado físico en Django Admin y los filtros del histórico. Comprueban también rollback, cambio de identidad con recuentos iguales, doble confirmación, correos y reintentos. Las carreras reales en PostgreSQL incluyen recepción, creación de reserva, recogida, cambio de centro habitual, confirmaciones simultáneas y archivados en direcciones opuestas.

## Archivos modificados o añadidos

Inventario respecto al tag de partida, incluidos los elementos nuevos de este desarrollo. Los materiales y las capturas se encuentran al final del conjunto correspondiente.

- `.gitignore`
- `accounts/admin.py`
- `accounts/models.py`
- `accounts/services/magic_link.py`
- `accounts/services/registration.py`
- `accounts/views.py`
- `assistant/preparations.py`
- `audit/admin.py`
- `backoffice/rae.py`
- `backoffice/services.py`
- `backoffice/views.py`
- `catalog/admin.py`
- `catalog/migrations/0009_center_archive.py`
- `catalog/models.py`
- `chatbot/staging_migrations.json`
- `core/permissions.py`
- `docs/archivado-centros.md`
- `docs/archivado-centros/confirmacion-1440.png`
- `docs/archivado-centros/confirmacion-390.png`
- `docs/archivado-centros/destino-1440.png`
- `docs/archivado-centros/ficha-1440.png`
- `docs/archivado-centros/historico-1440.png`
- `docs/archivado-centros/historico-390.png`
- `docs/archivado-centros/impacto-1440.png`
- `inventory/models.py`
- `inventory/services.py`
- `inventory/views.py`
- `locations/admin.py`
- `locations/archive.py`
- `locations/archive_mail.py`
- `locations/archive_views.py`
- `locations/locale/en/LC_MESSAGES/django.mo`
- `locations/locale/en/LC_MESSAGES/django.po`
- `locations/locking.py`
- `locations/management/commands/retry_archive_notices.py`
- `locations/management/commands/seed_public_centers.py`
- `locations/migrations/0004_center_archive.py`
- `locations/migrations/0005_archive_permission.py`
- `locations/models.py`
- `locations/permissions.py`
- `locations/test_archive.py`
- `locations/urls.py`
- `locations/views.py`
- `moderation/services.py`
- `moderation/views.py`
- `operations/admin.py`
- `operations/models.py`
- `publications/migrations/0003_center_archive.py`
- `publications/models.py`
- `publications/views.py`
- `reservations/migrations/0003_center_archive.py`
- `reservations/models.py`
- `reservations/services.py`
- `reservations/views.py`
- `static/css/locations.css`
- `templates/accounts/dashboard.html`
- `templates/backoffice/rae_detail.html`
- `templates/backoffice/rae_list.html`
- `templates/inventory/reception_detail.html`
- `templates/locations/archive_counts.html`
- `templates/locations/archive_detail.html`
- `templates/locations/archive_email.html`
- `templates/locations/archive_history.html`
- `templates/locations/archive_report.html`
- `templates/locations/archive_tabs.html`
- `templates/locations/archive_wizard.html`
- `templates/locations/manage_list.html`
- `templates/locations/staff_base.html`
- `templates/moderation/queue.html`
- `templates/reservations/detail.html`
- `templates/reservations/list.html`
- `templates/reservations/pickup_scan.html`
