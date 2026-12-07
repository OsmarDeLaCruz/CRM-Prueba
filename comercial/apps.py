from django.apps import AppConfig


class ComercialConfig(AppConfig):
    name = "comercial"
    verbose_name = "Comercial"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.embudo.models import Oportunidad

        from nucleo.roles import solo_lo_propio

        def oportunidades_visibles(usuario, qs):
            """Ventas («P» en crm) ve solo las oportunidades de las que es responsable."""
            rol = permisos.rol_de(usuario)
            partes = rol.partes if rol else ()
            if any(solo_lo_propio(r.clave, "crm") for r in partes):
                return qs.filter(responsable=usuario)
            return qs

        permisos.registrar_alcance(Oportunidad, oportunidades_visibles)
        self.registrar_vistas()

    def registrar_vistas(self):
        """Pestañas de vistas guardadas de las listas: reproducen filtros que ya existen, y cada contador usa la
        misma función que arma la lista (mismo alcance: Ventas solo cuenta lo suyo)."""
        from djangom import vistas

        from . import vistas_cotizaciones, vistas_crm, vistas_levantamientos, vistas_portal

        P = vistas.Predefinida
        vistas.registrar(
            "comercial:cotizaciones",
            [P("Todas"), P("Borradores", "estado=borrador"), P("Enviadas", "estado=enviada"),
             P("En seguimiento", "estado=en_seguimiento"), P("Aceptadas", "estado=aceptada")],
            contar=vistas_cotizaciones.contar, permiso="cotizaciones.ver",
        )  # fmt: skip
        vistas.registrar(
            "comercial:crm",
            [P("Abiertas"), P("Acciones vencidas", "vencidas=1"), P("Ganadas", "estado=ganada"),
             P("Perdidas", "estado=perdida")],
            contar=vistas_crm.contar, permiso="crm.ver",
        )  # fmt: skip
        vistas.registrar(
            "comercial:levantamientos",
            [P("Todos"), P("Pendientes de información", "estado=pendiente_informacion"),
             P("En revisión técnica", "estado=en_revision_tecnica"), P("Listos para cotizar", "estado=listo_para_cotizar")],
            contar=vistas_levantamientos.contar, permiso="levantamientos.ver",
        )  # fmt: skip
        # Sin «estado» la lista muestra las nuevas, como la pestaña que había antes.
        vistas.registrar(
            "comercial:solicitudes_portal",
            [P("Nuevas"), P("Atendidas", "estado=atendida"), P("Cotizadas", "estado=cotizada"), P("Todas", "estado=todas"),
             P("Visitas", "clase=visita&estado=todas")],
            contar=vistas_portal.contar_solicitudes, permiso="cotizaciones.ver",
        )  # fmt: skip
