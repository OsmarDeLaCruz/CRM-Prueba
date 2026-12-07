"""djangom.firmas: firma autógrafa en pantalla sobre cualquier registro (nuevo, en incubación, sin proyecto de origen).

Primer consumidor previsto: el cierre de un servicio en campo, donde firman el cliente y quien lo atendió desde el
celular. Cubre la validación del trazo (vacío, gigante, malformado), inmutabilidad y reemplazo, la huella y el cambio
del registro, permisos y 404 sobre lo ajeno, la verificación pública (sin fugas, token inválido, tope por IP), el SVG
sin script, la paridad con las acciones y el PDF con QR (si WeasyPrint está).
"""

import json
import logging
import threading
from pathlib import Path
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import connections, transaction
from django.template import Context, Template
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from djangom import acciones, permisos
from djangom.acciones import paridad
from djangom.acciones import registro as registro_acciones
from djangom.firmas import acciones as acciones_firmas
from djangom.firmas import servicios, trazo, vistas
from djangom.firmas.forms import CampoFirma, FirmarForm
from djangom.firmas.models import Firma, FirmaInmutable
from djangom.permisos import registro
from tests.app_prueba.models import Ficha, Linea

User = get_user_model()
AJUSTES = {
    "FIRMAS_MODELOS": ["app_prueba.ficha"],
    "FIRMAS_ROLES": {"cliente": "Cliente", "responsable": "Responsable"},
    "FIRMAS_URL_BASE": "https://crm.ejemplo.test",
}


def captura_json(trazos=None, **extra) -> str:
    trazos = (
        trazos
        if trazos is not None
        else [[[0.1, 0.5, 0], [0.3, 0.2, 40], [0.5, 0.7, 80], [0.8, 0.4, 120]], [[0.6, 0.8, 300]]]
    )
    return json.dumps(
        {"v": 1, "proporcion": 2.5, "trazos": trazos, "capturada_en": "2026-11-15T10:04:31-06:00", **extra}
    )


class TrazoTests(SimpleTestCase):
    def test_valido_normaliza_y_redondea(self):
        captura = trazo.validar(
            captura_json([[[0.123456, 0.5, 1.7], [0.2, 0.2, 5], [0.3, 0.3, 9], [0.4, 0.4, 12], [1, 1, 20]]])
        )
        self.assertEqual(captura.trazo["trazos"][0][0], [0.1235, 0.5, 1])
        self.assertEqual(captura.puntos, 5)
        self.assertEqual(captura.capturada_en.isoformat(), "2026-11-15T10:04:31-06:00")
        self.assertIsNone(captura.ubicacion)

    def test_vacio(self):
        for valor in ("", None, {}, captura_json([]), captura_json([[[0.1, 0.1, 0]]])):
            with self.subTest(valor=valor), self.assertRaises(ValidationError) as ctx:
                trazo.validar(valor)
            self.assertEqual(ctx.exception.code, "vacio")

    def test_gigante(self):
        muchos = [[[0.5, 0.5, i] for i in range(10)] for _ in range(200)]
        punto_a_punto = [[[0.5, 0.5, i] for i in range(5000)]]
        for valor in (captura_json(muchos), captura_json(punto_a_punto), "x" * (200 * 1024)):
            with self.subTest(n=len(valor)), self.assertRaises(ValidationError) as ctx:
                trazo.validar(valor)
            self.assertEqual(ctx.exception.code, "gigante")

    def test_malformado(self):
        malos = [
            "{no es json",
            json.dumps([1, 2]),
            json.dumps({"v": 2, "proporcion": 2, "trazos": []}),
            captura_json([[[0.1, 0.1]]] * 5),
            captura_json([[[2, 0.1, 0]] * 5]),
            captura_json([[["0.1", 0.1, 0]] * 5]),
            captura_json([[[True, 0.1, 0]] * 5]),
            captura_json([[[float("nan"), 0.1, 0]] * 5]).replace("NaN", "NaN"),
            captura_json(otra="cosa"),
            captura_json(capturada_en="ayer"),
            captura_json(capturada_en="2026-11-15T10:04:31"),  # sin zona
            json.dumps({"v": 1, "proporcion": 50, "trazos": [[[0.1, 0.1, 0]] * 5]}),
            "[" * 5000 + "]" * 5000,
        ]
        for valor in malos:
            with self.subTest(valor=valor[:60]), self.assertRaises(ValidationError) as ctx:
                trazo.validar(valor)
            self.assertIn(ctx.exception.code, ("malformado", "gigante"))

    def test_fecha_imposible_y_entero_enorme_son_malformado(self):
        """Revisión de 0.12: una fecha bien escrita pero imposible lanzaba ValueError en parse_datetime, y un entero
        JSON de 309 a 4300 dígitos OverflowError en math.isfinite: los dos daban 500 en vez de rechazar la firma."""
        enorme = "1" + "0" * 400
        malos = [
            captura_json(capturada_en="2026-13-45T10:00:00+00:00"),
            captura_json(capturada_en="2026-11-15T10:00:00+99:99"),
            captura_json().replace('"proporcion": 2.5', f'"proporcion": {enorme}'),
            captura_json().replace("[0.1, 0.5, 0]", f"[{enorme}, 0.5, 0]"),
            captura_json().replace("[0.1, 0.5, 0]", f"[0.1, 0.5, {enorme}]"),
            captura_json().replace("[0.1, 0.5, 0]", f"[-{enorme}, 0.5, 0]"),
        ]
        for valor in malos:
            with self.subTest(valor=valor[-80:]), self.assertRaises(ValidationError) as ctx:
                trazo.validar(valor)
            self.assertEqual(ctx.exception.code, "malformado")
            with self.assertRaises(ValidationError):
                CampoFirma().clean(valor)

    def test_lo_que_no_es_json_es_malformado(self):
        """Consejo de 0.12: un dict de un agente que json.dumps no serializa (llaves que no son texto, una referencia
        circular, un anidado más hondo que la pila) daba TypeError, ValueError o RecursionError: un 500."""
        circular = {"v": 1}
        circular["trazos"] = circular
        hondo = []
        for _ in range(200_000):
            hondo = [hondo]
        for valor in ({(1, 2): 3}, circular, {"v": 1, "trazos": hondo}):
            with self.subTest(tipo=type(valor).__name__), self.assertRaises(ValidationError) as ctx:
                trazo.validar(valor)
            self.assertEqual(ctx.exception.code, "malformado")

    def test_ubicacion_solo_si_el_crm_la_pide(self):
        ubicacion = {"lat": 20.67, "lng": -103.35, "precision": 12}
        self.assertIsNone(trazo.validar(captura_json(ubicacion=ubicacion)).ubicacion)
        with override_settings(DJANGOM={"FIRMAS_UBICACION": True}):
            self.assertEqual(trazo.validar(captura_json(ubicacion=ubicacion)).ubicacion, ubicacion)
            with self.assertRaises(ValidationError):
                trazo.validar(captura_json(ubicacion={"lat": 200, "lng": 0}))

    def test_svg_sin_script_ni_referencias(self):
        captura = trazo.validar(captura_json())
        svg = trazo.svg(captura.trazo, titulo='<script>alert(1)</script>" onload="x')
        self.assertTrue(svg.startswith("<svg"))
        self.assertNotIn("<script", svg)
        self.assertNotIn('onload="', svg)
        self.assertNotIn("href", svg)
        self.assertNotRegex(svg.replace("http://www.w3.org/2000/svg", ""), r"https?:|url\(")
        self.assertIn('viewBox="0 0 500 200"', svg)


