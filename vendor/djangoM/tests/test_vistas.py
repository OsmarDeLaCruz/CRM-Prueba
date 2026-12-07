"""Vistas guardadas y chips de filtros (djangom.vistas): normalización, pestaña activa, guardar, editar y borrar con
permisos, compartidas, contador por petición y chips con su URL de quitar.

Origen: propuesta premium 2026-11-01 (fina), la lista de fianzas con Smart Views al estilo de Close y Attio.
"""

from datetime import date
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.http import QueryDict
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import resolve, reverse

from djangom import permisos, vistas
from djangom.permisos import registro as registro_permisos
from djangom.vistas import registro
from djangom.vistas.barra import COMPARTIDA, PREDEFINIDA, PROPIA, barra
from djangom.vistas.chips import chips, legible
from djangom.vistas.models import VistaGuardada
from tests.vistas_urls import FiltrosForm

User = get_user_model()
RUTA = "registros"
pantallas = override_settings(ROOT_URLCONF="tests.vistas_urls", LOGIN_URL="/entrar/")


def restaurar_listas(test_case):
    copia = dict(registro._listas)
    test_case.addClassCleanup(lambda: (registro._listas.clear(), registro._listas.update(copia)))


class NormalizarTests(SimpleTestCase):
    def test_orden_estable_sin_pagina_ni_vacios(self):
        self.assertEqual(
            vistas.normalizar("?page=3&q=&estado=cerrado&b=2&estado=abierto&pagina=2"),
            "b=2&estado=abierto&estado=cerrado",
        )
        self.assertEqual(vistas.normalizar("estado=abierto&b=2"), vistas.normalizar("b=2&estado=abierto"))

    def test_acepta_querydict_y_dict(self):
        self.assertEqual(vistas.normalizar(QueryDict("z=1&a=2")), "a=2&z=1")
        self.assertEqual(vistas.normalizar({"z": "1", "a": ["3", "2"]}), "a=2&a=3&z=1")

    def test_espacios_y_codificacion(self):
        self.assertEqual(vistas.normalizar("q=+Ana+L%C3%B3pez+&x=%20"), "q=Ana+L%C3%B3pez")

    def test_ignorar(self):
        self.assertEqual(vistas.normalizar("orden=-vence&estado=abierto", ignorar=["orden"]), "estado=abierto")

    def test_periodo_solo_lo_de_su_modo(self):
        """El selector de djangom.periodo envía todos sus campos; del formulario y del enlace sale la misma consulta."""
        del_form = "periodo=mes&mes=11&t=4&anio=2026&desde=2026-11-01&hasta=2026-11-30&estado=abierto"
        self.assertEqual(vistas.normalizar(del_form), "anio=2026&estado=abierto&mes=11&periodo=mes")
        self.assertEqual(vistas.normalizar("periodo=este_mes&mes=11&anio=2026&t=4"), "periodo=este_mes")
        self.assertEqual(
            vistas.normalizar("periodo=rango&desde=2026-01-01&hasta=&mes=1"), "desde=2026-01-01&periodo=rango"
        )
        self.assertEqual(
            vistas.normalizar("ult_periodo=anio&ult_anio=2025&ult_mes=3&mes=4"), "mes=4&ult_anio=2025&ult_periodo=anio"
        )

    def test_sin_periodo_no_toca_desde_ni_hasta(self):
        self.assertEqual(vistas.normalizar("desde=2026-01-01&mes=3"), "desde=2026-01-01&mes=3")


class RegistrarTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        restaurar_listas(cls)
        super().setUpClass()

    def test_predefinidas_normalizadas(self):
        lista = vistas.registrar("x:lista", [vistas.Predefinida("Todas"), vistas.Predefinida("B", "z=1&a=2&page=4")])
        self.assertEqual(lista.consultas, ("", "a=2&z=1"))
        self.assertIs(vistas.lista_de("x:lista"), lista)

    def test_errores(self):
        with self.assertRaises(ImproperlyConfigured):
            vistas.registrar("", [])
        with self.assertRaises(ImproperlyConfigured):
            vistas.registrar("x:otra", [vistas.Predefinida("A"), vistas.Predefinida("A", "a=1")])


