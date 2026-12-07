"""Alta rápida de cliente desde la nueva cotización y la nueva oportunidad: el diálogo aparece solo a quien puede dar
de alta clientes, y la respuesta JSON trae lo que cliente_rapido.js necesita para elegir al cliente sin recargar."""

from django.urls import reverse
from djangom.contactos.models import Contacto

from catalogos.vistas_clientes import form_rapido_para
from nucleo.tests import fabrica
from nucleo.tests.base import Base

ENLACE = "Agregar cliente nuevo…"


class ClienteRapidoDesdeComercial(Base):
    def setUp(self):
        fabrica.etapas()
        fabrica.razon("COE")
        fabrica.cliente()

    def test_enlace_y_dialogo_en_cotizacion_y_oportunidad(self):
        self.entrar("ventas")
        for nombre, destino in (("cotizacion_nueva", "cliente"), ("oportunidad_nueva", "contacto")):
            r = self.client.get(reverse(f"comercial:{nombre}"))
            self.assertContains(r, ENLACE, msg_prefix=nombre)
            self.assertContains(r, 'id="co-dialogo-cliente"')
            self.assertContains(r, f'data-co-cliente-rapido="{destino}"')
            self.assertContains(r, 'data-dm-form="cerrar"')
            self.assertContains(r, "comercial/cliente_rapido.js")
            # Los ids del diálogo llevan prefijo propio: no chocan con «vendedor» o «etiquetas» de la pantalla.
            self.assertContains(r, 'id="co-cli-telefono"')

    def test_sin_permiso_de_alta_no_hay_enlace(self):
        self.assertIsNone(form_rapido_para(self.usuario("compras", "c2@prueba.mx")))
        self.assertIsNone(form_rapido_para(self.usuario("almacen", "a2@prueba.mx")))
        self.assertIsNotNone(form_rapido_para(self.usuario("ventas", "v2@prueba.mx")))
        self.entrar("compras")
        r = self.client.post(reverse("catalogos:cliente_rapido"),
                             {"nombre": "Colado", "correo": "a@b.mx", "telefono": "3311112222"},
                             HTTP_ACCEPT="application/json")  # fmt: skip
        self.assertIn(r.status_code, (302, 403, 404))
        self.assertFalse(Contacto.objects.filter(nombre="Colado").exists())

    def test_respuesta_json_para_elegir_al_cliente(self):
        self.entrar("ventas")
        r = self.client.post(reverse("catalogos:cliente_rapido"), {
            "nombre": "Bombas del Norte", "rfc": "", "correo": "compras@norte.mx", "telefono": "81 1234 5678",
            "persona": "Rosa"}, HTTP_ACCEPT="application/json")  # fmt: skip
        self.assertEqual(r.status_code, 200)
        cliente = Contacto.objects.get(nombre="Bombas del Norte")
        datos = r.json()
        self.assertEqual((datos["id"], datos["nombre"]), (cliente.pk, "Bombas del Norte"))
        self.assertEqual(datos["persona"], {"id": cliente.personas.get().pk, "nombre": "Rosa"})

    def test_json_valida_correo_y_telefono(self):
        self.entrar("ventas")
        r = self.client.post(reverse("catalogos:cliente_rapido"), {"nombre": "Incompleto"},
                             HTTP_ACCEPT="application/json")  # fmt: skip
        self.assertEqual(r.status_code, 400)
        self.assertEqual(set(r.json()["errores"]), {"correo", "telefono"})


class ClienteRapidoSinDatosFiscales(Base):
    """Tarea 1 del 30 nov: el alta desde la cotización guarda al cliente aunque falte el CP fiscal (o el RFC) y avisa."""

    def setUp(self):
        fabrica.etapas()
        fabrica.razon("COE")
        self.entrar("ventas")

    def alta(self, **extra):
        datos = {"nombre": "Cliente Parcial", "correo": "c@parcial.mx", "telefono": "33 1234 5678", **extra}
        return self.client.post(reverse("catalogos:cliente_rapido"), datos, HTTP_ACCEPT="application/json")

    def test_rfc_sin_cp_ni_regimen_se_guarda_y_avisa(self):
        r = self.alta(rfc="ABC010101AB1")
        self.assertEqual(r.status_code, 200, r.content)
        cliente = Contacto.objects.get(nombre="Cliente Parcial")
        self.assertEqual((cliente.rfc, cliente.cp_fiscal, cliente.regimen_fiscal), ("ABC010101AB1", "", ""))
        datos = r.json()
        self.assertEqual(datos["faltan"], ["código postal fiscal", "régimen fiscal"])
        self.assertIn("sin código postal fiscal ni régimen fiscal", datos["mensaje"])

    def test_sin_rfc_se_guarda_y_avisa(self):
        r = self.alta()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["faltan"], ["RFC", "código postal fiscal"])
        self.assertIn("sin RFC ni código postal fiscal", r.json()["mensaje"])

    def test_completo_no_avisa(self):
        r = self.alta(rfc="ABC010101AB1", regimen_fiscal="601", cp_fiscal="44100")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["faltan"], [])
        self.assertNotIn("Se agregó sin", r.json()["mensaje"])

    def test_rfc_repetido_o_mal_escrito_sigue_bloqueado(self):
        self.alta(rfc="ABC010101AB1")
        r = self.alta(nombre="Otro", rfc="ABC010101AB1")
        self.assertEqual(r.status_code, 400)
        self.assertIn("rfc", r.json()["errores"])
        r = self.alta(nombre="Malo", rfc="XYZ")
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Contacto.objects.filter(nombre__in=("Otro", "Malo")).exists())

    def test_el_alta_queda_en_la_bitacora(self):
        self.alta(rfc="ABC010101AB1")
        cliente = Contacto.objects.get(nombre="Cliente Parcial")
        from djangom.auditoria.models import Registro
        self.assertTrue(Registro.objects.filter(object_id=cliente.pk, cambios__has_key="RFC").exists() or Registro.objects.filter(object_id=cliente.pk).count() >= 2)

    def test_el_dialogo_lleva_la_alerta(self):
        r = self.client.get(reverse("comercial:cotizacion_nueva"))
        self.assertContains(r, "sin código postal ni régimen")