@override_settings(DJANGOM=AJUSTES, ROOT_URLCONF="tests.firmas_urls", LOGIN_URL="/entrar/")
class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_modulo("firmas", "Firmas")
        permisos.registrar_modulo("fichas", "Fichas", modelos=[Ficha])
        permisos.registrar_rol("captura", "Captura", {"firmas": "editar", "fichas": "editar"})
        permisos.registrar_rol("consulta", "Consulta", {"firmas": "ver", "fichas": "ver"})
        permisos.registrar_rol("sin_fichas", "Sin fichas", {"firmas": "editar"})

        @permisos.registrar_alcance(Ficha)
        def fichas_visibles(usuario, qs):
            if permisos.rol_de(usuario).clave == "captura":
                return qs.filter(responsable=usuario)
            return qs

        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.ana = cls.usuario("ana", "captura")
        cls.beto = cls.usuario("beto", "captura")
        cls.lector = cls.usuario("lector", "consulta")
        cls.sin_fichas = cls.usuario("sinfichas", "sin_fichas")
        linea = Linea.objects.create(nombre="Línea")
        cls.ficha = Ficha.objects.create(titulo="Servicio 1", linea=linea, responsable=cls.ana)
        cls.ajena = Ficha.objects.create(titulo="Servicio de Beto", linea=linea, responsable=cls.beto)
        cls.ct = ContentType.objects.get_for_model(Ficha)

    @classmethod
    def usuario(cls, nombre, rol):
        u = User.objects.create_user(nombre, first_name=nombre.title())
        permisos.asignar_rol(u, rol)
        return u

    def setUp(self):
        cache.clear()
        self.client.force_login(self.ana)

    def firmar(self, ficha=None, rol="cliente", nombre="Ana Ruiz", valor=None):
        return servicios.firmar(
            ficha or self.ficha, self.ana, rol=rol, nombre=nombre, captura=trazo.validar(valor or captura_json()),
            ip="203.0.113.9", user_agent="Prueba/1.0",
        )  # fmt: skip

    def url(self, ficha=None, rol=None):
        url = reverse("djangom_firmas:firmar", args=[self.ct.pk, (ficha or self.ficha).pk])
        return f"{url}?rol={rol}" if rol else url