class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        restaurar_listas(cls)
        cls.llamadas = []

        def contar(request, consulta):
            cls.llamadas.append(consulta.urlencode())
            return 1000 + len(consulta)

        cls.contar = staticmethod(contar)
        vistas.registrar(
            RUTA,
            [vistas.Predefinida("Todas"), vistas.Predefinida("Abiertos", "estado=abierto")],
            contar=contar,
            ignorar=["orden"],
        )
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        cls.ana = User.objects.create_user("ana", first_name="Ana")
        cls.beto = User.objects.create_user("beto", first_name="Beto")

    def setUp(self):
        self.llamadas.clear()

    def pedir(self, usuario, consulta=""):
        request = RequestFactory().get(f"/registros/?{consulta}")
        request.user = usuario
        request.resolver_match = resolve("/registros/")
        return request

    def vista(self, usuario, nombre, consulta, **extra):
        return VistaGuardada.objects.create(usuario=usuario, ruta=RUTA, nombre=nombre, consulta=consulta, **extra)


@pantallas
class BarraTests(Base):
    def test_orden_predefinidas_compartidas_propias(self):
        self.vista(self.ana, "Mía", "etapa=cerrado")
        self.vista(self.ana, "Mía compartida", "etapa=pausa", compartida=True)
        self.vista(self.beto, "De Beto", "urgente=on", compartida=True)
        self.vista(self.beto, "Privada de Beto", "q=x")
        b = barra(self.pedir(self.ana))
        self.assertEqual(
            [(p.nombre, p.tipo) for p in b.pestanas],
            [
                ("Todas", PREDEFINIDA),
                ("Abiertos", PREDEFINIDA),
                ("De Beto", COMPARTIDA),
                ("Mía", PROPIA),
                ("Mía compartida", PROPIA),
            ],
        )

    def test_activa_es_la_que_coincide_con_la_consulta_normalizada(self):
        mia = self.vista(self.ana, "Cerrados urgentes", "estado=cerrado&urgente=on")
        b = barra(self.pedir(self.ana, "urgente=on&page=2&orden=-id&q=&estado=cerrado"))
        self.assertEqual(b.activa.nombre, "Cerrados urgentes")
        self.assertEqual(b.propia, mia)
        self.assertFalse(b.puede_guardar)
        self.assertEqual([p.activa for p in b.pestanas].count(True), 1)

    def test_sin_filtros_la_activa_es_todas(self):
        b = barra(self.pedir(self.ana, "page=3"))
        self.assertEqual(b.activa.nombre, "Todas")
        self.assertIsNone(b.propia)
        self.assertEqual(b.pestanas[0].url, "/registros/")
        self.assertEqual(b.pestanas[1].url, "/registros/?estado=abierto")

    def test_filtros_sin_vista_ofrecen_guardar(self):
        b = barra(self.pedir(self.ana, "etapa=pausa&page=2"))
        self.assertIsNone(b.activa)
        self.assertTrue(b.puede_guardar)
        self.assertEqual(b.consulta, "etapa=pausa")

    def test_predefinida_gana_a_una_propia_igual(self):
        self.vista(self.ana, "Copia", "estado=abierto")
        b = barra(self.pedir(self.ana, "estado=abierto"))
        self.assertEqual((b.activa.nombre, b.activa.tipo), ("Abiertos", PREDEFINIDA))

    def test_contador_una_vez_por_consulta_y_peticion(self):
        self.vista(self.ana, "Igual a abiertos", "estado=abierto")
        request = self.pedir(self.ana)
        b = barra(request)
        self.assertEqual([p.cuenta for p in b.pestanas], [1000, 1001, 1001])
        barra(request)
        self.assertEqual(sorted(self.llamadas), ["", "estado=abierto"])

    def test_sin_contar_sin_numero(self):
        vistas.registrar("otra", [vistas.Predefinida("Todas")])
        self.assertIsNone(barra(self.pedir(self.ana), ruta="otra").pestanas[0].cuenta)

    def test_lista_sin_registrar_o_sin_sesion(self):
        from django.contrib.auth.models import AnonymousUser

        self.assertIsNone(barra(self.pedir(self.ana), ruta="no-registrada"))
        self.assertIsNone(barra(self.pedir(AnonymousUser())))


