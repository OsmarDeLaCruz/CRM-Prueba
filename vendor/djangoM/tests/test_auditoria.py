"""djangom.auditoria: bitácora genérica, diff de campos, último paso a un estado e historial.

Portadas de Creativo (CambioPago en crm/tests/test_reglas.py: el cambio queda con su antes y después, guardar sin
cambios no ensucia; CambioEstatus en test_analitica.py CanceladosTest: un cancelado cuenta por su último paso a
Cancelado, y sin paso no hay fecha) y de cimejal (crm/tests/test_empresas.py: H45, el alta deja la etapa inicial
en la bitácora; R11, la corrección queda con nota; las bajas y reactivaciones quedan en orden con su usuario).
Las de la unión (tipos en el diff, pk UUID, rollback, Subquery sobre un queryset, plantilla sin N+1, mixin) son
nuevas.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.utils import timezone

from djangom.auditoria import (
    Evento,
    Registro,
    cambios_entre,
    foto,
    historial,
    nuevo_registro,
    registrar,
    registros_de,
    ultimo_paso_a,
)
from tests.app_prueba.models import Caso, CasoUuid, Estado, Persona

User = get_user_model()
CAMPOS = ["titulo", "estado", "monto", "vence", "responsable", "urgente", "alta"]


def momento(dia: date, hora: int = 12, minuto: int = 0) -> datetime:
    return timezone.make_aware(datetime(dia.year, dia.month, dia.day, hora, minuto))


class Datos:
    @classmethod
    def setUpTestData(cls):
        cls.ana = User.objects.create_user("ana", first_name="Ana", last_name="López")
        cls.beto = User.objects.create_user("beto")
        cls.p_ana = Persona.objects.create(nombre="Ana López")
        cls.p_beto = Persona.objects.create(nombre="Beto Ruiz")

    def ficha(self, **campos) -> Caso:
        return Caso.objects.create(**{"titulo": "Revisión", **campos})

    def cambiar_estado(self, ficha, nuevo, usuario=None, fecha=None):
        """Lo que haría el servicio: foto, cambio, guardado y registro en la misma transacción."""
        with transaction.atomic():
            antes = foto(ficha, ["estado"])
            ficha.estado = nuevo
            ficha.save()
            return registrar(
                ficha, usuario, Evento.ESTADO, cambios_entre(antes, ficha, ["estado"]), estado="estado", fecha=fecha
            )


class EscrituraTest(Datos, TestCase):
    def test_el_cambio_queda_en_la_bitacora(self):
        """Creativo (CambioPago): queda el antes y el después de cada campo que cambió, y quién lo cambió."""
        f = self.ficha(urgente=True)
        antes = foto(f, CAMPOS)
        f.estado, f.monto, f.urgente = Estado.EN_PROCESO, Decimal("100"), False
        f.save()
        r = registrar(f, self.ana, Evento.CAMPO, cambios_entre(antes, f, CAMPOS))
        r = Registro.objects.get(pk=r.pk)
        self.assertEqual(
            r.cambios, {"estado": ["abierta", "en_proceso"], "monto": [None, "100"], "urgente": [True, False]}
        )
        self.assertEqual((r.usuario, r.evento, r.objeto, r.objeto_texto), (self.ana, Evento.CAMPO, f, "Revisión"))

    def test_guardar_sin_cambios_no_ensucia_la_bitacora(self):
        """Creativo: un cambio de campo o de estado sin cambios no se escribe."""
        f = self.ficha(monto=Decimal("100.00"))
        antes = foto(f, CAMPOS)
        f.monto = "100"  # lo que llega de un formulario: mismo valor, otro tipo
        f.titulo = "Revisión"
        self.assertEqual(cambios_entre(antes, f, CAMPOS), {})
        self.assertIsNone(registrar(f, self.ana, Evento.CAMPO, {}))
        self.assertIsNone(registrar(f, self.ana, Evento.ESTADO, None))
        self.assertFalse(Registro.objects.exists())

    def test_none_y_vacio_no_son_un_cambio(self):
        f = Caso(pk=1, titulo="")
        self.assertEqual(cambios_entre({"titulo": None}, f, ["titulo"]), {})

    def test_el_alta_registra_el_estado_inicial(self):
        """cimejal H45: el alta no dejaba registro y el historial no decía en qué etapa se registró."""
        f = self.ficha(estado=Estado.EN_PROCESO)
        cambios = cambios_entre(dict.fromkeys(["estado"]), f, ["estado"])
        r = registrar(f, self.ana, Evento.CREADO, cambios, estado="estado")
        self.assertEqual(
            (r.cambios, r.estado_campo, r.estado_valor), ({"estado": [None, "en_proceso"]}, "estado", "en_proceso")
        )
        html = render_to_string("djangom/auditoria/historial.html", {"registros": historial(f)})
        self.assertIn("creó el registro", html)
        self.assertInHTML('<span class="dm-auditoria-campo">Estado:</span> <em>En proceso</em>', html)

    def test_la_nota_libre_exige_texto(self):
        """cimejal R11: una corrección queda en la bitácora con su nota; sin texto no se guarda."""
        f = self.ficha()
        for vacia in ("", "   "):
            with self.assertRaises(ValueError):
                registrar(f, self.ana, Evento.NOTA, nota=vacia)
        r = registrar(f, self.ana, Evento.NOTA, nota="  Se corrigió la fecha.  ")
        self.assertEqual(r.nota, "Se corrigió la fecha.")
        # Un cambio sin campos pero con nota sí se escribe: la nota es el porqué.
        self.assertIsNotNone(registrar(f, self.ana, Evento.ESTADO, {}, nota="Se queda igual por acuerdo."))

    def test_el_historial_va_en_orden_con_su_usuario(self):
        """cimejal (bajas y reactivaciones): cada movimiento en su orden y con quien lo hizo; el más reciente
        primero, y dos en el mismo instante por orden de escritura."""
        f = self.ficha()
        mismo = momento(date(2026, 9, 1))
        self.cambiar_estado(f, Estado.CANCELADA, self.ana, mismo)
        self.cambiar_estado(f, Estado.ABIERTA, self.beto, mismo)
        self.cambiar_estado(f, Estado.CERRADA, None, momento(date(2026, 9, 2)))
        self.assertEqual(
            list(historial(f).values_list("estado_valor", "usuario")),
            [("cerrada", None), ("abierta", self.beto.pk), ("cancelada", self.ana.pk)],
        )

    def test_rollback_no_deja_registro(self):
        """El registro va en la transacción del cambio: si el cambio se revierte, el registro también."""
        f = self.ficha()
        with self.assertRaises(RuntimeError), transaction.atomic():
            self.cambiar_estado(f, Estado.CERRADA, self.ana)
            raise RuntimeError("falla después de registrar")
        self.assertFalse(Registro.objects.exists())
        self.assertEqual(Caso.objects.get(pk=f.pk).estado, Estado.ABIERTA)

    def test_usuario_anonimo_cuenta_como_sin_usuario(self):
        r = registrar(self.ficha(), AnonymousUser(), Evento.NOTA, nota="Desde un proceso.")
        self.assertIsNone(r.usuario)
        self.assertEqual(r.quien, "El sistema")
        with override_settings(DJANGOM={"AUDITORIA_SIN_USUARIO": "Automático"}):
            self.assertEqual(r.quien, "Automático")
        self.assertEqual(registrar(self.ficha(), self.beto, Evento.NOTA, nota="x").quien, "beto")

    def test_nuevo_registro_para_bulk_create(self):
        """Creativo (pagar una relación): muchos objetos de una vez, con origen para leerlos después."""
        fichas = [self.ficha(titulo=f"F{i}") for i in range(3)]
        Registro.objects.bulk_create(
            [
                nuevo_registro(
                    f, self.ana, Evento.ESTADO, {"estado": ["abierta", "cerrada"]}, estado="estado", origen="lote"
                )
                for f in fichas
            ]
        )
        self.assertEqual(registros_de(Caso).filter(origen="lote", estado_valor="cerrada").count(), 3)

    def test_el_estado_que_no_cambio_no_se_marca(self):
        r = registrar(self.ficha(), self.ana, Evento.CAMPO, {"titulo": ["a", "b"]}, estado="estado")
        self.assertEqual((r.estado_campo, r.estado_valor), ("", ""))

    def test_sin_pk_o_campo_no_concreto(self):
        with self.assertRaises(ValueError):
            registrar(Caso(titulo="x"), self.ana, Evento.NOTA, nota="x")
        with self.assertRaises(ValueError):
            foto(self.p_ana, ["caso"])  # relación inversa


class DiffTest(Datos, TestCase):
    """Los tipos que el JSON pierde (Decimal, fecha, FK, choices) se guardan sin pérdida y se muestran legibles."""

    def test_valores_json_de_cada_tipo(self):
        f = self.ficha(responsable=self.p_ana, monto=Decimal("10.00"))
        antes = foto(f, CAMPOS)
        f.monto, f.vence, f.responsable = Decimal("1234.50"), date(2026, 10, 3), self.p_beto
        f.alta = momento(date(2026, 10, 3), 10, 41)
        f.estado = Estado.EN_PROCESO
        cambios = cambios_entre(antes, f, CAMPOS)
        self.assertEqual(
            cambios,
            {
                "estado": ["abierta", "en_proceso"],
                "monto": ["10.00", "1234.50"],
                "vence": [None, "2026-10-03"],
                "responsable": [
                    {"pk": self.p_ana.pk, "texto": "Ana López"},
                    {"pk": self.p_beto.pk, "texto": "Beto Ruiz"},
                ],
                "alta": [None, f.alta.isoformat()],
            },
        )

    def test_lineas_legibles(self):
        f = self.ficha(responsable=self.p_ana, monto=Decimal("10.00"), urgente=True)
        antes = foto(f, CAMPOS)
        f.monto, f.vence, f.responsable, f.urgente = Decimal("1234.50"), date(2026, 10, 3), self.p_beto, False
        f.alta = timezone.make_aware(datetime(2026, 10, 3, 16, 41), UTC)  # 10:41 en Ciudad de México
        f.estado = Estado.EN_PROCESO
        f.save()
        r = registrar(f, self.ana, Evento.CAMPO, cambios_entre(antes, f, CAMPOS))
        r = historial(f).get(pk=r.pk)
        self.assertEqual(
            [tuple(linea) for linea in r.lineas],
            [
                ("Estado", "Abierta", "En proceso"),
                ("Monto", "10.00", "1,234.50"),
                ("Vence el", "", "3 oct 2026"),
                ("Responsable", "Ana López", "Beto Ruiz"),
                ("Urgente", "Sí", "No"),
                ("Alta", "", "3 oct 2026 10:41"),
            ],
        )
        self.assertEqual([linea.verbo for linea in r.lineas], ["cambio", "cambio", "fijo", "cambio", "cambio", "fijo"])

    def test_la_fk_conserva_su_texto_de_ese_momento(self):
        f = self.ficha()
        antes = foto(f, ["responsable"])
        f.responsable = self.p_ana
        r = registrar(f, self.ana, Evento.CAMPO, cambios_entre(antes, f, ["responsable"]))
        Persona.objects.filter(pk=self.p_ana.pk).update(nombre="Otro nombre")
        self.assertEqual(Registro.objects.get(pk=r.pk).lineas[0].despues, "Ana López")

    def test_fk_que_cambio_sin_objeto_cargado(self):
        """Entre dos fotos (solo ids) el texto sale de una consulta por FK que cambió."""
        with self.assertNumQueries(2):
            cambios = cambios_entre(
                {"responsable": self.p_ana.pk}, {"responsable": self.p_beto.pk}, ["responsable"], modelo=Caso
            )
        self.assertEqual(cambios["responsable"][1], {"pk": self.p_beto.pk, "texto": "Beto Ruiz"})
        with self.assertRaises(ValueError):
            cambios_entre({}, {}, ["responsable"])

    def test_fk_a_usuario_por_su_nombre(self):
        """hatch-crm 2026-10-27: «Responsable: dev@demo.hatch» en el historial y «Dante Demo» en Datos. Una FK al
        modelo de usuario se nombra con get_full_name() y, sin nombre, con el username."""
        cambios = cambios_entre({"usuario": self.beto.pk}, {"usuario": self.ana.pk}, ["usuario"], modelo=Registro)
        self.assertEqual(
            cambios["usuario"], [{"pk": self.beto.pk, "texto": "beto"}, {"pk": self.ana.pk, "texto": "Ana López"}]
        )
        r = registrar(self.ficha(), self.ana, Evento.CREADO)
        r.usuario = self.beto
        cargado = cambios_entre({"usuario": self.ana.pk}, r, ["usuario"])  # del objeto ya cargado, sin consulta
        self.assertEqual(cargado["usuario"][1]["texto"], "beto")

    def test_campo_que_ya_no_existe(self):
        r = registrar(self.ficha(), self.ana, Evento.CAMPO, {"viejo": ["a", None]})
        self.assertEqual(tuple(r.lineas[0]), ("viejo", "a", ""))
        self.assertEqual(r.lineas[0].verbo, "quito")


class UuidTest(Datos, TestCase):
    def test_objeto_con_pk_uuid(self):
        f = CasoUuid.objects.create()
        otra = CasoUuid.objects.create()
        r = registrar(f, self.ana, Evento.ESTADO, {"estado": ["abierta", "cerrada"]}, estado="estado")
        self.assertEqual(r.object_id, f.pk.hex)
        self.assertEqual(Registro.objects.get(pk=r.pk).objeto, f)
        self.assertEqual(list(historial(f)), [r])
        self.assertFalse(historial(otra).exists())
        fechas = dict(
            CasoUuid.objects.annotate(cerrada_el=ultimo_paso_a(CasoUuid, "estado", "cerrada")).values_list(
                "pk", "cerrada_el"
            )
        )
        self.assertEqual(fechas, {f.pk: r.fecha, otra.pk: None})


class UltimoPasoTest(Datos, TestCase):
    """Creativo (CanceladosTest): un cancelado cuenta en el periodo de su último paso a Cancelado."""

    def canceladas_en(self, desde: date, hasta: date) -> list[str]:
        return list(
            Caso.objects.filter(estado=Estado.CANCELADA)
            .annotate(cancelada_el=ultimo_paso_a(Caso, "estado", Estado.CANCELADA))
            .filter(cancelada_el__gte=momento(desde, 0), cancelada_el__lt=momento(hasta, 0))
            .values_list("titulo", flat=True)
        )

    def test_por_el_dia_en_que_se_cancelo(self):
        f = self.ficha(titulo="A")
        self.cambiar_estado(f, Estado.CANCELADA, fecha=momento(date(2026, 9, 10)))
        self.assertEqual(self.canceladas_en(date(2026, 9, 1), date(2026, 10, 1)), ["A"])
        self.assertEqual(self.canceladas_en(date(2026, 10, 1), date(2026, 11, 1)), [])

    def test_cuenta_la_ultima_cancelacion(self):
        f = self.ficha(titulo="A")
        self.cambiar_estado(f, Estado.CANCELADA, fecha=momento(date(2026, 8, 3)))
        self.cambiar_estado(f, Estado.ABIERTA, fecha=momento(date(2026, 8, 4)))
        self.assertEqual(self.canceladas_en(date(2026, 8, 1), date(2026, 9, 1)), [], "reabierta: ya no es cancelada")
        self.cambiar_estado(f, Estado.CANCELADA, fecha=momento(date(2026, 9, 2)))
        self.assertEqual(self.canceladas_en(date(2026, 8, 1), date(2026, 9, 1)), [])
        self.assertEqual(self.canceladas_en(date(2026, 9, 1), date(2026, 10, 1)), ["A"])

    def test_sin_paso_no_hay_fecha(self):
        """Importados sin bitácora: la Subquery da None y el proyecto decide con qué fecha contarlos."""
        f = self.ficha()
        Caso.objects.filter(pk=f.pk).update(estado=Estado.CANCELADA)
        self.assertIsNone(Caso.objects.annotate(c=ultimo_paso_a(Caso, "estado", Estado.CANCELADA)).get().c)

    def test_uno_de_varios_valores_y_otro_modelo_no_cuenta(self):
        f, g = self.ficha(titulo="A"), self.ficha(titulo="B")
        self.cambiar_estado(f, Estado.CERRADA, fecha=momento(date(2026, 9, 1)))
        self.cambiar_estado(g, Estado.CANCELADA, fecha=momento(date(2026, 9, 5)))
        # Un registro de otro modelo con la misma pk y el mismo estado no se cruza.
        u = CasoUuid.objects.create()
        Registro.objects.create(
            content_type=ContentType.objects.get_for_model(u),
            object_id=str(f.pk),
            evento=Evento.ESTADO,
            estado_campo="estado",
            estado_valor="cerrada",
        )
        final = ultimo_paso_a(Caso, "estado", [Estado.CERRADA, Estado.CANCELADA])
        self.assertEqual(
            dict(Caso.objects.annotate(final=final).values_list("titulo", "final")),
            {"A": momento(date(2026, 9, 1)), "B": momento(date(2026, 9, 5))},
        )

    def test_otra_columna_del_registro(self):
        f = self.ficha()
        self.cambiar_estado(f, Estado.CERRADA, self.ana)
        quien = ultimo_paso_a(Caso, "estado", Estado.CERRADA, columna="usuario")
        self.assertEqual(Caso.objects.annotate(quien=quien).get().quien, self.ana.pk)


class AuditadoTest(Datos, TestCase):
    """El mixin compara contra lo cargado de la base, sin que el servicio tome la foto."""

    def test_nuevo_cambio_y_sin_cambio(self):
        f = Caso(titulo="Nueva", estado=Estado.EN_PROCESO)
        f.save()
        alta = f.auditar(self.ana, estado="estado")
        self.assertEqual(alta.evento, Evento.CREADO)
        self.assertEqual(
            alta.cambios, {"titulo": [None, "Nueva"], "estado": [None, "en_proceso"], "urgente": [None, False]}
        )
        self.assertEqual(alta.estado_valor, "en_proceso")
        f = Caso.objects.get(pk=f.pk)
        f.estado = Estado.CERRADA
        f.save()
        r = f.auditar(self.ana, estado="estado")
        self.assertEqual(
            (r.evento, r.cambios, r.estado_valor), (Evento.ESTADO, {"estado": ["en_proceso", "cerrada"]}, "cerrada")
        )
        self.assertIsNone(f.auditar(self.ana), "la foto se renueva al auditar")
        f.titulo = "Otro"
        self.assertEqual(f.auditar(self.ana, estado="estado").evento, Evento.CAMPO)

    def test_campo_diferido_no_se_compara_ni_consulta(self):
        f = self.ficha(monto=Decimal("5"))
        f = Caso.objects.only("titulo").get(pk=f.pk)
        f.titulo = "Cambiado"
        with self.assertNumQueries(0):
            self.assertEqual(f.cambios_auditados(), {"titulo": ["Revisión", "Cambiado"]})


class PlantillaTest(Datos, TestCase):
    def render(self, f) -> str:
        return render_to_string("djangom/auditoria/historial.html", {"registros": historial(f)})

    def test_linea_de_tiempo_legible(self):
        f = self.ficha()
        self.cambiar_estado(f, Estado.EN_PROCESO, self.ana, momento(date(2026, 10, 3), 10, 41))
        html = self.render(f)
        self.assertInHTML(
            '<p class="dm-auditoria-frase"><span class="dm-auditoria-quien">Ana López</span> cambió <strong>Estado'
            "</strong> de <em>Abierta</em> a <em>En proceso</em>"
            ' <span class="dm-auditoria-fecha"><span class="dm-auditoria-sep" aria-hidden="true">· </span>'
            '<time class="dm-auditoria-cuando" datetime="2026-10-03T10:41:00-06:00">3 oct 2026 10:41</time></span></p>',
            html,
        )

    def test_fijo_quito_varios_y_nota(self):
        f = self.ficha()
        registrar(f, self.ana, Evento.CAMPO, {"monto": [None, "20.00"]})
        registrar(f, self.ana, Evento.CAMPO, {"vence": ["2026-10-03", None]})
        registrar(f, self.beto, Evento.CAMPO, {"titulo": ["a", "b"], "urgente": [False, True]}, nota="Por llamada")
        html = self.render(f)
        self.assertIn("fijó <strong>Monto</strong> en <em>20.00</em>", html)
        self.assertIn("quitó <strong>Vence el</strong> (era <em>3 oct 2026</em>)", html)
        self.assertIn("cambió 2 campos", html)
        self.assertInHTML(
            '<span class="dm-auditoria-campo">Urgente:</span> <em>No</em> <span aria-label="a">→</span> <em>Sí</em>',
            html,
        )
        self.assertInHTML('<p class="dm-auditoria-nota">Por llamada</p>', html)

    def test_sin_registros(self):
        self.assertIn("Sin movimientos registrados.", self.render(self.ficha()))

    def test_sin_consultas_por_registro(self):
        f = self.ficha()
        for i, usuario in enumerate([self.ana, self.beto, None, self.ana, self.beto]):
            antes = foto(f, ["responsable", "estado"])
            f.responsable = [self.p_ana, self.p_beto][i % 2]
            f.estado = [Estado.EN_PROCESO, Estado.CERRADA][i % 2]
            f.save()
            registrar(f, usuario, Evento.ESTADO, cambios_entre(antes, f, ["responsable", "estado"]), estado="estado")
        with self.assertNumQueries(1):
            html = self.render(f)
        self.assertEqual(html.count('class="dm-auditoria-evento"'), 5)