class ModeloTests(Base):
    def test_guarda_la_evidencia(self):
        firma = self.firmar()
        self.assertEqual(
            (firma.rol, firma.nombre, firma.ip, firma.user_agent), ("cliente", "Ana Ruiz", "203.0.113.9", "Prueba/1.0")
        )
        self.assertEqual(firma.capturada_por, self.ana)
        firma.refresh_from_db()
        self.assertEqual(firma.capturada_en.timestamp(), trazo.validar(captura_json()).capturada_en.timestamp())
        self.assertEqual(len(firma.sha256), 64)
        self.assertGreaterEqual(len(firma.token), 43)
        self.assertEqual(firma.objeto, self.ficha)

    def test_inmutable(self):
        firma = self.firmar()
        firma.nombre = "Otro"
        with self.assertRaises(FirmaInmutable):
            firma.save()
        with self.assertRaises(FirmaInmutable):
            firma.delete()
        with self.assertRaises(FirmaInmutable):
            Firma.objects.filter(pk=firma.pk).update(nombre="Otro")
        with self.assertRaises(FirmaInmutable):
            Firma.objects.all().delete()
        firma.refresh_from_db()
        self.assertEqual(firma.nombre, "Ana Ruiz")

    def test_reemplazo_sin_borrar(self):
        primera = self.firmar()
        cliente_otro_rol = self.firmar(rol="responsable", nombre="Técnico Uno")
        segunda = self.firmar(nombre="Ana Ruiz López")
        self.assertEqual(Firma.objects.count(), 3)
        self.assertEqual(segunda.reemplaza, primera)
        vigentes = set(servicios.firmas_de(self.ficha))
        self.assertEqual(vigentes, {segunda, cliente_otro_rol})
        self.assertEqual(set(servicios.firmas_de(self.ficha, todas=True)), {primera, segunda, cliente_otro_rol})
        self.assertTrue(servicios.verificar(primera).reemplazada)
        self.assertFalse(servicios.verificar(segunda).reemplazada)
        primera.refresh_from_db()
        self.assertIsNone(primera.reemplaza)

    def test_rol_y_nombre(self):
        with self.assertRaises(ValidationError) as ctx:
            self.firmar(rol="inventado")
        self.assertIn("rol", ctx.exception.message_dict)
        with self.assertRaises(ValidationError) as ctx:
            self.firmar(nombre=" \x00 ")
        self.assertIn("nombre", ctx.exception.message_dict)
        self.assertEqual(self.firmar(nombre="  José   Pérez\n").nombre, "José Pérez")


class HuellaTests(Base):
    def test_detecta_el_cambio(self):
        firma = self.firmar()
        self.assertTrue(servicios.verificar(firma).coincide)
        Ficha.objects.filter(pk=self.ficha.pk).update(titulo="Servicio 1 (editado)")
        self.assertFalse(servicios.verificar(firma).coincide)
        Ficha.objects.filter(pk=self.ficha.pk).update(titulo="Servicio 1")
        self.assertTrue(servicios.verificar(firma).coincide)

    def test_representacion_estable(self):
        texto = servicios.representacion(Ficha.objects.get(pk=self.ficha.pk))
        datos = json.loads(texto)
        self.assertEqual(datos["modelo"], "app_prueba.ficha")
        self.assertEqual(datos["campos"]["titulo"], "Servicio 1")
        self.assertEqual(texto, servicios.representacion(Ficha.objects.get(pk=self.ficha.pk)))

    def test_contenido_del_crm(self):
        with override_settings(DJANGOM={**AJUSTES, "FIRMAS_CONTENIDO": "tests.test_firmas.solo_linea"}):
            firma = self.firmar()
            Ficha.objects.filter(pk=self.ficha.pk).update(titulo="Otro título")
            self.assertTrue(servicios.verificar(firma).coincide)  # el CRM decidió que el título no cuenta

    def test_registro_borrado(self):
        firma = self.firmar()
        Ficha.objects.filter(pk=self.ficha.pk).delete()
        self.assertIsNone(servicios.verificar(Firma.objects.get(pk=firma.pk)).coincide)

    def test_huella_de_un_registro_que_no_esta_en_base(self):
        """Revisión de 0.12: sin el registro en la base, huella() calculaba sobre la instancia en memoria; ahora da None
        y firmar se niega."""
        en_memoria = Ficha.objects.get(pk=self.ficha.pk)
        Ficha.objects.filter(pk=self.ficha.pk).delete()
        self.assertIsNone(servicios.huella(en_memoria))
        with self.assertRaises(ValidationError) as ctx:
            self.firmar(en_memoria)
        self.assertEqual(ctx.exception.code, "no_existe")

    def test_proxy_verifica_con_el_modelo_concreto(self):
        """Consejo de 0.12: firmar una instancia de un proxy calculaba la huella con la etiqueta del proxy y verificar la
        recalculaba sobre el modelo concreto de ContentType: la firma nunca coincidía."""
        from tests.app_prueba.models import FichaProxy

        firma = self.firmar(FichaProxy.objects.get(pk=self.ficha.pk))
        self.assertEqual(firma.content_type, self.ct)
        self.assertEqual(firma.sha256, servicios.huella(Ficha.objects.get(pk=self.ficha.pk)))
        self.assertTrue(servicios.verificar(Firma.objects.get(pk=firma.pk)).coincide)

    def test_json_canonico_sin_importar_el_orden_de_las_llaves(self):
        """Revisión de 0.12: un JSONField dict no debe cambiar la huella por el orden de sus llaves."""
        from tests.app_prueba.models import Expediente

        a = Expediente.objects.create(titulo="A", extra={"b": 1, "a": {"y": 2, "x": [3, {"q": 1, "p": 2}]}})
        b = Expediente.objects.create(titulo="B", extra={"a": {"x": [3, {"p": 2, "q": 1}], "y": 2}, "b": 1})
        a, b = Expediente.objects.get(pk=a.pk), Expediente.objects.get(pk=b.pk)
        extra_a = json.loads(servicios.representacion(a))["campos"]["extra"]
        extra_b = json.loads(servicios.representacion(b))["campos"]["extra"]
        self.assertEqual(json.dumps(extra_a), json.dumps(extra_b))
        texto = servicios.representacion(a).decode()
        self.assertIn('"extra":{"a":{"x":[3,{"p":2,"q":1}],"y":2},"b":1}', texto)


