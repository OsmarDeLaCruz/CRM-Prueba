"""djangom.hoja: columnas y editores, edición por celda con conflicto, permisos por fila y por campo, cambio masivo
todo o nada, bitácora, filtros, orden, página y Excel.

Las portadas de gardenia (crm/tests/test_crm.py) llevan su origen en el docstring: EdicionTests (celda, dinero con
«$» y comas, inválido no guarda, fecha y vaciar, campo desconocido), PermisosTests (no muestra lo ajeno, celda ajena
404, exige sesión), FiltrosTests (mes, rango invertido, mes inválido, teléfono con espacios, vacíos al final, orden
desconocido) y ExportarTests (lo filtrado y visible). El conflicto, el masivo y la bitácora son nuevos.
Los JS y su prueba en Chrome están en tests/test_hoja_js.py.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from openpyxl import load_workbook

from djangom import permisos
from djangom.auditoria import Evento, Registro, historial
from djangom.hoja import Columna, Filtro, Hoja
from djangom.permisos import registro
from tests.app_prueba.models import Cuenta, Estado, Linea, Persona
from tests.hoja_urls import HojaCuentas

User = get_user_model()
AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}


def columna(campo, **opciones) -> Columna:
    return Columna(campo, **opciones).preparar(Cuenta)


class ColumnaTests(SimpleTestCase):
    def test_editor_se_deduce_del_campo(self):
        esperados = {
            "nombre": "texto",
            "cantidad": "numero",
            "saldo": "numero",
            "vence": "fecha",
            "estado": "opcion",
            "activa": "si_no",
            "responsable": "fk",
        }
        self.assertEqual({c: columna(c).editor for c in esperados}, esperados)
        self.assertEqual(columna("saldo", editor="dinero").editor, "dinero")

    def test_titulo_sale_del_verbose_name(self):
        self.assertEqual(columna("vence").titulo, "Vence el")
        self.assertEqual(columna("telefono").titulo, "Teléfono")
        self.assertEqual(columna("vence", titulo="Vencimiento").titulo, "Vencimiento")

    def test_lo_que_no_se_edita_queda_de_solo_lectura(self):
        for campo in ("alta", "actualizado", "id", "pk_de_nada"):
            self.assertFalse(columna(campo).editable, campo)
        self.assertTrue(columna("nombre").editable)

    def test_editor_incompatible_o_desconocido_es_error(self):
        with self.assertRaises(ImproperlyConfigured):
            columna("nombre", editor="fecha")
        with self.assertRaises(ImproperlyConfigured):
            columna("nombre", editor="colores")
        with self.assertRaises(ImproperlyConfigured):
            Columna("miembros").preparar(Linea)

    def test_fk_busca_en_sus_campos_de_texto(self):
        self.assertEqual(tuple(columna("responsable").buscar_en), ("nombre",))

    def test_hoja_mal_declarada(self):
        class SinColumnas(Hoja):
            modelo = Cuenta

        class Repetida(Hoja):
            modelo = Cuenta
            columnas = [Columna("nombre"), Columna("nombre")]

        class FiltroReservado(Hoja):
            modelo = Cuenta
            columnas = [Columna("nombre")]
            filtros = [Filtro("q", opciones=lambda u: [], aplicar=lambda qs, v: qs)]

        class FiltroDeTexto(Hoja):
            modelo = Cuenta
            columnas = [Columna("nombre")]
            filtros = [Filtro("nombre")]

        for clase in (SinColumnas, Repetida, FiltroReservado, FiltroDeTexto):
            with self.assertRaises(ImproperlyConfigured, msg=clase.__name__):
                clase.preparadas()

    def test_crudo_y_texto_de_cada_editor(self):
        persona = Persona(pk=7, nombre="Laura")
        c = Cuenta(
            nombre="Ánfora",
            cantidad=1200,
            saldo=Decimal("1234.50"),
            vence=date(2026, 9, 17),
            estado="en_proceso",
            activa=False,
            responsable=persona,
        )
        casos = {
            "nombre": ("Ánfora", "Ánfora"),
            "cantidad": ("1200", "1,200"),
            "vence": ("2026-09-17", "17 sep 2026"),
            "estado": ("en_proceso", "En proceso"),
            "activa": ("no", "No"),
            "responsable": ("7", "Laura"),
        }
        for campo, esperado in casos.items():
            col = columna(campo)
            self.assertEqual((col.crudo(c), col.texto(c)), esperado, campo)
        dinero = columna("saldo", editor="dinero")
        self.assertEqual((dinero.crudo(c), dinero.texto(c)), ("1234.50", "$1,234.50"))
        vacia = Cuenta(nombre="")
        self.assertEqual((dinero.crudo(vacia), dinero.texto(vacia)), ("", ""))

    def test_opciones_con_vacio_solo_si_el_campo_lo_acepta(self):
        self.assertEqual(columna("activa").opciones(), [("si", "Sí"), ("no", "No")])
        self.assertEqual(columna("estado").opciones()[0], ("abierta", "Abierta"))


class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_modulo("cuentas", "Cuentas")
        permisos.registrar_rol("captura", "Captura", {"cuentas": "editar"})
        permisos.registrar_rol("consulta", "Consulta", {"cuentas": "ver"})
        permisos.registrar_rol("supervision", "Supervisión", {"cuentas": "administrar"})
        permisos.registrar_alcance(Cuenta, permisos.solo_de("linea", lambda u: u.lineas_prueba.all()))
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.norte = Linea.objects.create(nombre="Norte")
        cls.sur = Linea.objects.create(nombre="Sur")
        cls.ana = cls.usuario("ana", "captura", cls.norte)
        cls.lector = cls.usuario("lector", "consulta", cls.norte)
        cls.jefa = cls.usuario("jefa", "supervision", cls.norte, cls.sur)
        cls.laura = Persona.objects.create(nombre="Laura Pérez")
        cls.mario = Persona.objects.create(nombre="Mario")
        sep, octubre = datetime(2026, 9, 20, 18, tzinfo=UTC), datetime(2026, 10, 5, 18, tzinfo=UTC)
        cls.c1 = Cuenta.objects.create(
            nombre="Ánfora", telefono="33 1234 5678", linea=cls.norte, saldo=Decimal("100.00"), cantidad=3, alta=sep
        )
        cls.c2 = Cuenta.objects.create(
            nombre="Bruma", linea=cls.norte, estado=Estado.CANCELADA, saldo=Decimal("50.00"), alta=octubre
        )
        cls.c3 = Cuenta.objects.create(nombre="Cedro", linea=cls.norte, activa=False, alta=octubre)
        cls.ajena = Cuenta.objects.create(nombre="Del sur", linea=cls.sur, alta=octubre)

    @classmethod
    def usuario(cls, nombre, rol, *lineas):
        u = User.objects.create_user(nombre, first_name=nombre.capitalize())
        permisos.asignar_rol(u, rol)
        for linea in lineas:
            linea.miembros.add(u)
        return u

    def setUp(self):
        self.client.force_login(self.ana)

    def celda(self, cuenta, campo, valor, original=None):
        datos = {"valor": valor} if original is None else {"valor": valor, "original": original}
        return self.client.post(reverse("hoja_cuenta:celda", args=[cuenta.pk, campo]), datos, **AJAX)

    def masivo(self, campo, valor, *cuentas, previa=False):
        datos = {"campo": campo, "valor": valor, "ids": [str(c.pk) for c in cuentas]}
        if previa:
            datos["previa"] = "1"
        return self.client.post(reverse("hoja_cuenta:masivo"), datos, **AJAX)

    def hoja(self, **params):
        return self.client.get(reverse("hoja_cuenta:hoja"), params)


ajustes = override_settings(ROOT_URLCONF="tests.hoja_urls", LOGIN_URL="/entrar/")


@ajustes
class ConvertirTests(Base):
    def convertir(self, campo, texto, **opciones):
        return (
            HojaCuentas().columna(campo).convertir(texto, self.ana)
            if not opciones
            else columna(campo, **opciones).convertir(texto, self.ana)
        )

    def test_dinero_con_signo_y_comas(self):
        """gardenia EdicionTests.test_monto_acepta_formato_con_signo_y_comas."""
        self.assertEqual(self.convertir("saldo", "$12,500.50"), Decimal("12500.50"))
        self.assertEqual(self.convertir("saldo", "7.125"), Decimal("7.13"))

    def test_numero_invalido_dice_por_que(self):
        with self.assertRaisesMessage(ValidationError, "no es una cantidad"):
            self.convertir("saldo", "mucho")
        with self.assertRaisesMessage(ValidationError, "no es un número entero"):
            self.convertir("cantidad", "12.5")
        self.assertEqual(self.convertir("cantidad", "1,200"), 1200)

    def test_fecha_y_vaciar(self):
        """gardenia EdicionTests.test_fecha_y_vaciar, con día/mes/año además de ISO."""
        self.assertEqual(self.convertir("vence", "2026-12-01"), date(2026, 12, 1))
        self.assertEqual(self.convertir("vence", "01/12/2026"), date(2026, 12, 1))
        self.assertIsNone(self.convertir("vence", ""))
        with self.assertRaisesMessage(ValidationError, "dd/mm/aaaa"):
            self.convertir("vence", "pronto")

    def test_si_no(self):
        self.assertTrue(self.convertir("activa", "sí"))
        self.assertFalse(self.convertir("activa", "no"))
        with self.assertRaisesMessage(ValidationError, "Sí o No"):
            self.convertir("activa", "quizá")
        with self.assertRaisesMessage(ValidationError, "no puede quedar vacío"):
            self.convertir("activa", "")

    def test_opcion_fuera_de_la_lista(self):
        self.assertEqual(self.convertir("estado", "cerrada"), "cerrada")
        with self.assertRaisesMessage(ValidationError, "Elige una opción"):
            self.convertir("estado", "borrada")

    def test_fk_existente_inexistente_y_basura(self):
        self.assertEqual(self.convertir("responsable", str(self.laura.pk)), self.laura)
        self.assertIsNone(self.convertir("responsable", ""))
        for basura in ("999999", "abc", "1.5"):
            with self.assertRaisesMessage(ValidationError, "Elige una opción"):
                self.convertir("responsable", basura)

    def test_fk_solo_entre_sus_relacionados(self):
        solo_mario = columna("responsable", relacionados=lambda u: Persona.objects.filter(nombre="Mario"))
        with self.assertRaises(ValidationError):
            solo_mario.convertir(str(self.laura.pk), self.ana)
        self.assertEqual(solo_mario.convertir(str(self.mario.pk), self.ana), self.mario)


@ajustes
class EdicionTests(Base):
    def test_editar_por_la_celda(self):
        """gardenia EdicionTests.test_editar_etapa_por_la_celda: la respuesta trae el texto ya legible."""
        r = self.celda(self.c1, "estado", "en_proceso")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"ok": True, "valor": "en_proceso", "texto": "En proceso"})
        self.c1.refresh_from_db()
        self.assertEqual(self.c1.estado, "en_proceso")

    def test_dinero_por_la_vista(self):
        r = self.celda(self.c1, "saldo", "$12,500.50")
        self.assertEqual(r.json()["texto"], "$12,500.50")
        self.assertEqual(r.json()["valor"], "12500.50")

    def test_invalido_regresa_error_y_no_guarda(self):
        """gardenia EdicionTests.test_monto_invalido_regresa_celda_con_error_y_no_guarda."""
        r = self.celda(self.c1, "saldo", "mucho")
        self.assertEqual(r.status_code, 400)
        self.assertIn("no es una cantidad", r.json()["error"])
        self.c1.refresh_from_db()
        self.assertEqual(self.c1.saldo, Decimal("100.00"))
        self.assertFalse(historial(self.c1).exists())

    def test_valida_con_el_campo_y_el_clean_del_modelo(self):
        self.assertIn("Asegúrese", self.celda(self.c1, "nombre", "x" * 61).json()["error"])
        self.assertEqual(self.celda(self.c1, "cantidad", "-1").status_code, 400)
        r = self.celda(self.c1, "estado", "cerrada")
        self.assertEqual(r.json()["error"], "No se puede cerrar con saldo pendiente.")
        self.c1.refresh_from_db()
        self.assertEqual((self.c1.nombre, self.c1.cantidad, self.c1.estado), ("Ánfora", 3, "abierta"))

    def test_vaciar_y_fk(self):
        self.assertEqual(self.celda(self.c1, "saldo", "").json()["texto"], "")
        self.assertEqual(self.celda(self.c1, "responsable", str(self.laura.pk)).json()["texto"], "Laura Pérez")
        self.c1.refresh_from_db()
        self.assertEqual((self.c1.saldo, self.c1.responsable), (None, self.laura))

    def test_guarda_solo_ese_campo_y_el_auto_now(self):
        antes = self.c1.actualizado
        Cuenta.objects.filter(pk=self.c1.pk).update(nombre="Cambiado por otro")
        self.celda(self.c1, "cantidad", "9")
        self.c1.refresh_from_db()
        self.assertEqual((self.c1.nombre, self.c1.cantidad), ("Cambiado por otro", 9))
        self.assertGreater(self.c1.actualizado, antes)

    def test_campo_desconocido_solo_lectura_y_metodo(self):
        """gardenia EdicionTests.test_campo_desconocido (400); de solo lectura no se escribe aunque se pida."""
        self.assertEqual(self.celda(self.c1, "contrasena", "1").status_code, 400)
        self.assertEqual(self.celda(self.c1, "telefono", "1").status_code, 403)
        self.assertEqual(self.celda(self.c1, "alta", "2026-01-01").status_code, 403)
        url = reverse("hoja_cuenta:celda", args=[self.c1.pk, "nombre"])
        self.assertEqual(self.client.get(url).status_code, 405)


@ajustes
class ConflictoTests(Base):
    def test_otro_lo_cambio_responde_409_con_el_valor_actual(self):
        Cuenta.objects.filter(pk=self.c1.pk).update(saldo=Decimal("200"))
        r = self.celda(self.c1, "saldo", "150", original="100.00")
        self.assertEqual(r.status_code, 409)
        datos = r.json()
        self.assertTrue(datos["conflicto"])
        self.assertEqual((datos["valor"], datos["texto"]), ("200.00", "$200.00"))
        self.assertIn("$200.00", datos["error"])
        self.c1.refresh_from_db()
        self.assertEqual(self.c1.saldo, Decimal("200.00"))

    def test_insistir_con_el_original_nuevo_guarda(self):
        Cuenta.objects.filter(pk=self.c1.pk).update(saldo=Decimal("200"))
        self.assertEqual(self.celda(self.c1, "saldo", "150", original="100.00").status_code, 409)
        self.assertEqual(self.celda(self.c1, "saldo", "150", original="200.00").status_code, 200)

    def test_el_mismo_original_guarda_y_otros_campos_no_cuentan(self):
        Cuenta.objects.filter(pk=self.c1.pk).update(nombre="Otro")
        self.assertEqual(self.celda(self.c1, "saldo", "150", original="100.00").status_code, 200)
        self.assertEqual(self.celda(self.c1, "responsable", str(self.laura.pk), original="").status_code, 200)

    def test_vacio_contra_vacio_no_es_conflicto(self):
        self.assertEqual(self.celda(self.c3, "vence", "2026-11-02", original="").status_code, 200)
        self.assertEqual(self.celda(self.c3, "vence", "", original="").status_code, 409)


@ajustes
class PermisosTests(Base):
    def test_exige_sesion(self):
        """gardenia PermisosTests.test_hoja_exige_sesion; a fetch, 401 JSON con login y no un 302."""
        self.client.logout()
        r = self.hoja()
        self.assertEqual(r.status_code, 302)
        self.assertIn("/entrar/", r["Location"])
        r = self.celda(self.c1, "nombre", "x")
        self.assertEqual(r.status_code, 401)
        self.assertIn("login", r.json())

    def test_no_muestra_lo_ajeno(self):
        """gardenia PermisosTests.test_vista_hoja_no_muestra_lo_ajeno."""
        r = self.hoja()
        self.assertContains(r, "Ánfora")
        self.assertNotContains(r, "Del sur")

    def test_celda_ajena_o_pk_basura_da_404(self):
        """gardenia PermisosTests.test_celda_ajena_da_404."""
        self.assertEqual(self.celda(self.ajena, "nombre", "mío").status_code, 404)
        r = self.client.post(reverse("hoja_cuenta:celda", args=["abc", "nombre"]), {"valor": "x"}, **AJAX)
        self.assertEqual(r.status_code, 404)
        self.ajena.refresh_from_db()
        self.assertEqual(self.ajena.nombre, "Del sur")

    def test_quien_solo_ve_no_escribe(self):
        self.client.force_login(self.lector)
        r = self.hoja()
        self.assertContains(r, "Ánfora")
        self.assertNotContains(r, 'aria-readonly="false"')
        self.assertNotContains(r, "data-dm-hoja-marca")
        self.assertEqual(self.celda(self.c1, "nombre", "x").status_code, 403)
        self.assertEqual(self.masivo("estado", "cerrada", self.c3).status_code, 403)

    def test_sin_rol_no_entra(self):
        self.client.force_login(User.objects.create_user("nadie"))
        self.assertEqual(self.hoja().status_code, 403)

    def test_permiso_por_campo(self):
        """gardenia PermisosTests.test_vendedora_no_puede_reasignar: la línea solo la cambia quien administra."""
        self.assertEqual(self.celda(self.c1, "linea", str(self.sur.pk)).status_code, 403)
        self.client.force_login(self.jefa)
        self.assertEqual(self.celda(self.c1, "linea", str(self.sur.pk)).status_code, 200)

    def test_regla_por_fila_del_proyecto(self):
        self.assertEqual(self.celda(self.c2, "saldo", "1").status_code, 403)
        self.assertEqual(self.celda(self.c2, "nombre", "Bruma 2").status_code, 200)
        fila = self.hoja().content.decode().split(f'data-pk="{self.c2.pk}"')[1].split("</tr>")[0]
        self.assertIn('data-campo="saldo" data-etiqueta="Saldo" aria-readonly="true"', fila)

    def test_hoja_sin_modulo_basta_la_sesion(self):
        self.client.force_login(User.objects.create_user("nadie"))
        r = self.client.get(reverse("hoja_libre:hoja"))
        self.assertContains(r, "Del sur")
        self.assertContains(r, f'href="/cuentas/{self.c1.pk}/ficha/"')
        url = reverse("hoja_libre:celda", args=[self.ajena.pk, "saldo"])
        self.assertEqual(self.client.post(url, {"valor": "5"}, **AJAX).status_code, 200)


@ajustes
class AuditoriaTests(Base):
    def test_celda_deja_registro_con_quien_y_que(self):
        self.celda(self.c1, "saldo", "150")
        r = historial(self.c1).get()
        self.assertEqual((r.evento, r.usuario, r.origen), (Evento.CAMPO, self.ana, "hoja"))
        self.assertEqual(r.cambios, {"saldo": ["100.00", "150.00"]})

    def test_campo_de_estado_cuenta_como_cambio_de_estado(self):
        self.celda(self.c1, "estado", "en_proceso")
        r = historial(self.c1).get()
        self.assertEqual((r.evento, r.estado_campo, r.estado_valor), (Evento.ESTADO, "estado", "en_proceso"))

    def test_guardar_sin_cambiar_no_ensucia(self):
        self.celda(self.c1, "saldo", "100")
        self.assertFalse(historial(self.c1).exists())


@ajustes
class MasivoTests(Base):
    def test_previa_cuenta_y_nombra_sin_permiso_sin_cambiar_nada(self):
        r = self.masivo("saldo", "0", self.c1, self.c2, self.ajena, previa=True)
        datos = r.json()
        self.assertEqual(datos["cambiarian"], 1)
        self.assertEqual([f["titulo"] for f in datos["sin_permiso"]], ["Bruma"])
        self.assertEqual(datos["no_encontradas"], 1, "la ajena se cuenta pero no se nombra")
        self.assertNotIn("Del sur", r.content.decode())
        self.c1.refresh_from_db()
        self.assertEqual(self.c1.saldo, Decimal("100.00"))

    def test_aplica_resume_y_audita_cada_fila(self):
        r = self.masivo("estado", "en_proceso", self.c1, self.c3, self.c2)
        datos = r.json()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(datos["mensaje"], "Se cambió «Estado» en 3 filas.")
        self.assertEqual({c["texto"] for c in datos["cambiadas"]}, {"En proceso"})
        self.assertEqual(Cuenta.objects.filter(estado="en_proceso").count(), 3)
        registros = Registro.objects.filter(origen="hoja-masiva")
        self.assertEqual(registros.count(), 3)
        self.assertEqual({r.usuario for r in registros}, {self.ana})

    def test_sin_permiso_se_reporta_y_no_detiene_a_las_demas(self):
        datos = self.masivo("saldo", "0", self.c1, self.c2).json()
        self.assertIn("No se pudieron 1 por permisos: «Bruma».", datos["mensaje"])
        self.c1.refresh_from_db()
        self.c2.refresh_from_db()
        self.assertEqual((self.c1.saldo, self.c2.saldo), (Decimal("0.00"), Decimal("50.00")))

    def test_todo_o_nada(self):
        """Cerrar con saldo no pasa el clean del modelo: Ánfora falla y Cedro, que sí podía, tampoco cambia."""
        r = self.masivo("estado", "cerrada", self.c3, self.c1)
        self.assertEqual(r.status_code, 400)
        datos = r.json()
        self.assertEqual([f["titulo"] for f in datos["filas"]], ["Ánfora"])
        self.assertIn("No se cambió ninguna fila", datos["error"])
        self.assertIn("No se puede cerrar con saldo pendiente.", datos["error"])
        self.assertFalse(Cuenta.objects.filter(estado="cerrada").exists())
        self.assertFalse(Registro.objects.exists())

    def test_valor_invalido_columna_y_seleccion(self):
        self.assertIn("Sí o No", self.masivo("activa", "quizá", self.c1).json()["error"])
        self.assertEqual(self.masivo("telefono", "1", self.c1).status_code, 400)
        self.assertEqual(self.masivo("nada", "1", self.c1).status_code, 400)
        self.assertEqual(self.masivo("estado", "cerrada").status_code, 400)

    def test_ninguna_se_puede(self):
        r = self.masivo("linea", str(self.sur.pk), self.c1, self.c3)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(len(r.json()["sin_permiso"]), 2)

    def test_tope_de_filas(self):
        with mock.patch.object(HojaCuentas, "max_masivo", 2):
            r = self.masivo("estado", "en_proceso", self.c1, self.c2, self.c3)
        self.assertEqual(r.status_code, 400)
        self.assertIn("hasta 2", r.json()["error"])

    def test_editar_varios_del_proyecto_recibe_valores_de_python(self):
        vistos = []
        with mock.patch.object(HojaCuentas, "editar_varios", lambda self, objetos, cambios, u: vistos.append(cambios)):
            self.masivo("saldo", "$1,000", self.c1)
        self.assertEqual(vistos, [{"saldo": Decimal("1000.00")}])


@ajustes
class FiltrosTests(Base):
    def nombres(self, usuario=None, **params):
        qs, estado = HojaCuentas().filtrar(usuario or self.jefa, params)
        return [c.nombre for c in qs], estado

    def test_mes_especifico(self):
        """gardenia FiltrosTests.test_mes_especifico (con djangom.periodo)."""
        nombres, estado = self.nombres(mes="2026-09")
        self.assertEqual(nombres, ["Ánfora"])
        self.assertEqual(estado.periodo.etiqueta, "Septiembre 2026")

    def test_rango_invertido_se_corrige(self):
        """gardenia FiltrosTests.test_rango_invertido_se_corrige."""
        nombres, _ = self.nombres(periodo="rango", desde="2026-10-31", hasta="2026-10-01")
        self.assertEqual(nombres, ["Bruma", "Cedro", "Del sur"])

    def test_mes_invalido_avisa_y_no_filtra(self):
        """gardenia FiltrosTests.test_mes_invalido_avisa."""
        nombres, estado = self.nombres(mes="2026-13")
        self.assertEqual(len(nombres), 4)
        self.assertTrue(estado.avisos)

    def test_busqueda_sin_acentos_y_por_telefono(self):
        """gardenia FiltrosTests.test_busqueda_por_telefono_con_espacios."""
        self.assertEqual(self.nombres(q="anfora")[0], ["Ánfora"])
        self.assertEqual(self.nombres(q="1234 5678")[0], ["Ánfora"])
        self.assertEqual(self.nombres(q="(33) 1234-5678")[0], ["Ánfora"])

    def test_filtros_de_opcion_fk_y_si_no(self):
        self.assertEqual(self.nombres(estado="cancelada")[0], ["Bruma"])
        self.assertEqual(self.nombres(linea=str(self.sur.pk))[0], ["Del sur"])
        self.assertEqual(self.nombres(activa="no")[0], ["Cedro"])
        Cuenta.objects.create(nombre="Huérfana")
        admin = User.objects.create_superuser("admin")
        self.assertEqual(self.nombres(admin, linea="ninguno")[0], ["Huérfana"])

    def test_filtro_invalido_se_ignora_con_aviso(self):
        nombres, estado = self.nombres(estado="borrada")
        self.assertEqual(len(nombres), 4)
        self.assertIn("Estado", estado.avisos[0])

    def test_alcance_por_fila_antes_de_filtrar(self):
        self.assertEqual(self.nombres(self.ana, linea=str(self.sur.pk))[0], [])

    def test_vacios_al_final_en_los_dos_sentidos(self):
        """gardenia FiltrosTests.test_sin_nombre_va_al_final_al_ordenar_por_nombre; también los nulos."""
        Cuenta.objects.create(nombre="", linea=self.norte)
        self.assertEqual(self.nombres(orden="nombre")[0][-1], "")
        self.assertEqual(self.nombres(orden="-nombre")[0], ["Del sur", "Cedro", "Bruma", "Ánfora", ""])
        self.assertEqual(self.nombres(orden="saldo")[0][:2], ["Bruma", "Ánfora"])
        self.assertEqual(self.nombres(orden="-saldo")[0][:2], ["Ánfora", "Bruma"])

    def test_orden_por_fk_con_su_expresion(self):
        self.assertEqual(self.nombres(orden="-linea")[0][0], "Del sur")

    def test_orden_desconocido_vuelve_al_de_la_hoja(self):
        """gardenia FiltrosTests.test_orden_desconocido_vuelve_al_default."""
        nombres, estado = self.nombres(orden="password")
        self.assertEqual(estado.orden, "")
        self.assertEqual(nombres, ["Ánfora", "Bruma", "Cedro", "Del sur"])
        self.assertTrue(estado.avisos)


@ajustes
class PaginaTests(Base):
    def test_celdas_con_su_original_y_los_editores(self):
        r = self.hoja()
        html = r.content.decode()
        self.assertIn('data-campo="saldo" data-etiqueta="Saldo" data-original="100.00" aria-readonly="false"', html)
        self.assertIn('id="dm-hoja-editores"', html)
        self.assertIn('"estado": {"editor": "opcion"', html)
        self.assertIn('data-url-celda="/cuentas/celda/__pk__/__campo__/"', html)
        self.assertNotIn('"telefono"', html.split('id="dm-hoja-editores"')[1].split("</script>")[0])
        self.assertIn("djangom/hoja/hoja.js", html)

    def test_encabezado_ordena_con_aria_sort(self):
        r = self.hoja(orden="-saldo", estado="abierta")
        self.assertContains(r, 'aria-sort="descending"')
        self.assertContains(r, 'href="?estado=abierta&amp;orden=saldo"')
        self.assertContains(r, '<input type="hidden" name="orden" value="-saldo">')

    def test_paginacion_conserva_los_filtros(self):
        Cuenta.objects.bulk_create(Cuenta(nombre=f"Extra {i:02}", linea=self.norte) for i in range(25))
        r = self.hoja(q="extra")
        self.assertContains(r, "1–20 de 25")
        self.assertContains(r, 'href="?q=extra&amp;pagina=2" rel="next"')
        self.assertContains(self.hoja(q="extra", pagina="2"), "Extra 24")

    def test_sin_filas(self):
        self.assertContains(self.hoja(q="zzz"), "Nada coincide")

    def test_periodo_se_elige_y_se_quita(self):
        self.assertContains(self.hoja(), 'href="?periodo=este_mes"')
        r = self.hoja(mes="2026-09")
        self.assertContains(r, "Quitar periodo")
        self.assertContains(r, "data-periodo")


@ajustes
class OpcionesTests(Base):
    def opciones(self, campo="responsable", **params):
        return self.client.get(reverse("hoja_cuenta:opciones", args=[campo]), params, **AJAX)

    def test_busca_sin_acentos(self):
        datos = self.opciones(q="perez").json()
        self.assertEqual(datos["opciones"], [{"valor": str(self.laura.pk), "texto": "Laura Pérez"}])
        self.assertTrue(datos["vacio"])
        self.assertEqual(len(self.opciones().json()["opciones"]), 2)

    def test_limite_y_columna_sin_opciones(self):
        Persona.objects.bulk_create(Persona(nombre=f"P{i}") for i in range(30))
        self.assertEqual(len(self.opciones().json()["opciones"]), 20)
        self.assertEqual(self.opciones("nombre").status_code, 400)


@ajustes
class ExportarTests(Base):
    def filas(self, respuesta):
        libro = load_workbook(BytesIO(respuesta.content))
        return [list(f) for f in libro.worksheets[0].iter_rows(min_row=5, values_only=True)], libro

    def test_exporta_lo_filtrado_y_visible(self):
        """gardenia ExportarTests.test_exporta_lo_filtrado_y_visible: lo ajeno no sale aunque coincida."""
        r = self.client.get(reverse("hoja_cuenta:exportar"), {"q": "a"})
        self.assertEqual(r.status_code, 200)
        filas, libro = self.filas(r)
        self.assertEqual(filas[0][:4], ["Nombre", "Teléfono", "Cantidad", "Saldo"])
        self.assertEqual([f[0] for f in filas[1:]], ["Ánfora", "Bruma"])
        self.assertEqual(filas[1][3], 100, "el dinero sale como número")
        self.assertEqual(filas[1][5], "Abierta")
        metadatos = [f for f in libro["Metadatos"].iter_rows(values_only=True)]
        self.assertIn(("Búsqueda", "a"), [tuple(f[:2]) for f in metadatos])

    def test_todas_las_paginas(self):
        Cuenta.objects.bulk_create(Cuenta(nombre=f"Extra {i:02}", linea=self.norte) for i in range(25))
        filas, _ = self.filas(self.client.get(reverse("hoja_cuenta:exportar"), {"q": "extra"}))
        self.assertEqual(len(filas) - 1, 25)


class BusquedaNormalizadaTests(TestCase):
    """Banco de carga 2026-10-31: la hoja buscaba en campos sueltos recalculando el texto sin acentos en cada fila,
    ordenaba por SinAcentos(campo) sobre la tabla entera, y cada filtro FK de usuarios instanciaba hasta 500 User por
    carga. Ahora usa el CampoBusqueda del modelo si lo tiene, ordena por la columna guardada y lee el filtro con
    values_list."""

    @classmethod
    def setUpTestData(cls):
        from djangom.contactos.models import Contacto, PersonaDeContacto

        cls.zapata = Contacto.objects.create(nombre="Zapata", rfc="ZAP010101AB1")
        cls.anfora = Contacto.objects.create(nombre="Ánfora", nombre_comercial="Papelería Ébano")
        PersonaDeContacto.objects.create(contacto=cls.anfora, nombre="Rubén", principal=True)
        PersonaDeContacto.objects.create(contacto=cls.anfora, nombre="Rubén Núñez")

    def hoja(self, **atributos):
        from djangom.contactos.models import Contacto

        return type("HojaContactos", (Hoja,), {"modelo": Contacto, "columnas": [Columna("nombre")], **atributos})()

    def test_campos_sueltos_que_cubre_un_campo_busqueda(self):
        from djangom.contactos.models import Contacto
        from djangom.texto import con_campos_busqueda
        from djangom.ventas.models import Venta

        todos = ["nombre", "nombre_comercial", "razon_social", "rfc", "correo"]
        self.assertEqual(con_campos_busqueda(Contacto, [*todos, "notas"]), ["busqueda", "notas"])
        # «nombre» tiene su columna exacta (nombre_orden); «rfc» no, y la de busqueda traería de más.
        self.assertEqual(con_campos_busqueda(Contacto, ["nombre", "rfc"]), ["nombre_orden", "rfc"])
        self.assertEqual(
            con_campos_busqueda(Contacto, ["personas__nombre", "personas__correo"]), ["personas__busqueda"]
        )
        cliente = [f"cliente__{c}" for c in todos]
        self.assertEqual(
            con_campos_busqueda(Venta, ["folio", *cliente, "folio_pedido"]), ["busqueda", "cliente__busqueda"]
        )

    def test_busca_por_la_columna_con_los_mismos_resultados(self):
        hoja = self.hoja(busqueda=("nombre", "nombre_comercial", "razon_social", "rfc", "correo", "personas__nombre",
                                   "personas__correo"))  # fmt: skip
        usuario = User.objects.create_user("ana")
        qs, _ = hoja.filtrar(usuario, {"q": "ANFORA ebano"})
        self.assertEqual(list(qs), [self.anfora])
        qs, _ = hoja.filtrar(usuario, {"q": "nunez"})
        self.assertEqual(list(qs), [self.anfora])  # una vez, aunque empaten dos personas
        sql = str(qs.query).upper()
        self.assertNotIn("DISTINCT", sql)
        self.assertNotIn("REPLACE(", sql.split(" ORDER BY ")[0])

    def test_campos_que_ningun_campo_busqueda_cubre_exacto_prefiltran_por_el_que_los_trae(self):
        """Banco de carga (2026-10-31): con busqueda=(nombre, nombre_comercial, correo) la hoja calculaba TRANSLATE por
        fila sobre los 20 mil contactos (447 ms en `?q=perez`). Ahora pide cada palabra también en `busqueda`, que trae
        esos campos y tiene índice trigrama, sin cambiar qué filas coinciden: el RFC, que `busqueda` trae y la hoja no
        declara, sigue sin encontrar."""
        hoja = self.hoja(busqueda=("nombre", "nombre_comercial", "correo"))
        usuario = User.objects.create_user("ana")
        qs, _ = hoja.filtrar(usuario, {"q": "EBANO anfora"})
        self.assertEqual(list(qs), [self.anfora])
        self.assertRegex(str(qs.query).upper(), r'"BUSQUEDA"(::TEXT)? LIKE')
        qs, _ = hoja.filtrar(usuario, {"q": "zap010101"})
        self.assertEqual(list(qs), [])
        qs, _ = hoja.filtrar(usuario, {"q": "zapata"})
        self.assertEqual(list(qs), [self.zapata])

    def test_ordena_por_la_columna_guardada(self):
        hoja = self.hoja(columnas=[Columna("nombre", ordenar_por="busqueda_nombres")])
        usuario = User.objects.create_user("ana")
        qs, _ = hoja.filtrar(usuario, {"orden": "nombre"})
        self.assertEqual(list(qs), [self.anfora, self.zapata])
        self.assertNotIn("REPLACE(", str(qs.query).upper())
        qs, _ = hoja.filtrar(usuario, {"orden": "-nombre"})
        self.assertEqual(list(qs), [self.zapata, self.anfora])

    def test_un_campo_busqueda_de_ese_solo_campo_se_usa_para_ordenar(self):
        from djangom.compras.models import OrdenCompra
        from djangom.hoja.hoja import Estado as EstadoHoja

        hoja = type("HojaOrdenes", (Hoja,), {"modelo": OrdenCompra, "columnas": [Columna("folio", solo_lectura=True)]})
        sql = str(hoja().ordenar(OrdenCompra.objects.all(), "folio", EstadoHoja()).query).upper()
        self.assertNotIn("REPLACE(", sql)
        self.assertIn('ORDER BY CASE WHEN "DJANGOM_COMPRAS_ORDENCOMPRA"."FOLIO" = ', sql.replace("''", "'"))
        self.assertIn('"DJANGOM_COMPRAS_ORDENCOMPRA"."BUSQUEDA" ASC', sql)

    def test_filtro_de_usuarios_sin_instanciar_cada_uno(self):
        from djangom.contactos.models import Contacto

        User.objects.create_user("beto", first_name="Beto", last_name="Ruiz")
        filtro = Filtro("responsable").preparar(Contacto)
        with self.assertNumQueries(1):
            opciones = filtro.lista(None)
        self.assertIn("Beto Ruiz", dict(opciones).values())


@ajustes
class CsrfTests(Base):
    """La hoja no tiene formulario: sin cookie csrftoken previa, los POST de nucleo.js daban 403. djangom/base.html
    pone el token en hx-headers del <body>, y pedirlo fija la cookie."""

    def test_sin_cookie_previa_la_pagina_deja_editar_una_celda(self):
        import json
        import re

        from django.test import Client

        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.ana)
        self.assertNotIn("csrftoken", cliente.cookies)
        pagina = cliente.get(reverse("hoja_cuenta:hoja"))
        self.assertIn("csrftoken", pagina.cookies)
        token = json.loads(re.search(r"hx-headers='([^']+)'", pagina.content.decode())[1])["X-CSRFToken"]
        url = reverse("hoja_cuenta:celda", args=[self.c1.pk, "estado"])
        self.assertEqual(cliente.post(url, {"valor": "en_proceso"}, **AJAX).status_code, 403)
        r = cliente.post(url, {"valor": "en_proceso"}, HTTP_X_CSRFTOKEN=token, **AJAX)
        self.assertEqual(r.status_code, 200)
        self.c1.refresh_from_db()
        self.assertEqual(self.c1.estado, "en_proceso")


@ajustes
class RelacionadosConAlcanceTests(Base):
    """Auditoría de seguridad run-1, 2026-11-15, `hoja.fk_relacionados_sin_alcance`: `opciones_fk` ya pasaba por
    `permisos.visibles`, pero la celda FK aceptaba la pk de un relacionado que el usuario no ve (y pintaba su nombre) y
    el filtro de una FK listaba todas las filas del modelo relacionado."""

    def setUp(self):
        super().setUp()
        self.addCleanup(registro.restaurar, registro.copia())
        permisos.registrar_alcance(Persona, lambda u, qs: qs.exclude(nombre="Mario"))
        permisos.registrar_alcance(Linea, permisos.solo_de("pk", lambda u: u.lineas_prueba.values("pk")))

    def test_la_celda_no_acepta_un_relacionado_que_no_ve(self):
        r = self.celda(self.c1, "responsable", str(self.mario.pk))
        self.assertEqual(r.status_code, 400)
        self.assertNotIn("Mario", r.content.decode())
        self.c1.refresh_from_db()
        self.assertIsNone(self.c1.responsable_id)
        self.assertEqual(self.celda(self.c1, "responsable", str(self.laura.pk)).status_code, 200)
        r = self.masivo("responsable", str(self.mario.pk), self.c1, self.c2)
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Cuenta.objects.filter(responsable=self.mario).exists())

    def test_el_filtro_solo_lista_lo_que_ve(self):
        from django.http import QueryDict

        _, estado = HojaCuentas().filtrar(self.ana, QueryDict())
        lineas = next(opciones for f, _, opciones in estado.filtros if f.campo == "linea")
        self.assertEqual([v for v, _ in lineas if v != Filtro.NINGUNO], [str(self.norte.pk)])
        _, estado = HojaCuentas().filtrar(self.ana, QueryDict(f"linea={self.sur.pk}"))
        self.assertTrue(estado.avisos)
        _, estado = HojaCuentas().filtrar(self.jefa, QueryDict())
        lineas = next(opciones for f, _, opciones in estado.filtros if f.campo == "linea")
        self.assertEqual(len([v for v, _ in lineas if v != Filtro.NINGUNO]), 2)
