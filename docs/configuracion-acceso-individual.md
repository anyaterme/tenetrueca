# Acceso individual a Configuración de TRUEC@

## Alcance y decisión de acceso

Configuración contiene la página de correo, que permite consultar y guardar SMTP, restablecer los ajustes y enviar un correo de prueba. Cada petición exige sesión autenticada, cuenta activa tanto en Django como en TRUEC@, pertenencia activa al equipo (`is_staff`), acceso ordinario al backoffice y pertenencia real al grupo Administración. El superusuario técnico también debe pertenecer a ese grupo para entrar en la sección del backoffice.

| Permiso asignado directamente en la ficha de usuario | Resultado |
| --- | --- |
| Ninguno o solo `manage_email_configuration` | Sección oculta y correo denegado |
| Solo `access_configuration` | Autorización general, sin opciones visibles mientras no haya ninguna funcionalidad autorizada |
| `access_configuration` y `manage_email_configuration` | La cuenta elegible ve el menú y puede gestionar el correo |

Ambos permisos pertenecen a la aplicación `configuration`. El modelo existente `EmailConfiguration` sirve de soporte para sus metadatos nativos. La decisión lee las asignaciones directas de la base en cada petición. La herencia de grupos y el privilegio implícito del superusuario de Django quedan fuera de esta comprobación.

La política está en `configuration/permissions.py`. Para añadir una funcionalidad, declarar su permiso nativo con un código único en la aplicación, incorporarlo a `FEATURE_PERMISSIONS`, identificar todas sus vistas con `@configuration_feature(...)` y condicionar su enlace a `can_use_configuration_feature`. El enlace padre debe apuntar a una opción disponible. Una ruta nueva en el espacio de nombres `configuration` queda cerrada hasta declarar su permiso. El control se ejecuta antes de las redirecciones operativas por centro o cambio de contraseña. Las personas sin sesión siguen el flujo de login. El motor de permisos del administrador nativo de Django conserva su comportamiento para los superusuarios.

## Conceder y revocar desde Equipo

Como superusuario, abrir **Equipo → ficha de la persona → Acceso**. Marcar o desmarcar **Acceso a la configuración del correo** y pulsar **Guardar acceso al correo**. La casilla aparece para cuentas activas del equipo con perfil Administración. Marcarla concede los dos permisos directos necesarios. Desmarcarla retira el permiso específico de correo y conserva el general de Configuración. El cambio se audita y se aplica en la siguiente petición de la persona.

## Conceder y revocar en el administrador nativo

1. Entrar en `/admin/` con una cuenta técnica de superusuario activa y abrir **Cuentas → Usuarios**. En esta versión, la facultad de administrar identidades se reserva al superusuario técnico. Los permisos ordinarios de Equipo siguen gestionándose en el backoffice.
2. Abrir la cuenta aprobada y verificar identidad, pertenencia al equipo, estado **Activa** y grupo **Administración**. Confirmar que la persona ya controla su cuenta y ha completado su incorporación.
3. En **Permisos de usuario**, seleccionar **Puede acceder a Configuración** y **Puede gestionar la configuración de correo**. Guardar. La sección está disponible en la siguiente petición. Para retirar solo correo, quitar su permiso específico. Para retirar toda la autorización, quitar ambos.
4. Revisar los eventos `configuration.permission.granted` y `configuration.permission.revoked` en el registro de auditoría. Cada fila identifica la cuenta por su ID, el permiso, la operación, el momento, el origen manual o automático y el actor cuando se conoce. La revocación automática incluye el motivo.
5. Verificar con la persona destinataria que puede acceder. Quien tenga exclusivamente el permiso general verá Configuración cuando exista al menos una opción que pueda usar.

La baja del equipo, la pérdida de Administración, la suspensión o la desactivación eliminan los permisos individuales. Una reactivación o la recuperación del perfil exige una nueva concesión. Las modificaciones de identidades y credenciales a través del administrador nativo son exclusivas del superusuario técnico. Los demás permisos de uso del backoffice se evalúan como antes. Para integraciones que modifiquen cuentas, usar guardado del modelo y operaciones sobre las relaciones nativas. Las actualizaciones SQL o masivas que omiten las señales de Django requieren un procedimiento explícito de revocación y auditoría.

