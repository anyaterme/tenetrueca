# Reglas de puntos de TRUEC@

## Resultado local

Implementación del 1 de diciembre de 2026. Las tres operaciones ciudadanas toman el importe de la versión vigente de `FunctionalRule`. La versión 2 quedó activa en la base PostgreSQL de desarrollo `tenetrueca_db`.

| Operación | Clave permanente | Valor guardado en v1 | Movimiento con v2 | Evento |
| --- | --- | ---: | ---: | --- |
| Puntos de bienvenida | `puntos-registro` | 20 | +100 | Primera activación del registro público |
| Entrega de artículo | `puntos-deposito-base` | 10 | +100 | Aceptación física por el operario, incluido RAE/RAEE |
| Retirada de artículo | `coste-recogida-base` | 5 | −50 | Recogida física completada |

El valor almacenado es una magnitud positiva. El evento determina el signo. Las instalaciones nuevas arrancan en v1 con magnitudes 100, 100 y 50. Antes del cambio, los tres importes efectivos estaban definidos en el servicio de puntos. Los valores administrativos 20, 10 y 5 daban una imagen incorrecta del funcionamiento.

La reserva comprueba que el ciudadano tiene saldo suficiente. El coste aplicable corresponde a la versión vigente cuando se efectúa la recogida. El ciudadano conserva su saldo durante la reserva, incluso si la cancela. El campo de catálogo `ReusableObject.points_cost` se utiliza en datos demo y en Django Admin, y no interviene en el cargo por recogida. Las reglas de límites de publicaciones, reservas y plazo de recogida tienen fines operativos distintos y quedan fuera de esta sección.

El tag local anotado `pre-reglas-puntos-versionadas-20261201-7386ca8` identifica el commit `7386ca88a98bd9d865f1b5bd12315ae3bd0e2258`. El árbol Git estaba limpio al generar el tag. El trabajo se realizó en local.

## Versionado, permisos y auditoría

`configuration/point_rules.py` resuelve las versiones para el libro de puntos, la interfaz y el chatbot. Los eventos, las claves y el signo son parte del contrato de la aplicación. Administración puede cambiar la magnitud entre 1 y 32767, límite del campo de movimiento existente. El motivo es obligatorio. Al guardar, el servicio comprueba el permiso individual y la versión que el administrador abrió. Un importe idéntico conserva la versión. Una edición concurrente obsoleta devuelve HTTP 409 y ofrece volver a cargar el formulario.

Cada modificación cierra el periodo anterior y abre el siguiente en el mismo instante. El nuevo registro conserva su versión, autor, motivo y origen. `AuditEvent` registra los valores anterior y nuevo. Volver de 150 a 100 crea otra versión. El autor sigue siendo identificable tras desactivarse y su referencia está protegida frente al borrado. En las filas antiguas, la interfaz señala la falta de información histórica cuando no se conoce el responsable.

PostgreSQL impone una sola versión activa por clave y excluye los periodos solapados. Los disparadores protegen las versiones y el libro de movimientos frente a reescrituras y borrados. Al cerrar una vigencia, al finalizar la transacción PostgreSQL comprueba que existe una versión sucesora contigua. La actualización bloquea la clave de regla en exclusiva. Una operación que aplica puntos mantiene el bloqueo compartido hasta su confirmación. El importe, el evento y la fecha del movimiento se verifican contra la versión referenciada. Una configuración ausente, ambigua o inválida produce un error controlado y una incidencia en el registro de la aplicación.

La ruta **Backoffice → Configuración → Reglas de puntos** reutiliza el menú, los paneles y la gestión individual de Configuración. Los permisos son `configuration.access_configuration`, `configuration.view_point_rules` y `configuration.manage_point_rules`. La edición requiere los tres. La consulta del historial requiere acceso general y consulta. La comprobación se realiza en el servidor en cada petición. Las sesiones abiertas reflejan la revocación en su siguiente solicitud. Un superusuario puede gestionar los permisos del equipo desde la ficha individual de una cuenta elegible.

La migración registró seis concesiones individuales para las tres cuentas activas de Administración del entorno local. Las tres tienen acceso efectivo. Las altas posteriores siguen el procedimiento de autorización individual. Los enlaces a movimientos reutilizan el listado protegido de Django Admin. Solo aparecen para quienes pueden consultar ese modelo. El enlace de regla incluye sus movimientos históricos por motivo. El enlace de versión exige la referencia concreta.

## Movimiento y primera activación

