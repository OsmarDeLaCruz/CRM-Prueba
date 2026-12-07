from django.apps import AppConfig, apps

from djangom.conf import ajuste

MODULO = "bandeja"
# Lo que se atiende desde la bandeja; lo demás (eventos crudos, acuses, cambios, push, archivos del canal) es plomería.
_ADMINISTRA = ("Bandeja", "IdentidadDeCanal", "Conversacion", "Mensaje")


def alcance_por_agente(usuario, qs):
    """Un agente ve las bandejas donde está; quien administra el módulo, todas."""
    from djangom import permisos

    if permisos.puede(usuario, f"{MODULO}.administrar"):
        return qs
    return qs.filter(agentes=usuario)


class BandejaConfig(AppConfig):
    name = "djangom.bandeja"
    label = "djangom_bandeja"
    verbose_name = "Bandeja"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos

        # Módulo «bandeja»: ver (lecturas), editar (responder, notas, asignar, estado), administrar (bandejas, agentes,
        # eventos crudos, y ver todas las bandejas).
        permisos.registrar_modulo(MODULO, ajuste("BANDEJA_NOMBRE", "Bandeja"), url="djangom_bandeja:lista",
                                  modelos=[self.get_model(m) for m in _ADMINISTRA])  # fmt: skip
        permisos.registrar_alcance(self.get_model("Bandeja"), alcance_por_agente)
        permisos.heredar_alcance(self.get_model("IdentidadDeCanal"), "bandeja")
        permisos.heredar_alcance(self.get_model("Conversacion"), "bandeja")
        permisos.heredar_alcance(self.get_model("Mensaje"), "bandeja")
        permisos.heredar_alcance(self.get_model("AdjuntoDeMensaje"), "mensaje")
        permisos.heredar_alcance(self.get_model("EventoEntrante"), "bandeja")
        if apps.is_installed("djangom.automatizaciones"):
            from djangom.automatizaciones import chatbot

            from .puente_bot import ORIGEN, al_decir_el_chatbot, alcance_de_bot

            chatbot.registrar_gancho(ORIGEN, al_decir_el_chatbot)
            permisos.registrar_alcance(apps.get_model("djangom_automatizaciones", "Conversacion"), alcance_de_bot)
        if apps.is_installed("procrastinate.contrib.django"):
            from procrastinate.contrib.django import app

            from .tareas import NAMESPACE, crear_blueprint

            app.add_tasks_from(crear_blueprint(), namespace=NAMESPACE)
