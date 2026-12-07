"""djangom.importar por acciones: paridad fase 1, 2026-10-31.

Cada importación con `permiso` gana importar.<clave>.previa (lee) e importar.<clave>.aplicar (escribe, todo o nada)
sin código extra: aquí la de contactos (ImportarContactos → «contactos») y una declarada en esta prueba. El archivo
llega en base64 con el tope de IMPORTAR_MAX_BYTES; la vista confirma por el ejecutor.
"""

import base64

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from djangom import acciones
from djangom.acciones import registro
from djangom.acciones.models import Ejecucion, Resultado
from djangom.contactos.models import Contacto
from djangom.importar import Importacion
from djangom.importar import columnas as col
from djangom.importar.importacion import DECLARADAS
from tests.app_prueba.importaciones import ImportarRegistros
from tests.contactos_base import AJUSTES, Base
from tests.test_importar import libro


class ImportarFichas(Importacion):
    """Lo que declararía un CRM: solo `permiso`, y sus acciones salen solas."""

    permiso = "contactos.administrar"
    columnas = [col.Texto("nombre", requerida=True)]

    def guardar(self, fila, existente):
        return None


CONTRATO = {
    "importar.contactos.aplicar": ("escribe", "contactos.administrar"),
    "importar.contactos.previa": ("lee", "contactos.administrar"),
    "importar.existencias.aplicar": ("escribe", "inventario.editar"),
    "importar.existencias.previa": ("lee", "inventario.editar"),
    "importar.fichas.aplicar": ("escribe", "contactos.administrar"),
    "importar.fichas.previa": ("lee", "contactos.administrar"),
    "importar.oportunidades.aplicar": ("escribe", "embudo.administrar"),
    "importar.oportunidades.previa": ("lee", "embudo.administrar"),
    "importar.productos.aplicar": ("escribe", "catalogo.editar"),
    "importar.productos.previa": ("lee", "catalogo.editar"),
}
CERRADO = {**AJUSTES, "ACCIONES_AGENTES": {"ver": ["*"], "mover": ["ventas.*"]}}


def b64(datos: bytes) -> str:
    return base64.b64encode(datos).decode()


def excel(*nombres) -> str:
    return b64(libro([[n] for n in nombres], ["Nombre"]))


class ContratoTests(SimpleTestCase):
    def test_contrato_y_sin_permiso_no_hay_acciones(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("importar.")}
        self.assertEqual(propias, CONTRATO)
        self.assertIsNone(DECLARADAS.nombre(ImportarRegistros, "aplicar"))


class AccionesTests(Base):
    def correr(self, verbo, usuario, datos, **kw):
        return acciones.ejecutar(f"importar.contactos.{verbo}", usuario, datos, via="mcp", **kw)

    def test_previa_no_escribe_y_aplicar_si(self):
        datos = {"nombre": "c.xlsx", "contenido": excel("Uno", "Dos")}
        previa = self.correr("previa", self.jefe, datos).salida
        self.assertEqual(previa["conteo"]["nuevos"], 2)
        self.assertEqual(Contacto.objects.count(), 0)
        hecho = self.correr("aplicar", self.jefe, datos)
        self.assertEqual(hecho.salida["conteo"]["nuevos"], 2)
        self.assertEqual(Contacto.objects.count(), 2)
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertTrue(ejecucion.datos["contenido"].startswith("sha256:"))

    def test_con_errores_no_aplica_ni_salta_sin_permiso_de_saltar(self):
        datos = {"contenido": b64(libro([["Uno", "malo"]], ["Nombre", "RFC"]))}
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("aplicar", self.jefe, datos)
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("aplicar", self.jefe, {**datos, "saltar_errores": True})
        self.assertEqual(Contacto.objects.count(), 0)

    def test_permiso_alcance_simular_y_topes(self):
        datos = {"contenido": excel("Uno")}
        with self.assertRaises(acciones.SinPermiso):
            self.correr("aplicar", self.vendedor, datos)
        with override_settings(DJANGOM=CERRADO), self.assertRaises(acciones.FueraDeAlcance):
            self.correr("aplicar", self.jefe, datos)
        self.assertTrue(self.correr("aplicar", self.jefe, datos, simular=True).simulada)
        self.assertEqual(Contacto.objects.count(), 0)
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("previa", self.jefe, {"contenido": "x" * 200, "archivo": "no"})
        with (
            override_settings(DJANGOM={**AJUSTES, "IMPORTAR_MAX_BYTES": 10}),
            self.assertRaises(acciones.EntradaInvalida),
        ):
            self.correr("previa", self.jefe, datos)
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("previa", self.jefe, {"contenido": "no es base64!"})

    def test_declarada_en_el_proyecto(self):
        hecho = acciones.ejecutar("importar.fichas.previa", self.jefe, {"contenido": excel("A")}, via="cli")
        self.assertEqual(hecho.salida["conteo"]["nuevos"], 1)

    def test_la_vista_confirma_por_el_ejecutor(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_login(self.jefe)
        archivo = SimpleUploadedFile("c.xlsx", libro([["Uno"]], ["Nombre"]))
        r = self.client.post(reverse("djangom_contactos:importar"), {"accion": "revisar", "archivo": archivo})
        token = r.context["token"]
        self.client.post(reverse("djangom_contactos:importar"), {"accion": "confirmar", "token": token})
        ejecucion = Ejecucion.objects.get(accion="importar.contactos.aplicar")
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("web", Resultado.OK))
        self.assertEqual(Contacto.objects.count(), 1)