@pantallas
class PermisoTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_modulo("registros", "Registros")
        permisos.registrar_rol("lectura", "Lectura", {"registros": "ver"})
        super().setUpClass()
        vistas.registrar(RUTA, [vistas.Predefinida("Todas")], permiso="registros.ver")

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        permisos.sincronizar()
        permisos.asignar_rol(cls.ana, "lectura")

    def test_sin_permiso_no_ve_pestanas_ni_guarda(self):
        self.assertIsNotNone(barra(self.pedir(self.ana)))
        self.assertIsNone(barra(self.pedir(self.beto)))
        self.client.force_login(self.beto)
        r = self.client.post(reverse("djangom_vistas:guardar"), {"ruta": RUTA, "consulta": "q=x", "nombre": "X"})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(VistaGuardada.objects.exists())


@pantallas
class EscrituraTests(Base):
    def guardar(self, **datos):
        datos = {
            "ruta": RUTA,
            "consulta": "estado=cerrado&page=2&q=",
            "nombre": "Cerradas",
            "next": "/registros/?estado=cerrado&page=2",
            **datos,
        }
        return self.client.post(reverse("djangom_vistas:guardar"), datos)

    def test_guardar_normaliza_y_vuelve_a_la_vista(self):
        self.client.force_login(self.ana)
        r = self.guardar(compartida="1")
        self.assertRedirects(r, "/registros/?estado=cerrado", fetch_redirect_response=False)
        v = VistaGuardada.objects.get()
        self.assertEqual(
            (v.usuario, v.ruta, v.nombre, v.consulta, v.compartida, v.orden),
            (self.ana, RUTA, "Cerradas", "estado=cerrado", True, 1),
        )
        self.guardar(nombre="Otra", consulta="etapa=pausa")
        self.assertEqual(VistaGuardada.objects.get(nombre="Otra").orden, 2)

    def test_guardar_valida(self):
        self.client.force_login(self.ana)
        self.guardar(nombre="   ")
        self.guardar(consulta="page=2&q=")
        self.guardar(ruta="no-registrada")
        self.assertFalse(VistaGuardada.objects.exists())
        self.guardar()
        r = self.guardar(nombre="cerradas", consulta="etapa=pausa")
        self.assertEqual(VistaGuardada.objects.count(), 1)
        self.assertEqual(r.status_code, 302)

    def test_orden_sin_aggregate_y_carrera_de_nombre(self):
        """Consejo 2026-11-01: MAX sobre select_for_update falla en Postgres; dos guardados con el mismo nombre a la vez
        chocaban con la restricción única y daban 500."""
        self.client.force_login(self.ana)
        self.guardar()
        with mock.patch("djangom.vistas.vistas._repetido", return_value=False):
            r = self.guardar(consulta="etapa=pausa")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(VistaGuardada.objects.count(), 1)

    def test_maximo(self):
        self.client.force_login(self.ana)
        with self.settings(DJANGOM={"VISTAS_MAXIMO": 1}):
            self.guardar()
            self.guardar(nombre="Segunda", consulta="etapa=pausa")
        self.assertEqual(VistaGuardada.objects.count(), 1)

    def test_next_ajeno_no_se_sigue(self):
        self.client.force_login(self.ana)
        r = self.guardar(next="https://otro.sitio/x")
        self.assertRedirects(r, "/registros/?estado=cerrado", fetch_redirect_response=False)

    def test_solo_post_y_con_sesion(self):
        self.assertEqual(self.guardar().status_code, 302)
        self.assertFalse(VistaGuardada.objects.exists())
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get(reverse("djangom_vistas:guardar")).status_code, 405)

    def test_csrf(self):
        from django.test import Client

        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.ana)
        r = cliente.post(reverse("djangom_vistas:guardar"), {"ruta": RUTA, "consulta": "q=x", "nombre": "X"})
        self.assertEqual(r.status_code, 403)

    def test_editar_y_borrar_solo_el_dueno(self):
        v = self.vista(self.ana, "De Ana", "q=x", compartida=True)
        self.client.force_login(self.beto)
        r = self.client.post(reverse("djangom_vistas:editar", args=[v.pk]), {"nombre": "Robada"})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.client.post(reverse("djangom_vistas:borrar", args=[v.pk])).status_code, 404)
        v.refresh_from_db()
        self.assertEqual(v.nombre, "De Ana")

        self.client.force_login(self.ana)
        r = self.client.post(
            reverse("djangom_vistas:editar", args=[v.pk]), {"nombre": "  Nueva   etiqueta ", "next": "/registros/?q=x"}
        )
        self.assertRedirects(r, "/registros/?q=x", fetch_redirect_response=False)
        v.refresh_from_db()
        self.assertEqual((v.nombre, v.compartida), ("Nueva etiqueta", False))
        r = self.client.post(reverse("djangom_vistas:borrar", args=[v.pk]), {"next": "/registros/?q=x"})
        self.assertRedirects(r, "/registros/", fetch_redirect_response=False)
        self.assertFalse(VistaGuardada.objects.exists())

    def test_editar_no_repite_nombre(self):
        self.vista(self.ana, "Una", "q=1")
        v = self.vista(self.ana, "Dos", "q=2")
        self.client.force_login(self.ana)
        self.client.post(reverse("djangom_vistas:editar", args=[v.pk]), {"nombre": "UNA"})
        v.refresh_from_db()
        self.assertEqual(v.nombre, "Dos")