## Preparación y despliegue

El punto de partida de la rama local `openai` quedó registrado con el tag anotado `pre-configuracion-acceso-individual-20261130`, commit `0240ab2856bac3f076381d9350cb6b817e1e7387`. El árbol versionado estaba limpio. El proyecto distribuye algunas migraciones históricas como artefactos de despliegue. Las dependencias incluyen `configuration.0002_emailconfiguration`, `core.0001_inclusive_role_names` y `audit.0001_initial`. Para una instalación vacía, incluir la cadena histórica completa en la imagen antes de ejecutar `migrate`.

1. Identificar las cuentas que cumplen los requisitos de Administración en el momento de la activación. El criterio aprobado es conceder ambos permisos directamente a todas ellas una sola vez. Las altas posteriores requieren asignación individual. Definir quién hará la asignación y verificar su acceso al administrador técnico. Revisar los permisos directos previos y las asignaciones por grupo, y registrar el inventario en un lugar de acceso restringido.
2. Programar una ventana de mantenimiento. Detener las escrituras de usuarios, grupos, permisos y procesos de aplicación. Conservar la imagen o revisión anterior, el paquete completo de migraciones, la configuración de despliegue y las claves necesarias para recuperar los valores cifrados. Custodiar las claves por separado.
3. Crear un respaldo PostgreSQL en formato personalizado con `pg_dump -Fc`, revisar su integridad y ensayar `pg_restore --exit-on-error --single-transaction` sobre una base separada. Registrar la versión, las migraciones aplicadas y el checksum. La copia local de desarrollo no sirve como copia de producción.
4. Con la nueva versión todavía fuera del tráfico público, ejecutar `python manage.py migrate --plan`, revisar y aplicar `python manage.py migrate --noinput` una sola vez. La migración `configuration.0003_individual_access` crea u obtiene ambos permisos antes de que actúe `post_migrate`, elimina sus asignaciones de todos los grupos, conserva los permisos individuales de cuentas elegibles y retira los de cuentas que ya no cumplen los requisitos. Registra esas revocaciones en auditoría. No concede permisos a personas. Los parámetros y las credenciales SMTP quedan fuera de la migración.
5. Mantener cerradas las escrituras de cuentas, perfiles y permisos. Desde la nueva versión y con la configuración de la base de destino, ejecutar la simulación.

   ```sh
   python manage.py initialize_configuration_access --dry-run
   ```

   La salida muestra cada cuenta elegible por ID y los permisos que le faltan. Revisar las cuentas y el total con el inventario del despliegue. Un usuario que ya tenga un permiso aporta solo una concesión pendiente. La simulación se puede repetir y deja intactos permisos y auditoría. También es el modo predeterminado al omitir las opciones.

6. Con el despliegue autorizado y la lista verificada, ejecutar el comando de aplicación. Sustituir `N` por el **número de concesiones pendientes** que mostró la simulación.

   ```sh
   python manage.py initialize_configuration_access --apply --expect-grants N
   ```

   El comando recalcula las cuentas elegibles y cancela la operación si cambia el total esperado. Un desacuerdo requiere revisar la nueva simulación. Mantener congeladas las escrituras hasta el final para conservar también la composición de la lista. La aplicación exige la migración `0003_individual_access` y comprueba que ningún grupo tenga asignado ninguno de estos permisos.

7. Revisar en auditoría un evento `configuration.permission.granted` por cada permiso añadido y un único evento de cierre `configuration.access.initialized`. El cierre identifica el comando y contiene `eligible_accounts` y `new_grants`. Un fallo antes del cierre revierte tanto las concesiones como su auditoría y permite reintentar. En PostgreSQL, dos ejecuciones simultáneas se serializan mediante un bloqueo del grupo Administración. El bloqueo coordina el comando y las asignaciones se guardan en la ficha de cada persona.
8. Comprobar con una cuenta autorizada el acceso a **Configuración → Correo electrónico** antes de abrir el tráfico. Tras el cierre, volver a invocar el comando, incluso con `--apply`, informa «Inicialización ya cerrada» y realiza cero concesiones. Después, los superusuarios gestionan el acceso individual al correo desde Equipo o desde el administrador nativo. El despliegue remoto requiere autorización expresa.

