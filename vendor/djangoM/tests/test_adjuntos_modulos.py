"""djangom.adjuntos: cada modelo de negocio de djangoM tiene módulo dueño (regresión de T1-01, coebsa 01e8e2f).

Desde que un adjunto exige el permiso del módulo del modelo dueño, un modelo sin módulo resoluble deja sus archivos solo
al administrador. Solo contactos y servicio lo declaraban; los adjuntos de una venta, una compra o un gasto quedaban
fuera para todo el personal. La prueba recorre los modelos de las apps djangom_* y falla con el que quede sin módulo;
lo que no lleva expediente va en la lista de exclusiones con su razón.
"""

from django.apps import apps
from django.test import SimpleTestCase

from djangom import permisos
from djangom.adjuntos.servicios import modulo_del_dueno

_RAZON_APP = {
    "djangom_folios": "consecutivos internos",
    "djangom_permisos": "configuración de roles y ajustes por cuenta",
    "djangom_web": "contraseñas temporales",
    "djangom_ui": "preferencias de pantalla de cada persona",
    "djangom_auditoria": "bitácora",
    "djangom_adjuntos": "el expediente mismo; no se adjunta a un adjunto",
    "djangom_firmas": "evidencia inmutable de una firma; no se adjunta a una firma",
    "djangom_acciones": "ejecuciones, eventos, tokens y confirmaciones de agentes",
    "djangom_sinconexion": "claves de envío idempotente",
    "djangom_canal_sms": "plomería de canal",
    "djangom_canal_telegram": "plomería de canal",
    "djangom_canal_correo": "plomería de canal",
    "djangom_canal_web": "plomería de canal",
    "djangom_canal_whatsapp": "plomería de canal",
    "djangom_canal_instagram": "plomería de canal",
    "djangom_canal_messenger": "plomería de canal",
    "djangom_meta": "cuentas y eventos de la plataforma de Meta",
    "djangom_mcp": "concesiones OAuth",
    "djangom_agente": "consumo del agente",
    "djangom_asistente": "conversaciones del asistente",
    "djangom_vistas": "vistas guardadas por usuario",
    "djangom_campos": "definiciones de campos personalizados",
}

_RAZON_MODELO = {
    "djangom_organizacion.activadeagente": "organización activa de un agente",
    "djangom_actividades.recordatorioenviado": "marca de envío de recordatorios",
    "djangom_servicio.avisovencimiento": "marca de aviso enviado",
    "djangom_pagos.acumuladoventa": "acumulado derivado de los pagos",
    "djangom_automatizaciones.ejecucionderegla": "bitácora de ejecución",
    "djangom_automatizaciones.pasoejecutado": "bitácora de ejecución",
    "djangom_automatizaciones.avance": "bitácora de ejecución",
    "djangom_automatizaciones.consumoia": "consumo de IA",
    "djangom_automatizaciones.conversacion": "memoria del bot",
    "djangom_automatizaciones.mensajedeconversacion": "memoria del bot",
    "djangom_bandeja.adjuntodemensaje": "archivos del canal, con su propio acceso",
    "djangom_bandeja.eventoentrante": "evento crudo del canal",
    "djangom_bandeja.acuseadelantado": "acuse del canal",
    "djangom_bandeja.cambio": "historial interno",
    "djangom_bandeja.suscripcionpush": "suscripción del navegador",
    "djangom_portal.tokenportal": "credencial del cliente",
    "djangom_portal.sesionportal": "credencial del cliente",
}


class ModuloDuenoTests(SimpleTestCase):
    def test_todo_modelo_de_negocio_tiene_modulo(self):
        sin_modulo = []
        for modelo in apps.get_models():
            app, llave = modelo._meta.app_label, modelo._meta.label_lower
            if not app.startswith("djangom_") or app in _RAZON_APP or llave in _RAZON_MODELO:
                continue
            clave = modulo_del_dueno(modelo)
            if clave is None:
                sin_modulo.append(llave)
            else:
                self.assertIn(clave, permisos.registro.modulos, f"{llave} apunta a un módulo sin registrar: {clave}")
        self.assertEqual(sin_modulo, [], "modelos de negocio sin módulo dueño: los adjuntos quedan solo al admin")

    def test_las_exclusiones_existen(self):
        """Una exclusión de un modelo que ya no existe escondería el siguiente que se agregue con ese nombre."""
        etiquetas = {m._meta.label_lower for m in apps.get_models()}
        self.assertEqual(sorted(set(_RAZON_MODELO) - etiquetas), [])

    def test_ejemplos(self):
        self.assertEqual(modulo_del_dueno(apps.get_model("djangom_ventas", "Venta")), "ventas")
        self.assertEqual(modulo_del_dueno(apps.get_model("djangom_compras", "FacturaProveedor")), "compras")
        self.assertEqual(modulo_del_dueno(apps.get_model("djangom_gastos", "Gasto")), "gastos")
        self.assertEqual(modulo_del_dueno(apps.get_model("djangom_catalogo", "Producto")), "catalogo")
        self.assertEqual(modulo_del_dueno(apps.get_model("djangom_inventario", "Conteo")), "inventario")