`PointMovement` conserva importe, fecha, motivo, referencia de idempotencia, operación y la relación protegida `rule_version`. La clave permanente se obtiene de la versión. En la auditoría de creación también figuran la clave y el número de versión. El saldo sigue siendo la suma del libro. Los reintentos recuperan el movimiento original aunque la tarifa haya cambiado entre intentos.

El formulario crea una cuenta pública pendiente. La activación válida bloquea el usuario y el token, asigna el rol ciudadano, crea el movimiento y su auditoría y consume el token en una sola transacción. La confirmación muestra el importe del movimiento devuelto. Un error en el abono o su auditoría revierte la activación.

La creación manual desde Django Admin o desde la gestión de equipo, un primer acceso, el restablecimiento de contraseña, la reactivación y el cambio de centro carecen de un evento de alta pública. Una cuenta pendiente creada manualmente tampoco puede entrar en el circuito por un reenvío sin evidencia previa de registro. Se exige consentimiento y token de registro. Se comprueban el estado pendiente, el origen local y la ausencia de identidad externa, reconciliación o perfil interno. Las cuentas importadas o creadas por Administración conservan su comportamiento.

El backoffice desactiva cuentas o retira acceso de personal. El administrador técnico dispone de borrado en Django Admin sujeto a integridad referencial. Un movimiento protege su cuenta y evita borrarla para repetir el bono. Para cuentas todavía sin movimientos se aplican las demás referencias y restricciones. El correo y el NIF/NIE no vacío tienen unicidad sin distinción de mayúsculas. La garantía del bono es por cuenta.

## Migración y comprobación histórica

`configuration.0004_point_rules` incorpora metadatos, permisos y restricciones, cierra las versiones heredadas y registra la inicialización con origen de migración. Una cronología previa ambigua requiere revisión antes de continuar. La concesión de permisos tiene un evento de cierre único. `points.0002_rule_version` añade la relación opcional para los registros históricos y activa la validación de nuevos movimientos. `seed_demo` deja la inicialización de importes a las migraciones, lo que permite repetir la carga demo tras una edición administrativa.

La base de desarrollo contenía dos movimientos antes de migrar, una entrega de +100 y una recogida de −50. Después conserva esos dos importes, saldo agregado 50 y referencias de versión vacías en ambos. La migración no creó movimientos ni atribuyó versiones a esos asientos.

La consulta agregada de las 27 cuentas activas sin activación pública acreditada ni movimiento de bienvenida obtuvo los siguientes resultados.

| Evidencia local | Cuentas |
| --- | ---: |
| Identidad coincidente con `seed_demo`, sin marca de personal | 21 |
| Identidad coincidente con `seed_demo`, con marca de personal | 4 |
| Creación de cuenta documentada en la auditoría del backoffice | 2 |

Ninguna tenía consentimiento público registrado. La coincidencia de identidad con el generador demo es un indicio de procedencia. La auditoría de las otras dos acredita su origen. No se encontró evidencia que justificara un abono retroactivo.

## Portal, FAQ y chatbot

El formulario anuncia el bono vigente, el mensaje de activación confirma el abono efectivo y el historial lo identifica como **Puntos de bienvenida**. La portada explica la aceptación física y el momento del cargo. Los mensajes de una entrega ya realizada siguen siendo válidos después de un cambio de tarifa. La FAQ pública muestra los importes actuales en español o inglés.

Los textos editoriales y la normativa conservan su contenido. El listado administrativo advierte de posibles discrepancias en las FAQ publicadas. Cuando una respuesta editorial requiere revisión, la FAQ pública indica las cifras aplicables junto al texto. El chatbot utiliza el servicio de reglas para las cifras, actualiza el contexto de la FAQ de puntos reconocida y descarta datos cuantitativos que no puede validar. Las consultas de precio inequívocas pueden responderse con la regla aunque falte la FAQ correspondiente. El cambio no añade llamadas al proveedor de IA. Los corpus de evaluación e informes históricos conservan las cifras de sus escenarios.

Los detectores editoriales no sustituyen la revisión humana de prosa libre, imágenes o documentos oficiales. Si se modifica el importe, revisar también los materiales distribuidos fuera de la aplicación. Una migración hacia atrás que eliminara la atribución de versiones perdería trazabilidad. Para una corrección funcional se debe crear una nueva versión y conservar la historia.

## Validación manual local