El cierre queda registrado incluso si todas las cuentas ya tenían ambos permisos o si el despliegue tiene cero cuentas elegibles. Para reconocer una asignación histórica completa, verificar su auditoría y usar `--apply --expect-grants 0` para exigir que el cierre requiera cero concesiones. Si ya se practicaron revocaciones sobre una instalación histórica sin cierre, conservar esas decisiones y revisar el historial antes de intervenir. El comando es una operación explícita de despliegue. Las migraciones, el arranque y las altas del equipo no lo invocan.

## Reversión

**Para recuperar exactamente el estado previo**, congelar escrituras y conservar una copia de la base actual y de los eventos posteriores. Restaurar el respaldo anterior en una base vacía separada y comprobar migraciones, usuarios, asignaciones directas y de grupo. Preparar la imagen anterior con los archivos históricos de migración tomados del mismo respaldo. Verificar el commit del tag con `git rev-parse 'pre-configuracion-acceso-individual-20261130^{commit}'`. Arrancar esa imagen contra la base restaurada, verificar acceso y correo con un backend de prueba, y conmutar solo tras la validación. La restauración completa devuelve también el resto de los datos al instante de la copia. Si hubo escrituras posteriores, conciliarlas antes de la conmutación.

**Para revertir únicamente esta migración**, mantener las escrituras congeladas y usar el código nuevo para ejecutar `python manage.py migrate configuration 0002 --plan` y después `python manage.py migrate configuration 0002`. El paso inverso elimina el permiso general y sus asignaciones. Los permisos específicos directos que sigan existiendo permanecen. Las concesiones antiguas por grupo y las revocaciones individuales ya efectuadas deben reconstruirse desde el inventario o la copia anterior si se quiere reproducir exactamente la política previa. Los eventos de auditoría, incluido el cierre de inicialización, permanecen en una reversión selectiva. Conservar el cierre en copias, restauraciones y políticas de retención. El administrador nativo protege el cierre frente al borrado individual y por lote. Si se restaura una copia anterior al cierre, conciliar primero las concesiones y revocaciones posteriores antes de decidir cómo volver a activar el acceso. Verificar también los permisos específicos concedidos después del despliegue para evitar acceso residual bajo la política anterior. Solo después, arrancar el código del tag con sus migraciones históricas. Su señal `post_migrate` vuelve a conceder correo a Administración cuando se ejecutan migraciones. Verificar el resultado antes de abrir el acceso.

## Archivos del desarrollo

| Área | Archivos |
| --- | --- |
| Política y aplicación por petición | `configuration/permissions.py`, `configuration/middleware.py`, `configuration/views.py`, `tenetrueca/settings.py` |
| Permisos, ciclo de vida y auditoría | `configuration/models.py`, `configuration/apps.py`, `configuration/lifecycle.py`, `configuration/migrations/0003_individual_access.py`, `accounts/models.py` |
| Administración y equipo | `accounts/admin.py`, `backoffice/services.py`, `backoffice/views.py` |
| Navegación e idiomas | `accounts/context_processors.py`, `templates/layouts/backoffice.html`, `configuration/locale/en/LC_MESSAGES/django.po` y su catálogo compilado `django.mo` |
| Pruebas | `configuration/tests/test_individual_access.py`, `configuration/tests/test_access_migration.py`, `configuration/tests/test_email_configuration.py`, `backoffice/tests/test_operational_scope.py` |
| Inicialización de despliegue | `configuration/management/commands/initialize_configuration_access.py`, `configuration/tests/test_initialize_configuration_access.py`, `audit/models.py`, `audit/admin.py` |
| Distribución y operación | `.gitignore`, `docs/configuracion-acceso-individual.md` |

## Validación local en Docker

