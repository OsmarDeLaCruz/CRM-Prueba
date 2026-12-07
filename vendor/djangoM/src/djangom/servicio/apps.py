from django.apps import AppConfig

MODULO = "servicio"


def limitado(usuario) -> bool:
    """Si a este usuario le aplica el alcance por asignado: quien administra no lo tiene, y el ajuste lo apaga para todos.
    Se lee en cada consulta."""
    from djangom import permisos
    from djangom.conf import ajuste

    return bool(ajuste("SERVICIO_ALCANCE_POR_ASIGNADO", True)) and not permisos.puede(usuario, f"{MODULO}.administrar")


def alcance_por_asignado(usuario, qs):
    """El rol limitado ve lo asignado a él y, si puede tomar (`servicio.editar`, lo que pide `servicio.tomar`), la cola viva
    sin asignar; lo asignado a otra persona no."""
    from django.db.models import Q

    from djangom import permisos

    from .reloj import VIVOS

    if not limitado(usuario):
        return qs
    if not permisos.puede(usuario, f"{MODULO}.editar"):
        return qs.filter(asignado=usuario)
    return qs.filter(Q(asignado=usuario) | Q(asignado__isnull=True, estado__grupo__in=VIVOS))


def _del_contacto(request, contacto) -> dict:
    from .vistas import contexto_del_contacto

    return contexto_del_contacto(request, contacto)


class ServicioConfig(AppConfig):
    name = "djangom.servicio"
    label = "djangom_servicio"
    verbose_name = "Servicio"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.conf import ajuste

        nombre = ajuste("SERVICIO_NOMBRE", "Servicio")
        permisos.registrar_modulo(
            MODULO, nombre, url="djangom_servicio:lista", modelos=[self.get_model(m) for m in ("Ticket", "Estado", "Categoria", "PoliticaTiempo", "Comentario")],
        )
        permisos.registrar_alcance(self.get_model("Ticket"), alcance_por_asignado)
        if ajuste("SERVICIO_SECCION_CONTACTO", True):
            from djangom.contactos.secciones import registrar_seccion

            registrar_seccion(
                nombre, "djangom/servicio/del_contacto.html", clave="servicio", orden=30, permiso=f"{MODULO}.ver",
                contexto=_del_contacto,
            )  # fmt: skip
