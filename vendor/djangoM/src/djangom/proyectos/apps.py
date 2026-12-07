from django.apps import AppConfig

MODULO = "proyectos"


def _ve_todo(usuario) -> bool:
    from djangom import permisos
    from djangom.conf import ajuste

    return not ajuste("PROYECTOS_ALCANCE_POR_PERSONA", True) or permisos.puede(usuario, f"{MODULO}.administrar")


def alcance_de_proyectos(usuario, qs):
    """Los suyos: a su cargo, como miembro o donde tiene horas. Con subconsultas: un join por miembros repetiría filas."""
    from django.db.models import Q

    from .models import Proyecto, RegistroHoras

    if _ve_todo(usuario):
        return qs
    como_miembro = Proyecto.objects.filter(miembros=usuario).values("pk")
    con_horas = RegistroHoras.objects.filter(usuario=usuario, anulado=False).values("proyecto")
    return qs.filter(Q(responsable=usuario) | Q(pk__in=como_miembro) | Q(pk__in=con_horas))


def alcance_de_horas(usuario, qs):
    """Las suyas y las de los proyectos a su cargo: un responsable tiene que poder revisar lo que se le carga."""
    from django.db.models import Q

    if _ve_todo(usuario):
        return qs
    return qs.filter(Q(usuario=usuario) | Q(proyecto__responsable=usuario))


def _del_contacto(request, contacto) -> dict:
    from .vistas import contexto_del_contacto

    return contexto_del_contacto(request, contacto)


class ProyectosConfig(AppConfig):
    name = "djangom.proyectos"
    label = "djangom_proyectos"
    verbose_name = "Proyectos"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.conf import ajuste

        nombre = ajuste("PROYECTOS_NOMBRE", "Proyectos")
        permisos.registrar_modulo(MODULO, nombre, url="djangom_proyectos:lista", modelos=self.get_models())
        permisos.registrar_alcance(self.get_model("Proyecto"), alcance_de_proyectos)
        permisos.registrar_alcance(self.get_model("RegistroHoras"), alcance_de_horas)
        permisos.heredar_alcance(self.get_model("PaqueteHoras"), "proyecto")
        if ajuste("PROYECTOS_SECCION_CONTACTO", True):
            from djangom.contactos.secciones import registrar_seccion

            registrar_seccion(
                nombre, "djangom/proyectos/del_contacto.html", clave="proyectos", orden=30, permiso=f"{MODULO}.ver",
                contexto=_del_contacto,
            )  # fmt: skip