def solo_linea(objeto) -> str:
    return f"linea:{objeto.linea_id}"


class VistaFirmarTests(Base):
    def test_get_muestra_el_formulario(self):
        self.firmar()
        r = self.client.get(self.url())
        self.assertContains(r, "data-dm-firma")
        self.assertContains(r, "Ana Ruiz")
        self.assertContains(r, "<svg")
        self.assertContains(r, 'name="nombre"')

    def test_post_firma_por_la_accion(self):
        r = self.client.post(self.url(rol="responsable"), {"rol": "responsable", "nombre": "Técnico Uno",
                                                          "trazo": captura_json()}, HTTP_USER_AGENT="Teléfono/2")  # fmt: skip
        self.assertEqual(r.status_code, 302)
        firma = Firma.objects.get()
        self.assertEqual(
            (firma.rol, firma.nombre, firma.user_agent, firma.ip),
            ("responsable", "Técnico Uno", "Teléfono/2", "127.0.0.1"),
        )
        from djangom.acciones.models import Ejecucion

        ejecucion = Ejecucion.objects.get(accion="firmas.firmar")
        self.assertNotIn("0.1", json.dumps(ejecucion.datos))  # el trazo va como huella
        self.assertNotIn("Teléfono", json.dumps(ejecucion.datos))

    def test_post_sin_firma_o_sin_nombre_vuelve_con_errores(self):
        r = self.client.post(self.url(), {"rol": "cliente", "nombre": "", "trazo": ""})
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "Falta la firma", status_code=422)
        self.assertContains(r, "obligatorio", status_code=422)
        r = self.client.post(self.url(), {"rol": "cliente", "nombre": "Ana", "trazo": captura_json([[[9, 9, 9]] * 5])})
        self.assertEqual(r.status_code, 422)
        self.assertFalse(Firma.objects.exists())

    def test_trazo_imposible_vuelve_con_error_y_no_500(self):
        """Revisión de 0.12: fecha imposible y entero enorme daban 500 en la vista y en firmas.firmar."""
        for valor in (
            captura_json(capturada_en="2026-13-45T10:00:00+00:00"),
            captura_json().replace("0.1, 0.5", "1" + "0" * 400 + ", 0.5"),
        ):
            with self.subTest(valor=valor[-60:]):
                r = self.client.post(self.url(), {"rol": "cliente", "nombre": "Ana", "trazo": valor})
                self.assertEqual(r.status_code, 422)
                with self.assertRaises(acciones.ErrorDeAccion):
                    acciones.ejecutar("firmas.firmar", self.ana, {"objeto": servicios.ref_de(self.ficha), "rol": "cliente",
                                                                  "nombre": "Ana", "trazo": valor})  # fmt: skip
        self.assertFalse(Firma.objects.exists())

    def test_rol_fijo_en_la_url_no_se_cambia_en_el_post(self):
        """Revisión de 0.12: con ?rol=cliente el POST podía mandar rol=responsable y firmaba en ese rol. El error del rol
        oculto se pinta junto al formulario."""
        r = self.client.post(self.url(rol="cliente"), {"rol": "responsable", "nombre": "Ana", "trazo": captura_json()})
        self.assertEqual(r.status_code, 422)
        self.assertFalse(Firma.objects.exists())
        self.assertContains(r, 'class="dm-firma-error" role="alert">Firma como:', status_code=422)
        r = self.client.post(self.url(rol="cliente"), {"rol": "cliente", "nombre": "Ana", "trazo": captura_json()})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Firma.objects.get().rol, "cliente")

    def test_ajeno_da_404(self):
        self.assertEqual(self.client.get(self.url(self.ajena)).status_code, 404)
        r = self.client.post(self.url(self.ajena), {"rol": "cliente", "nombre": "Ana", "trazo": captura_json()})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.client.get(reverse("djangom_firmas:firmar", args=[self.ct.pk, "nada"])).status_code, 404)
        otro_ct = ContentType.objects.get_for_model(User)
        self.assertEqual(
            self.client.get(reverse("djangom_firmas:firmar", args=[otro_ct.pk, self.ana.pk])).status_code, 404
        )

    def test_sin_modulo_del_dueno_da_404(self):
        self.client.force_login(self.sin_fichas)
        self.assertEqual(self.client.get(self.url()).status_code, 404)

    def test_lector_ve_pero_no_firma(self):
        self.client.force_login(self.lector)
        r = self.client.get(self.url())
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "data-dm-firma ")
        r = self.client.post(self.url(), {"rol": "cliente", "nombre": "Ana", "trazo": captura_json()})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Firma.objects.exists())

    def test_sin_sesion_al_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url()).status_code, 302)


