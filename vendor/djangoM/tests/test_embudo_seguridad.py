"""djangom.embudo: los tres huecos de seguridad del documento de una oportunidad (revisión del 2026-10-29).

1. `embudo.crear_documento` creaba la cotización de ventas con solo `embudo.editar`: ahora la crea `ventas.crear`
   por el ejecutor, con su permiso, su alcance y su formulario, y el «negada» de ventas sale en la del embudo.
2. Un reintento creaba una segunda cotización: el servicio rechaza crear documento si ya hay uno enlazado.
3. `enlazar_documento` aceptaba cualquier modelo visible: ahora solo los de `DJANGOM["EMBUDO_DOCUMENTOS_MODELOS"]`.

Y la UX que dejó ese cierre (2026-10-29): el botón «Crear cotización» solo con `DJANGOM["EMBUDO_PERMISO_DOCUMENTO"]`
(ventas.editar por defecto), «Quitar documento» en el detalle para rehacerlo, y la lista blanca solo para el enlace
manual: lo que crea la función del propio CRM no pasa por ella.
"""

from django.core.exceptions import ValidationError
from django.urls import reverse

from djangom import acciones, permisos
from djangom.acciones.models import Ejecucion, Resultado
from djangom.embudo import servicios
from djangom.embudo.models import Oportunidad
from djangom.permisos import registro
from djangom.ventas.models import Venta
from tests.app_prueba.models import Encargo
from tests.embudo_base import AJUSTES, FETCH, Base

RUTA = "djangom.ventas.integraciones.cotizacion_de"
ENCARGO = "tests.test_embudo_acciones.crear_encargo"
CON_VENTAS = {**AJUSTES, "EMBUDO_CREAR_DOCUMENTO": RUTA}
CON_ENCARGO = {**AJUSTES, "EMBUDO_CREAR_DOCUMENTO": ENCARGO}
# Sin EMBUDO_PERMISO_DOCUMENTO: el defecto con djangom.ventas instalado, ventas.editar.
PERMISO_DEFECTO = {k: v for k, v in CON_ENCARGO.items() if k != "EMBUDO_PERMISO_DOCUMENTO"}


class SeguridadBase(Base):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol(
            "cotizador", "Cotizador", {"embudo": "editar", "contactos": "editar", "ventas": "editar"}
        )
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.cotizador = cls.usuario("cotizador", "cotizador", "Dora", "Cotiza")

    def correr(self, nombre, usuario, datos=None):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def url(self, o, nombre="detalle"):
        return reverse(f"djangom_embudo:{nombre}", args=[o.pk])

    def accion(self, o, nombre):
        """El action del formulario: la URL de crear es prefijo de la de quitar."""
        return f'action="{self.url(o, nombre)}"'

    def sin_documento(self, o):
        o = Oportunidad.objects.get(pk=o.pk)
        self.assertEqual((o.documento_tipo, o.documento_id), (None, ""))


