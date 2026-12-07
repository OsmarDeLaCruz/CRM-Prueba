"""Actividades: tareas y recordatorios con fecha, responsable y estado sobre cualquier registro, con agenda personal.

Estado: en incubación (docs/dominio.md). Junta lo probado en dos CRM: cimejal (Tarea con su «siguiente paso»
encadenado, agenda por vencidas / hoy / mañana, resumen diario por correo una vez por día) y Creativo (Contacto: el
seguimiento con fecha y usuario sobre un cliente). Aquí la actividad cuelga de cualquier modelo por GenericFK, como la
bitácora de djangom.auditoria (object_id de texto: cabe una pk entera o un UUID).

App de Django (`djangom.actividades`, label `djangom_actividades`):

    INSTALLED_APPS = [..., "django.contrib.contenttypes", "djangom.permisos", "djangom.auditoria",
                      "djangom.periodo", "djangom.actividades"]
    urlpatterns = [path("actividades/", include("djangom.actividades.urls")), ...]

    from djangom.actividades import servicios
    with transaction.atomic():                      # (cada servicio abre la suya si no hay)
        tarea = servicios.crear(usuario, titulo="Llamar para confirmar", vence=hoy, objeto=cliente)
        siguiente = servicios.completar(tarea, usuario, "Confirmó", siguiente={"titulo": "Enviar contrato",
                                                                              "vence": manana})

    {% include "djangom/actividades/del_objeto.html" with objeto=cliente %}     (en la ficha del cliente)
    {% load djangom_actividades %}{% actividades_vencidas as n %}{% if n %}<b>{{ n }}</b>{% endif %}   (menú)

    python manage.py enviar_recordatorios [--dry-run] [--fecha AAAA-MM-DD]   (una vez al día, por cron)

Fechas: `vence` es un día (y `hora` opcional) en la zona horaria del proyecto; «vencida» es pendiente con `vence`
anterior a `timezone.localdate()`, nunca comparando contra la hora del servidor (UTC).

Permisos: el módulo «actividades» (ver, editar, administrar) se registra solo en `ready()`. Quien no administra ve
solo las suyas: las que tiene a su cargo y las que creó para otra persona.

Ajustes (`DJANGOM`):
- ACTIVIDADES_TIPOS: [(valor, etiqueta), …]; por defecto llamada, correo, reunión, visita, tarea y otro.
- ACTIVIDADES_TIPO_DEFECTO: el tipo con que abre el alta («tarea»; si no está en los tipos, el primero).
- ACTIVIDADES_PERMISOS: False para que el proyecto registre el módulo y su alcance por su cuenta (True).
- ACTIVIDADES_MODELOS: etiquetas «app.modelo» a los que se puede colgar una actividad (None: cualquiera que el
  usuario vea según djangom.permisos). Conviene fijarla: el texto del objeto queda en la actividad.
- ACTIVIDADES_URL_BASE: URL pública del sistema para los enlaces del correo («https://crm.ejemplo.mx»).
- ACTIVIDADES_APARTADO_VENCE_MIN: minutos tras los que un resumen «apartado» sin enviar se reintenta (30).
- ACTIVIDADES_PROXIMAS_MAX: cuántas próximas lista la agenda sin periodo (50; las demás, con un periodo).
- PLANTILLA_BASE: el marco de las páginas («djangom/base.html», de djangom.ui).
"""

_API = ("Actividad", "Estado", "RecordatorioEnviado")

__all__ = list(_API)


def __getattr__(nombre: str):
    if nombre in _API:
        from . import models

        return getattr(models, nombre)
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