class AccionesTests(Base):
    def test_paridad(self):
        self.assertEqual(paridad.huecos(servicios, acciones_firmas.SIN_ACCION), [])
        self.assertEqual(paridad.escrituras_directas(Path(vistas.__file__), servicios), [])
        propias = {
            a.nombre: (a.efecto.value, a.permiso) for a in registro_acciones.todas() if a.nombre.startswith("firmas.")
        }
        self.assertEqual(propias, {"firmas.firmar": ("escribe", "firmas.editar"), "firmas.listar": ("lee", "firmas.ver"),
                                   "firmas.verificar": ("lee", "firmas.ver")})  # fmt: skip
        self.assertNotIn('"ip"', json.dumps(registro_acciones.obtener("firmas.firmar").esquema()))

    def test_firmar_no_es_de_agentes(self):
        with self.assertRaises(acciones.ErrorDeAccion):
            acciones.ejecutar("firmas.firmar", self.ana, {"objeto": servicios.ref_de(self.ficha), "rol": "cliente",
                                                          "nombre": "Ana", "trazo": captura_json()}, via="mcp")  # fmt: skip
        self.assertFalse(Firma.objects.exists())

    def test_listar_y_verificar(self):
        firma = self.firmar()
        hecho = acciones.ejecutar("firmas.listar", self.ana, {"objeto": servicios.ref_de(self.ficha)}, via="mcp")
        self.assertEqual([f["id"] for f in hecho.valor["firmas"]], [firma.pk])
        self.assertEqual(
            hecho.valor["firmas"][0]["verificacion"], f"https://crm.ejemplo.test/firmas/verificar/{firma.token}/"
        )
        hecho = acciones.ejecutar("firmas.verificar", self.ana, {"id": firma.pk}, via="mcp")
        self.assertTrue(hecho.valor["coincide"])
        self.assertTrue(hecho.valor["vigente"])

    def test_verificar_registro_borrado_da_coincide_null(self):
        """Revisión de 0.12: el docstring prometía coincide=None con el registro borrado y la acción daba 404. Ahora
        responde como la página pública, sin la evidencia completa, y solo a quien administra todo: sin registro no hay
        alcance por fila, y por id se podrían enumerar."""
        firma = self.firmar()
        Ficha.objects.filter(pk=self.ficha.pk).delete()
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("firmas.verificar", self.ana, {"id": firma.pk}, via="mcp")
        jefa = User.objects.create_superuser("jefa", password=None)
        hecho = acciones.ejecutar("firmas.verificar", jefa, {"id": firma.pk}, via="mcp")
        self.assertIsNone(hecho.valor["coincide"])
        self.assertEqual((hecho.valor["rol"], hecho.valor["nombre"]), ("cliente", "Ana Ruiz"))
        for fuga in ("ip", "user_agent", "ubicacion", "sha256", "capturada_por"):
            self.assertNotIn(fuga, hecho.valor)
        self.client.logout()
        r = self.client.get(reverse("djangom_firmas:verificar", args=[firma.token]))
        self.assertContains(r, "ya no está disponible")
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("firmas.verificar", self.sin_fichas, {"id": firma.pk}, via="mcp")

    def test_ajeno_no_encontrado(self):
        ajena = self.firmar(self.ajena)
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("firmas.verificar", self.ana, {"id": ajena.pk}, via="mcp")
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("firmas.listar", self.ana, {"objeto": servicios.ref_de(self.ajena)}, via="mcp")
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("firmas.listar", self.ana, {"objeto": f"auth.user:{self.ana.pk}"}, via="mcp")