1. Abrir `http://localhost:8082/backoffice/configuracion/reglas-puntos/` con una cuenta autorizada. Comprobar los tres importes, sus signos y el evento correspondiente.
2. Abrir el historial del bono. En esta instalación deben figurar la v1 con 20 y la v2 con 100, el cierre y la apertura en la misma fecha y el origen de la corrección.
3. Abrir **Ver movimientos** con una cuenta que tenga permiso para ese listado. Comprobar el filtro por motivo. Abrir el enlace desde una versión y comprobar el filtro por versión. Una cuenta con solo los permisos de reglas debe carecer de acceso al listado de ciudadanos.
4. Para ensayar una modificación, usar una base local de pruebas. Abrir la misma regla en dos pestañas, cambiar 100 a 150 con motivo en la primera y guardar la segunda. Debe aparecer el conflicto. Volver a cargar, cancelar o confirmar una nueva decisión.
5. Activar una cuenta ciudadana de prueba bajo la versión de 150, comprobar su mensaje y su movimiento. Devolver el importe a 100 con un nuevo motivo. El movimiento de 150 debe conservar su versión y su importe.
6. Comprobar la portada, la FAQ y el formulario con navegador español e inglés. Desactivar el permiso de consulta desde la ficha de equipo y volver a cargar la sección en la sesión ya abierta.

## Archivos principales

| Área | Rutas relativas a la raíz Git |
| --- | --- |
| Reglas y escritura de movimientos | `configuration/point_rules.py`, `configuration/models.py`, `points/services.py`, `points/models.py` |
| Migraciones | `configuration/migrations/0004_point_rules.py`, `points/migrations/0002_rule_version.py` |
| Activación | `accounts/services/registration.py`, `accounts/views.py` |
| Backoffice | `configuration/point_views.py`, `configuration/permissions.py`, `backoffice/views.py`, `templates/configuration/point_*.html`, `points/admin.py` |
| Portal y fuentes | `configuration/point_content.py`, `faq/views.py`, `chatbot/knowledge/sources/rules.py`, `chatbot/knowledge/full_faq.py`, `chatbot/knowledge/reviewed_faq.py` |
| Pruebas | `configuration/tests/test_point_rules.py`, `inventory/tests/test_rae.py`, `reservations/tests/test_workflow.py` y las suites existentes de registro, configuración y chatbot |


## Pruebas y comprobaciones

| Comprobación | Resultado |
| --- | --- |
| Suite Django previa al desarrollo, PostgreSQL 17 en Docker | 1.023 correctas |
| Suite Django final, PostgreSQL 17 en Docker, base temporal y migraciones reales | 1.037 correctas, cero omisiones |
| Suite complementaria SQLite en memoria | 976 correctas, 61 omisiones por requisitos de motor o migraciones |
| Pruebas JavaScript del proyecto | 59 correctas |
| Pruebas de utilidades de actualización | 14 correctas, incluida la de Gunicorn real en un contenedor desechable sin red |
| Widget en Chromium | 28 casos correctos, con siete tamaños, sesión anónima/autenticada y ES/EN |
| Listado, edición e historial de reglas en Chrome | Nueve combinaciones a 320, 390 y 1440 píxeles, sin desbordamiento horizontal ni controles fuera de la pantalla |
| Modelos frente a migraciones | `makemigrations --check --dry-run` sin cambios pendientes |

Las pruebas incluyen activaciones simultáneas, colisión entre dos editores, abono concurrente con una nueva versión, recogidas simultáneas, restauración de un importe y reversión tras fallar la auditoría. Se ensayó la migración desde el esquema anterior con una regla de 20, un movimiento histórico de 100 y cuentas ya creadas. Repetir la inicialización y la carga demo conservó tanto los importes elegidos como los permisos revocados. Las pruebas de la API del chatbot usaron proveedores simulados.

La ejecución final sobre PostgreSQL se realizó con `python -B manage.py test --settings=tenetrueca.test_postgres_settings` en el contenedor de la aplicación, conectado a una instancia temporal separada de la base local de desarrollo. Después se recargó Gunicorn y se comprobó por HTTP la salud del servicio, el formulario en ambos idiomas, la portada, la FAQ, los estilos y la redirección de visitantes anónimos al intentar acceder a la configuración.

Los cambios de tarifa se ensayaron en bases de prueba. En la base de desarrollo quedaron los importes iniciales aprobados. Esta validación local utilizó correo y proveedores de IA simulados para las pruebas funcionales. Cualquier adopción en otro entorno requiere una actuación independiente.