@pantallas
class PlantillaTests(Base):
    def test_pestanas_contador_y_guardar(self):
        self.vista(self.beto, "De Beto", "urgente=on", compartida=True)
        self.client.force_login(self.ana)
        html = self.client.get("/registros/?etapa=pausa&page=2").content.decode()
        self.assertIn('<nav class="dm-vistas-pestanas" aria-label="Vistas" data-dm-vistas>', html)
        self.assertIn('href="/registros/?estado=abierto"', html)
        self.assertIn('<span class="dm-cuenta">1001</span>', html)
        self.assertIn('data-dm-abrir="dm-vista-guardar"', html)
        self.assertIn('<input type="hidden" name="consulta" value="etapa=pausa">', html)
        self.assertIn('name="csrfmiddlewaretoken"', html)
        self.assertNotIn('aria-current="page"', html)
        self.assertEqual(html.count("djangom/vistas/vistas.css"), 1)
        self.assertIn("Compartida por beto", html)
        self.assertIn('title="De Beto · Compartida por beto"', html)
        self.assertNotIn("vistas.js", html, "el desborde lo maneja djangom.ui (navegacion.js)")

    def test_activa_propia_editar_y_borrar(self):
        v = self.vista(self.ana, "Pausadas", "etapa=pausa")
        self.client.force_login(self.ana)
        html = self.client.get("/registros/?etapa=pausa").content.decode()
        self.assertIn('aria-current="page" title="Pausadas"><span class="dm-vistas-nombre">Pausadas</span>', html)
        self.assertIn(reverse("djangom_vistas:editar", args=[v.pk]), html)
        self.assertIn(reverse("djangom_vistas:borrar", args=[v.pk]), html)
        self.assertNotIn('data-dm-abrir="dm-vista-guardar"', html)

    def test_compartida_ajena_activa_sin_editar(self):
        self.vista(self.beto, "De Beto", "etapa=pausa", compartida=True)
        self.client.force_login(self.ana)
        html = self.client.get("/registros/?etapa=pausa").content.decode()
        self.assertIn('aria-current="page"', html)
        self.assertNotIn("dm-vista-editar", html)