class VerificacionPublicaTests(Base):
    def setUp(self):
        super().setUp()
        self.client.logout()

    def test_sin_sesion_y_sin_fugas(self):
        with override_settings(DJANGOM={**AJUSTES, "FIRMAS_UBICACION": True}):
            firma = self.firmar(valor=captura_json(ubicacion={"lat": 20.123456, "lng": -103.654321, "precision": 9}))
        self.assertEqual(firma.latitud, 20.123456)
        r = self.client.get(reverse("djangom_firmas:verificar", args=[firma.token]))
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn("Documento sin cambios desde la firma", html)
        self.assertIn("Ana Ruiz", html)
        self.assertIn("Cliente", html)
        for fuga in ("Servicio 1", "20.12", "103.65", "203.0.113.9", "Prueba/1.0", firma.sha256, "ana"):
            self.assertNotIn(fuga, html.replace("Ana Ruiz", ""))
        self.assertEqual(r["X-Robots-Tag"], "noindex")

    def test_documento_cambiado_y_reemplazada(self):
        firma = self.firmar()
        Ficha.objects.filter(pk=self.ficha.pk).update(titulo="Cambiado")
        self.firmar(nombre="Ana Ruiz")
        r = self.client.get(reverse("djangom_firmas:verificar", args=[firma.token]))
        self.assertContains(r, "El documento cambió después de firmarse")
        self.assertContains(r, "reemplazada")

    def test_token_invalido(self):
        self.firmar()
        for token in ("x", "a" * 43, "../../etc", "%00" * 20):
            with self.subTest(token=token):
                r = self.client.get(f"/firmas/verificar/{token}/")
                self.assertEqual(r.status_code, 404)
                self.assertNotContains(r, "Ana Ruiz", status_code=404)

    def test_tope_por_ip(self):
        firma = self.firmar()
        ruta = reverse("djangom_firmas:verificar", args=[firma.token])
        with override_settings(DJANGOM={**AJUSTES, "FIRMAS_VERIFICAR_POR_MINUTO": 3}):
            codigos = [self.client.get(ruta).status_code for _ in range(4)]
            self.assertEqual(codigos, [200, 200, 200, 429])
            r = self.client.get(ruta)
            self.assertIn("Retry-After", r)
            self.assertNotContains(r, "Ana Ruiz", status_code=429)
            self.assertEqual(self.client.get(ruta, REMOTE_ADDR="198.51.100.4").status_code, 200)

    def test_cabeceras_en_toda_respuesta(self):
        """Consejo de 0.12: el token va en la URL y solo la respuesta 200 llevaba no-referrer y noindex; la 404 y la 429
        no."""
        firma = self.firmar()
        ruta = reverse("djangom_firmas:verificar", args=[firma.token])
        with override_settings(DJANGOM={**AJUSTES, "FIRMAS_VERIFICAR_POR_MINUTO": 2}):
            respuestas = [self.client.get(ruta), self.client.get("/firmas/verificar/" + "a" * 43 + "/"),
                          self.client.get(ruta)]  # fmt: skip
        self.assertEqual([r.status_code for r in respuestas], [200, 404, 429])
        for r in respuestas:
            with self.subTest(codigo=r.status_code):
                self.assertEqual(r["Referrer-Policy"], "no-referrer")
                self.assertEqual(r["X-Robots-Tag"], "noindex")

    def test_solo_lectura(self):
        firma = self.firmar()
        self.assertEqual(self.client.post(reverse("djangom_firmas:verificar", args=[firma.token])).status_code, 405)


class CheckTests(SimpleTestCase):
    def test_aviso_de_cache_por_proceso_en_produccion(self):
        """Revisión de 0.12: con LocMem y varios workers el tope por IP se multiplica, y DummyCache no lo guarda."""
        from djangom.firmas.checks import revisar_cache

        for backend, debug, ids in (
            ("django.core.cache.backends.locmem.LocMemCache", False, ["djangom_firmas.W001"]),
            ("django.core.cache.backends.dummy.DummyCache", False, ["djangom_firmas.W001"]),
            ("django.core.cache.backends.locmem.LocMemCache", True, []),
            ("django.core.cache.backends.db.DatabaseCache", False, []),
        ):
            ajustes = {"CACHES": {"default": {"BACKEND": backend, "LOCATION": "t"}}, "DEBUG": debug}
            with self.subTest(backend=backend, debug=debug), override_settings(**ajustes):
                self.assertEqual([a.id for a in revisar_cache()], ids)


    def test_gancho_mal_escrito_truena_al_arrancar(self):
        """Consejo 0.12.1: una ruta mala en FIRMAS_PUEDE_FIRMAR o FIRMAS_CONTENIDO daba 500 al firmar, no al arrancar."""
        from djangom.firmas.checks import revisar_ganchos

        for valor, ids in (
            ("crm.no.existe", ["djangom_firmas.E001"]),
            ("djangom.firmas.servicios.NO_ADMITE", ["djangom_firmas.E001"]),
            (42, ["djangom_firmas.E001"]),
            ("djangom.firmas.servicios.puede_firmar", []),
            (lambda u, o, r: True, []),
        ):
            for llave in ("FIRMAS_PUEDE_FIRMAR", "FIRMAS_CONTENIDO"):
                with self.subTest(llave=llave, valor=valor), override_settings(DJANGOM={llave: valor}):
                    self.assertEqual([e.id for e in revisar_ganchos()], ids)
        with override_settings(DJANGOM={}):
            self.assertEqual(revisar_ganchos(), [])


