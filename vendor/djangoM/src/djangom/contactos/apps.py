from django.apps import AppConfig

# Clave del módulo en djangom.permisos: los permisos son «contactos.ver», «contactos.editar» y «contactos.administrar».
MODULO = "contactos"


def alcance_por_responsable(usuario, qs):
    """«Solo mis contactos»: con DJANGOM["CONTACTOS_ALCANCE_POR_RESPONSABLE"] = True, quien no administra contactos
    ve solo los suyos (responsable = él). Se lee en cada consulta: el ajuste no se congela al arrancar."""
    from djangom import permisos
    from djangom.conf import ajuste

    if not ajuste("CONTACTOS_ALCANCE_POR_RESPONSABLE", False) or permisos.puede(usuario, f"{MODULO}.administrar"):
        return qs
    return qs.filter(responsable=usuario)


class ContactosConfig(AppConfig):
    name = "djangom.contactos"
    label = "djangom_contactos"
    verbose_name = "Contactos"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.conf import ajuste

        # Módulo «contactos»: ver (listado y detalle), editar (alta, cambios, direcciones, personas) y administrar
        # (fusionar, importar, y ver todos aunque esté encendido el alcance por responsable).
        permisos.registrar_modulo(
            MODULO,
            ajuste("CONTACTOS_NOMBRE", "Contactos"),
            url="djangom_contactos:listado",
            modelos=self.get_models(),
        )
        permisos.registrar_alcance(self.get_model("Contacto"), alcance_por_responsable)
        # Una dirección o persona ajena responde «no encontrado» aunque se pida por su id, sin pasar por el contacto.
        permisos.heredar_alcance(self.get_model("Direccion"), "contacto")
        permisos.heredar_alcance(self.get_model("PersonaDeContacto"), "contacto")
        permisos.heredar_alcance(self.get_model("TelefonoDeContacto"), "contacto")