class EscaladaTests(SeguridadBase):
    def test_sin_ventas_editar_no_crea_la_cotizacion_por_mcp(self):
        o = self.crear()
        with self.settings(DJANGOM=CON_VENTAS), self.assertRaisesMessage(acciones.SinPermiso, "ventas.crear"):
            self.correr("embudo.crear_documento", self.vendedor, {"id": o.pk})
        self.assertFalse(Venta.objects.exists())
        self.sin_documento(o)
        ejecucion = Ejecucion.objects.get(accion="embudo.crear_documento")
        self.assertEqual((ejecucion.resultado, ejecucion.via), (Resultado.NEGADA, "mcp"))

    def test_con_ventas_editar_crea_por_ventas_crear(self):
        o = self.crear()
        with self.settings(DJANGOM=CON_VENTAS):
            hecho = self.correr("embudo.crear_documento", self.cotizador, {"id": o.pk})
        self.assertIsInstance(hecho.valor, Venta)
        self.assertEqual(Oportunidad.objects.get(pk=o.pk).documento, hecho.valor)
        ventas = Ejecucion.objects.get(accion="ventas.crear")
        self.assertEqual((ventas.resultado, ventas.via, ventas.usuario), (Resultado.OK, "mcp", self.cotizador))

    def test_la_vista_avisa_y_no_deja_nada(self):
        o = self.crear()
        self.client.force_login(self.vendedor)
        with self.settings(DJANGOM=CON_VENTAS):
            r = self.client.post(reverse("djangom_embudo:crear_documento", args=[o.pk]), **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Tu rol no permite ventas.crear", r.content.decode())
        self.assertFalse(Venta.objects.exists())
        self.sin_documento(o)
        ejecucion = Ejecucion.objects.get(accion="embudo.crear_documento")
        self.assertEqual((ejecucion.resultado, ejecucion.via), (Resultado.NEGADA, "web"))


class SegundoDocumentoTests(SeguridadBase):
    def test_el_reintento_por_mcp_no_crea_otra(self):
        o = self.crear()
        with self.settings(DJANGOM=CON_VENTAS):
            primera = self.correr("embudo.crear_documento", self.cotizador, {"id": o.pk}).valor
            with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Esta oportunidad ya tiene su documento"):
                self.correr("embudo.crear_documento", self.cotizador, {"id": o.pk})
        self.assertEqual(list(Venta.objects.all()), [primera])
        self.assertEqual(Oportunidad.objects.get(pk=o.pk).documento, primera)

    def test_el_reintento_por_la_vista_no_crea_otra(self):
        o = self.crear()
        self.client.force_login(self.cotizador)
        url = reverse("djangom_embudo:crear_documento", args=[o.pk])
        with self.settings(DJANGOM=CON_VENTAS):
            self.assertTrue(self.client.post(url, **FETCH).json()["ok"])
            r = self.client.post(url, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("Esta oportunidad ya tiene su documento", r.content.decode())
        self.assertEqual(Venta.objects.count(), 1)

    def test_quitado_o_desaparecido_se_puede_rehacer(self):
        o = self.crear()
        with self.settings(DJANGOM=CON_ENCARGO):
            primero = self.correr("embudo.crear_documento", self.vendedor, {"id": o.pk}).valor
            self.correr("embudo.enlazar_documento", self.vendedor, {"id": o.pk, "documento": None})
            segundo = self.correr("embudo.crear_documento", self.vendedor, {"id": o.pk}).valor
            segundo.delete()  # el enlace queda colgando: no hay documento que proteger
            tercero = self.correr("embudo.crear_documento", self.vendedor, {"id": o.pk}).valor
        self.assertEqual(Encargo.objects.count(), 2)
        self.assertNotEqual(primero, tercero)
        self.assertEqual(Oportunidad.objects.get(pk=o.pk).documento, tercero)


class ListaBlancaTests(SeguridadBase):
    def test_enlazar_un_modelo_fuera_de_la_lista(self):
        o = self.crear()
        encargo = Encargo.objects.create(titulo="Pedido 1")
        ref = f"app_prueba.encargo:{encargo.pk}"
        with self.settings(DJANGOM={**AJUSTES, "EMBUDO_DOCUMENTOS_MODELOS": ["djangom_ventas.venta"]}):
            with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no se enlaza"):
                self.correr("embudo.enlazar_documento", self.vendedor, {"id": o.pk, "documento": ref})
        self.sin_documento(o)

    def test_por_defecto_solo_la_venta(self):
        o = self.crear()
        encargo = Encargo.objects.create(titulo="Pedido 1")
        sin_lista = {k: v for k, v in CON_VENTAS.items() if k != "EMBUDO_DOCUMENTOS_MODELOS"}
        with self.settings(DJANGOM=sin_lista):
            ref = f"app_prueba.encargo:{encargo.pk}"
            with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no se enlaza"):
                self.correr("embudo.enlazar_documento", self.vendedor, {"id": o.pk, "documento": ref})
            self.sin_documento(o)
            venta = self.correr("embudo.crear_documento", self.cotizador, {"id": o.pk}).valor
        self.assertEqual(Oportunidad.objects.get(pk=o.pk).documento, venta)

    def test_lo_que_crea_la_funcion_no_pasa_por_la_lista(self):
        """La función de EMBUDO_CREAR_DOCUMENTO es código del CRM: su modelo no tiene que estar en la lista. Enlazar ese
        mismo modelo a mano (persona o agente) sí se rechaza."""
        o = self.crear()
        self.client.force_login(self.vendedor)
        ajustes = {**CON_ENCARGO, "EMBUDO_DOCUMENTOS_MODELOS": ["djangom_ventas.venta"]}
        with self.settings(DJANGOM=ajustes):
            r = self.client.post(reverse("djangom_embudo:crear_documento", args=[o.pk]), **FETCH)
            self.assertTrue(r.json()["ok"])
            encargo = Encargo.objects.get()
            self.assertEqual(Oportunidad.objects.get(pk=o.pk).documento, encargo)
            self.correr("embudo.enlazar_documento", self.vendedor, {"id": o.pk, "documento": None})
            ref = f"app_prueba.encargo:{encargo.pk}"
            with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no se enlaza"):
                self.correr("embudo.enlazar_documento", self.vendedor, {"id": o.pk, "documento": ref})
            with self.assertRaisesMessage(ValidationError, "no se enlaza"):
                servicios.enlazar_documento(o, self.vendedor, encargo)
        self.sin_documento(o)

    def test_quitar_el_documento_no_pide_lista(self):
        o = self.crear()
        with self.settings(DJANGOM={**AJUSTES, "EMBUDO_DOCUMENTOS_MODELOS": []}):
            self.assertIsNone(servicios.enlazar_documento(o, self.vendedor, None).documento)


class PermisoDocumentoTests(SeguridadBase):
    def test_el_boton_solo_con_el_permiso(self):
        o = self.crear()
        with self.settings(DJANGOM=PERMISO_DEFECTO):
            self.client.force_login(self.vendedor)
            r = self.client.get(self.url(o))
            self.assertNotContains(r, self.accion(o, "crear_documento"))
            self.assertNotContains(r, "Crear cotización")
            self.client.force_login(self.cotizador)
            r = self.client.get(self.url(o))
            self.assertContains(r, self.accion(o, "crear_documento"))
            self.assertContains(r, "Crear cotización")

    def test_otro_permiso_configurado(self):
        o = self.crear()
        self.client.force_login(self.cotizador)
        with self.settings(DJANGOM={**CON_ENCARGO, "EMBUDO_PERMISO_DOCUMENTO": "contactos.administrar"}):
            self.assertNotContains(self.client.get(self.url(o)), self.accion(o, "crear_documento"))
            with self.assertRaisesMessage(acciones.SinPermiso, "pide el permiso contactos.administrar"):
                self.correr("embudo.crear_documento", self.cotizador, {"id": o.pk})

    def test_la_accion_sin_el_permiso_no_toca_nada(self):
        o = self.crear()
        with self.settings(DJANGOM=PERMISO_DEFECTO):
            with self.assertRaisesMessage(acciones.SinPermiso, "«Crear cotización» pide el permiso ventas.editar."):
                self.correr("embudo.crear_documento", self.vendedor, {"id": o.pk})
        self.assertFalse(Encargo.objects.exists())
        self.sin_documento(o)
        ejecucion = Ejecucion.objects.get(accion="embudo.crear_documento")
        self.assertEqual((ejecucion.resultado, ejecucion.via), (Resultado.NEGADA, "mcp"))

    def test_la_vista_sin_el_permiso_avisa(self):
        o = self.crear()
        self.client.force_login(self.vendedor)
        with self.settings(DJANGOM=PERMISO_DEFECTO):
            r = self.client.post(self.url(o, "crear_documento"), **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("pide el permiso ventas.editar", r.content.decode())
        self.assertFalse(Encargo.objects.exists())
        self.sin_documento(o)


class QuitarDocumentoTests(SeguridadBase):
    def test_quitar_por_la_vista_y_crear_otro(self):
        o = self.crear()
        self.client.force_login(self.cotizador)
        with self.settings(DJANGOM=PERMISO_DEFECTO):
            primero = self.correr("embudo.crear_documento", self.cotizador, {"id": o.pk}).valor
            r = self.client.get(self.url(o))
            self.assertContains(r, self.accion(o, "quitar_documento"))
            self.assertContains(r, "data-confirmar=")
            self.assertNotContains(r, self.accion(o, "crear_documento"))
            r = self.client.post(self.url(o, "quitar_documento"), **FETCH)
            self.assertEqual(r.json()["mensaje"], "Se quitó el documento; puedes crear otro.")
            self.sin_documento(o)
            r = self.client.get(self.url(o))
            self.assertNotContains(r, self.accion(o, "quitar_documento"))
            self.assertContains(r, self.accion(o, "crear_documento"))
            self.assertTrue(self.client.post(self.url(o, "crear_documento"), **FETCH).json()["ok"])
        segundo = Oportunidad.objects.get(pk=o.pk).documento
        self.assertNotEqual(primero, segundo)
        self.assertEqual(Encargo.objects.count(), 2)
        self.assertTrue(Ejecucion.objects.filter(accion="embudo.enlazar_documento", via="web").exists())

    def test_quitar_sin_formulario_vuelve_al_detalle(self):
        o = self.crear()
        with self.settings(DJANGOM=CON_ENCARGO):
            self.correr("embudo.crear_documento", self.vendedor, {"id": o.pk})
        self.client.force_login(self.vendedor)
        r = self.client.post(self.url(o, "quitar_documento"))
        self.assertRedirects(r, self.url(o), fetch_redirect_response=False)
        self.sin_documento(o)

    def test_quitar_por_la_accion_y_crear_otro(self):
        o = self.crear()
        with self.settings(DJANGOM=CON_ENCARGO):
            primero = self.correr("embudo.crear_documento", self.vendedor, {"id": o.pk}).valor
            self.correr("embudo.enlazar_documento", self.vendedor, {"id": o.pk, "documento": None})
            self.sin_documento(o)
            segundo = self.correr("embudo.crear_documento", self.vendedor, {"id": o.pk}).valor
        self.assertNotEqual(primero, segundo)
        self.assertEqual(Oportunidad.objects.get(pk=o.pk).documento, segundo)

    def test_consulta_no_ve_ni_quita(self):
        o = self.crear()
        with self.settings(DJANGOM=CON_ENCARGO):
            self.correr("embudo.crear_documento", self.vendedor, {"id": o.pk})
        self.client.force_login(self.consulta)
        self.assertNotContains(self.client.get(self.url(o)), self.accion(o, "quitar_documento"))
        self.assertEqual(self.client.post(self.url(o, "quitar_documento")).status_code, 403)
        self.assertIsNotNone(Oportunidad.objects.get(pk=o.pk).documento)