class FormularioYTagsTests(Base):
    def test_campo_limpia_a_captura(self):
        form = FirmarForm({"rol": "cliente", "nombre": "Ana", "trazo": captura_json()})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsInstance(form.cleaned_data["trazo"], trazo.Captura)
        self.assertFalse(CampoFirma(required=False).clean(""))

    def test_widget_vuelve_con_el_trazo(self):
        form = FirmarForm({"rol": "cliente", "nombre": "", "trazo": captura_json()})
        self.assertFalse(form.is_valid())
        html = Template("{% load djangom_firmas %}{% firma_campo form.trazo %}").render(Context({"form": form}))
        self.assertIn("data-dm-firma-valor", html)
        self.assertIn("&quot;trazos&quot;", html)
        self.assertIn("firmas/firma.js", html)
        self.assertIn('aria-label="Recuadro de firma', html)
        self.assertIn("Deshacer trazo", html)

    def test_firma_pdf_con_qr(self):
        firma = self.firmar()
        html = Template("{% load djangom_firmas %}{% firma_pdf firma %}").render(Context({"firma": firma}))
        self.assertIn('class="segno"', html)
        self.assertIn(f"https://crm.ejemplo.test/firmas/verificar/{firma.token}/", html)
        self.assertIn('class="dm-firma-svg"', html)
        self.assertNotIn("<script", html)

    def test_firma_pdf_sin_segno_no_truena(self):
        firma = self.firmar()
        with mock.patch.dict("sys.modules", {"segno": None}), self.assertLogs("djangom.firmas", logging.WARNING):
            html = Template("{% load djangom_firmas %}{% firma_pdf firma %}").render(Context({"firma": firma}))
        self.assertNotIn('class="segno"', html)
        self.assertIn("Ana Ruiz", html)

    def test_pdf_con_weasyprint(self):
        from djangom.exportar import pdf
        from djangom.exportar._dependencias import DependenciaFaltante

        firma = self.firmar()
        cuerpo = Template("{% load djangom_firmas %}{% firma_pdf firma %}").render(Context({"firma": firma}))
        try:
            contenido = pdf.html_a_pdf(f"<!DOCTYPE html><html><body>{cuerpo}</body></html>")
        except DependenciaFaltante as error:
            self.skipTest(str(error))
        self.assertTrue(contenido.startswith(b"%PDF"))
        self.assertGreater(len(contenido), 2000)

    def test_pdf_la_url_larga_parte_sin_invadir_el_qr(self):
        """MaxiFum, 2026-11-15: con dos firmas lado a lado (cliente y técnico), la URL de verificación no se partía y se
        metía debajo del QR. Se maqueta con WeasyPrint en media página y ningún renglón de la URL pasa del borde
        izquierdo del QR."""
        from djangom.exportar._dependencias import DependenciaFaltante
        from djangom.exportar._dependencias import weasyprint as cargar

        try:
            modulo = cargar()
        except DependenciaFaltante as error:
            self.skipTest(str(error))
        firma = self.firmar()
        with self.settings(DJANGOM={**AJUSTES, "FIRMAS_URL_BASE": "https://servicios.crmdeclienteejemplo.com.mx"}):
            cuerpo = Template("{% load djangom_firmas %}{% firma_pdf firma %}").render(Context({"firma": firma}))
            url = servicios.url_verificacion(firma)
        html = f'<!DOCTYPE html><html><body><div style="width:85mm">{cuerpo}</div></body></html>'
        cajas = list(modulo.HTML(string=html).render().pages[0]._page_box.descendants())
        qr = next(c for c in cajas if c.element is not None and "segno" in (c.element.get("class") or ""))
        textos = [c for c in cajas if type(c).__name__ == "TextBox" and c.text.strip()]
        inicio = next(i for i, c in enumerate(textos) if "Verificar:" in c.text)
        renglones, armada = [], ""
        for caja in textos[inicio:]:
            if len(armada) >= len(url):
                break
            renglones.append(caja)
            armada += caja.text.split()[-1]
        self.assertEqual("".join(c.text.split()[-1] for c in renglones), url)
        self.assertGreater(len(renglones), 1, "la URL larga no se partió")
        for caja in renglones:
            self.assertLessEqual(caja.position_x + caja.width, qr.position_x + 0.5, caja.text)


def abierta(usuario, ficha, rol):
    """Gancho de prueba: una ficha «cerrada» ya no admite firmas; el rol «responsable» nunca firma la «solo cliente»."""
    return not ficha.titulo.startswith("Cerrad") and not (ficha.titulo == "Solo cliente" and rol == "responsable")


@override_settings(DJANGOM={**AJUSTES, "FIRMAS_PUEDE_FIRMAR": "tests.test_firmas.abierta"})
class PuedeFirmarTests(Base):
    """MaxiFum, 2026-11-15: no había gancho de «puede firmar» y un administrador reemplazaba firmas de un servicio ya
    cerrado por /firmas/de/. FIRMAS_PUEDE_FIRMAR se aplica en servicios.firmar (vista, acción y cualquier entrada)."""

    def cerrar(self):
        Ficha.objects.filter(pk=self.ficha.pk).update(titulo="Cerrado")

    def test_bloquea_firma_nueva_y_reemplazo_por_la_vista(self):
        self.cerrar()
        r = self.client.post(self.url(), {"rol": "cliente", "nombre": "Ana", "trazo": captura_json()})
        self.assertContains(r, "Este registro ya no admite firmas.", status_code=422)
        self.assertFalse(Firma.objects.exists())
        Ficha.objects.filter(pk=self.ficha.pk).update(titulo="Servicio 1")
        primera = self.firmar()
        self.cerrar()
        r = self.client.post(self.url(), {"rol": "cliente", "nombre": "Otra", "trazo": captura_json()})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(list(Firma.objects.values_list("pk", flat=True)), [primera.pk])

    def test_bloquea_por_la_accion_y_el_servicio_relee_el_registro(self):
        primera = self.firmar()
        self.cerrar()  # la instancia en memoria sigue «Servicio 1»: manda la base
        datos = {"objeto": servicios.ref_de(self.ficha), "rol": "cliente", "nombre": "Ana", "trazo": captura_json()}
        with self.assertRaises(acciones.ErrorDeAccion) as ctx:
            acciones.ejecutar("firmas.firmar", self.ana, datos)
        self.assertIn("ya no admite firmas", ctx.exception.mensaje)
        with self.assertRaises(ValidationError) as ctx:
            self.firmar()
        self.assertEqual(ctx.exception.code, "no_admite")
        self.assertEqual(list(Firma.objects.values_list("pk", flat=True)), [primera.pk])

    def test_oculta_el_formulario_y_dice_por_que(self):
        self.cerrar()
        r = self.client.get(self.url())
        self.assertNotContains(r, 'name="nombre"')
        self.assertContains(r, "Este registro ya no admite firmas.")
        self.client.force_login(self.lector)  # sin permiso de firmar no se explica nada
        self.assertNotContains(self.client.get(self.url()), "ya no admite firmas")

    def test_por_rol_y_abierta_firma_igual(self):
        Ficha.objects.filter(pk=self.ficha.pk).update(titulo="Solo cliente")
        self.assertNotContains(self.client.get(self.url(rol="responsable")), 'name="nombre"')
        self.assertContains(self.client.get(self.url(rol="cliente")), 'name="nombre"')
        r = self.client.get(self.url())  # sin rol fijo: alguno admite, y solo ese se ofrece
        self.assertContains(r, 'name="nombre"')
        self.assertContains(r, 'value="cliente"')
        self.assertNotContains(r, 'value="responsable"')
        r = self.client.post(self.url(), {"rol": "responsable", "nombre": "Ana", "trazo": captura_json()})
        self.assertEqual(r.status_code, 422)
        r = self.client.post(self.url(), {"rol": "cliente", "nombre": "Ana", "trazo": captura_json()})
        self.assertEqual(r.status_code, 302)

    def test_callable_en_vez_de_ruta(self):
        with self.settings(DJANGOM={**AJUSTES, "FIRMAS_PUEDE_FIRMAR": lambda u, o, r: False}):
            self.assertFalse(servicios.puede_firmar(self.ana, self.ficha, "cliente"))
        with self.settings(DJANGOM=AJUSTES):
            self.assertTrue(servicios.puede_firmar(self.ana, self.ficha))