class ChipsTests(Base):
    def chips_de(self, consulta, excluir=()):
        get = QueryDict(consulta)
        return chips(FiltrosForm(get), get, excluir)

    def test_valores_legibles(self):
        lista, _ = self.chips_de(
            f"q=+Ana+&estado=cerrado&estado=pausa&etapa=abierto&responsable={self.beto.pk}&urgente=on&vence=2026-11-01"
        )
        self.assertEqual(
            [(c.etiqueta, c.valor) for c in lista],
            [
                ("Buscar", "Ana"),
                ("Estado", "Cerrado, En pausa"),
                ("Etapa", "Abierto"),
                ("Responsable", "beto"),
                ("Urgente", "Sí"),
                ("Vence", "1 nov 2026"),
            ],
        )

    def test_sin_valor_oculto_o_excluido_no_sale(self):
        lista, _ = self.chips_de("q=&etapa=&urgente=&orden=-id&vista=compacta&estado=abierto")
        self.assertEqual([c.nombre for c in lista], ["estado"])
        lista, _ = self.chips_de("estado=abierto&q=x", excluir=["q"])
        self.assertEqual([c.nombre for c in lista], ["estado"])

    def test_quitar_conserva_lo_demas_y_quita_la_pagina(self):
        lista, todo = self.chips_de("estado=abierto&estado=cerrado&q=x&periodo=este_mes&orden=-id&page=3")
        quitar_estado = parse_qs(urlsplit(lista[1].quitar).query)
        self.assertEqual(lista[1].nombre, "estado")
        self.assertEqual(quitar_estado, {"q": ["x"], "periodo": ["este_mes"], "orden": ["-id"]})
        self.assertEqual(parse_qs(urlsplit(todo).query), {"periodo": ["este_mes"], "orden": ["-id"]})
        _, vacio = self.chips_de("q=x")
        self.assertEqual(vacio, "?")

    def test_legible_modelo_con_label_from_instance(self):
        """coebsa: el chip decía str(obj) y no la etiqueta que el form define con label_from_instance."""

        class PorCorreo(forms.ModelChoiceField):
            def label_from_instance(self, obj):
                return f"Correo {obj.username}"

        class VariosPorCorreo(forms.ModelMultipleChoiceField):
            def label_from_instance(self, obj):
                return f"Correo {obj.username}"

        usuario = get_user_model().objects.create(username="zeta")
        self.assertEqual(legible(PorCorreo(get_user_model().objects.all()), str(usuario.pk)), "Correo zeta")
        self.assertEqual(legible(VariosPorCorreo(get_user_model().objects.all()), [str(usuario.pk)]), "Correo zeta")
        self.assertEqual(legible(forms.ModelChoiceField(get_user_model().objects.all()), str(usuario.pk)), "zeta")

    def test_legible_valores_invalidos_y_nulos(self):
        self.assertEqual(legible(forms.ChoiceField(choices=[("a", "A")]), "zz"), "zz")
        self.assertEqual(legible(forms.DateField(), "no-es-fecha"), "no-es-fecha")
        self.assertEqual(legible(forms.NullBooleanField(), "false"), "No")
        self.assertEqual(legible(forms.BooleanField(), "false"), "")
        self.assertEqual(legible(forms.DateField(), date(2026, 1, 5)), "5 ene 2026")
        agrupado = forms.ChoiceField(choices=[("Grupo", [("x", "Equis")])])
        self.assertEqual(legible(agrupado, "x"), "Equis")

    @pantallas
    def test_plantilla(self):
        self.client.force_login(self.ana)
        html = self.client.get("/registros/?q=uno&urgente=on").content.decode()
        self.assertIn('<ul class="dm-chips-filtros" aria-label="Filtros activos">', html)
        self.assertIn('aria-label="Quitar filtro Urgente: Sí"', html)
        self.assertIn('href="?q=uno"', html)
        self.assertIn('class="dm-chips-quitar-todo" href="?"', html)
        html = self.client.get("/registros/?q=uno").content.decode()
        self.assertNotIn("Quitar todo", html)