Las pruebas se ejecutaron desde el contenedor activo `tenetrueca_app` con el ejecutor de Django, migraciones históricas habilitadas y correo en memoria. Para SQLite se usó el siguiente comando.

```sh
docker exec tenetrueca_app python manage.py test --settings=tenetrueca.test_migration_settings --verbosity=0
```

Para PostgreSQL se utilizó el servidor activo de desarrollo como servidor de pruebas. El ejecutor crea y elimina una base independiente con un nombre aleatorio. El siguiente comando reproduce la ejecución sin imprimir las credenciales de conexión.

```sh
docker exec -i tenetrueca_app python - <<'PY'
import os
import sys
from uuid import uuid4

os.environ['DJANGO_SETTINGS_MODULE'] = 'tenetrueca.test_migration_settings'
sys.argv = ['manage.py', 'test', '--verbosity=0']

from tenetrueca import settings as local, test_migration_settings as isolated

config = dict(local.DATABASES['default'])
assert config['ENGINE'] == 'django.db.backends.postgresql'
config['TEST'] = {'NAME': 'test_config_' + uuid4().hex}
isolated.DATABASES = {'default': config}

from django.core.management import execute_from_command_line

execute_from_command_line(sys.argv)
PY
```

La copia local previa está en `backups/pre-configuracion-acceso-individual-20261130/`, un nivel por encima del repositorio de la aplicación. Se restauró `antes.dump` en una base temporal del PostgreSQL activo y se verificaron 62 entradas en el historial de migraciones. El archivo `migraciones.tar.gz` contiene los 67 archivos Python del historial local. Los hashes SHA-256 permiten comprobar la integridad de ambas copias.

| Archivo | SHA-256 |
| --- | --- |
| `antes.dump` | `0c9f5d74f92146b5e3e2484cd58e76c7d8c6a7736ceb0d8ad140ed8b7c858ab0` |
| `migraciones.tar.gz` | `97e1eb6df10795d0eb89bfa722957ae433fa98d50bd0f628ae3bb7a5614b31af` |

La revisión local de permisos de identidad encontró dos superusuarios activos y cuatro cuentas staff activas adicionales. Ninguna de esas cuatro tenía permisos directos o heredados de alta, modificación o eliminación de usuarios o grupos en el administrador nativo. La revisión fue agregada y de solo lectura. El 30 de noviembre de 2026 se aplicó en desarrollo la autorización inicial aprobada. Las tres cuentas elegibles de Administración recibieron ambos permisos directos. La migración y las seis concesiones se confirmaron en una transacción. La auditoría registró el origen manual de la operación de consola, sin atribuirla a un usuario de Django. Una segunda conexión confirmó el acceso de las tres cuentas y la ausencia de permisos de Configuración por grupo. Al incorporar el comando, la simulación indicó tres cuentas elegibles y cero concesiones pendientes. Se registró el cierre con `--apply --expect-grants 0` y se comprobó que las seis filas de permisos y sus seis eventos de concesión se conservaron. Una nueva simulación reconoció el cierre.

| Validación final | Resultado |
| --- | --- |
| Suite completa con PostgreSQL y migraciones reales | 1002 pruebas aprobadas |
| Suite completa con SQLite y migraciones reales | 958 aprobadas, 44 omitidas, 0 fallos |
| Comando de inicialización | Nueve pruebas en PostgreSQL cubrieron simulación, selección, auditoría, cierre, concurrencia, revocación posterior y reversión transaccional |
| Coherencia de modelos y migración | `makemigrations configuration --check --dry-run` sin diferencias |
| Base de desarrollo tras la autorización inicial | `0003_individual_access` aplicada, tres cuentas con acceso efectivo y seis concesiones individuales auditadas |

La matriz de autorización, el menú en español e inglés, las peticiones directas y AJAX, la revocación durante una sesión abierta, la gestión desde Equipo y el administrador nativo, el ciclo de baja, la auditoría y las transiciones de migración están cubiertos por pruebas automatizadas. Los envíos se simularon. La ficha nativa se adaptó para aceptar cuentas sin nombre de usuario, válidas en TRUEC@, al guardar sus permisos.