class CarreraSinCandadoTests(Base):
    """Consejo de 0.12: en SQLite select_for_update no bloquea y dos firmas simultáneas de un rol quedaban vigentes las
    dos. Aquí la carrera se fija sin hilos: la lectura de la vigente no ve la firma que otra petición acaba de guardar,
    como pasa cuando las dos leen antes de que cualquiera escriba. Corre igual en las dos bases."""

    def test_la_que_choca_relee_y_reemplaza(self):
        primera = self.firmar(nombre="Primera")
        with mock.patch.object(servicios, "_vigente", side_effect=[None, primera]):
            segunda = self.firmar(nombre="Segunda")
        self.assertEqual(segunda.reemplaza_id, primera.pk)
        self.assertEqual(list(servicios.firmas_de(self.ficha).values_list("nombre", flat=True)), ["Segunda"])

    def test_si_vuelve_a_chocar_es_concurrente(self):
        self.firmar(nombre="Primera")
        with mock.patch.object(servicios, "_vigente", return_value=None), self.assertRaises(ValidationError) as ctx:
            self.firmar(nombre="Segunda")
        self.assertEqual(ctx.exception.code, "concurrente")
        self.assertEqual(list(servicios.firmas_de(self.ficha).values_list("nombre", flat=True)), ["Primera"])

    def test_la_accion_responde_sin_500(self):
        self.firmar(nombre="Primera")
        datos = {"objeto": servicios.ref_de(self.ficha), "rol": "cliente", "nombre": "Ana", "trazo": captura_json()}
        with mock.patch.object(servicios, "_vigente", return_value=None), self.assertRaises(acciones.ErrorDeAccion):
            acciones.ejecutar("firmas.firmar", self.ana, datos)
        self.assertEqual(Firma.objects.count(), 1)


@skipUnless(connections["default"].vendor == "postgresql", "Sin candados de fila en SQLite: corre en Postgres.")
@override_settings(DJANGOM=AJUSTES)
class CarreraTests(TransactionTestCase):
    """Dos firmas a la vez en el mismo rol: la segunda espera el candado del registro y reemplaza a la primera, así que
    queda una sola vigente. En SQLite select_for_update no bloquea: ahí lo cierra la restricción (CarreraSinCandadoTests)."""

    def test_dos_firmas_del_mismo_rol_dejan_una_vigente(self):
        ana = User.objects.create_user("ana")
        ficha = Ficha.objects.create(titulo="Servicio", linea=Linea.objects.create(nombre="L"), responsable=ana)
        desenlace = []

        def firmar(nombre):
            return servicios.firmar(ficha, ana, rol="cliente", nombre=nombre, captura=trazo.validar(captura_json()))

        def segunda():
            try:
                desenlace.append(firmar("Segunda"))
            except Exception as error:  # noqa: BLE001 - la prueba mira qué le pasó al hilo
                desenlace.append(error)
            finally:
                connections.close_all()

        hilo = threading.Thread(target=segunda)
        with transaction.atomic():
            primera = firmar("Primera")
            hilo.start()
            hilo.join(timeout=1)
            self.assertTrue(hilo.is_alive(), "la segunda firma no esperó al candado del registro.")
        hilo.join(timeout=10)
        self.assertIsInstance(desenlace[0], Firma, desenlace)
        self.assertEqual(desenlace[0].reemplaza_id, primera.pk)
        self.assertEqual(list(servicios.firmas_de(ficha).values_list("nombre", flat=True)), ["Segunda"])
