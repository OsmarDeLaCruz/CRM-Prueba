"""djangom.ui.registro: la ficha de un registro (cabecera con claves, etapas, línea de tiempo y relacionados).

Origen: maqueta «caro» de fina (2026-11-01), ficha de fianza; aquí sin dominio. Las pruebas fijan la regla de rótulos
por día, el marcado accesible de las etapas y que las acciones del proyecto lleguen a la cabecera.
"""

import re
from datetime import date, datetime, timedelta
from pathlib import Path

from django.template import engines
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

import djangom.ui
from djangom.auditoria.models import Registro
from djangom.ui.registro import (
    Cabecera,
    Clave,
    Etapa,
    Evento,
    FilaRelacionada,
    Relacionado,
    agrupar_por_dia,
    eventos_de_historial,
    rotulo_dia,
)
from tests.app_prueba.models import Caso, Estado

HOY = date(2026, 11, 1)
CSS = Path(djangom.ui.__file__).parent / "static" / "djangom" / "ui" / "registro.css"


def pintar(fuente: str, **contexto) -> str:
    return (
        engines["django"]
        .from_string("{% load djangom_registro %}" + fuente)
        .render(contexto, RequestFactory().get("/"))
    )


class RotuloDiaTest(SimpleTestCase):
    def test_regla_de_rotulos(self):
        casos = {
            0: "Hoy",
            1: "Ayer",
            -1: "Mañana",
            2: "Hace 2 días",
            6: "Hace 6 días",
            7: "Hace 1 semana",
            13: "Hace 1 semana",
            14: "Hace 2 semanas",
            29: "Hace 4 semanas",
            30: "Hace 1 mes",
            44: "Hace 1 mes",
            45: "17 sep 2026",
            333: "3 dic 2025",
            -3: "4 nov 2026",
        }
        for dias, esperado in casos.items():
            with self.subTest(dias=dias):
                self.assertEqual(rotulo_dia(HOY - timedelta(days=dias), HOY), esperado)


class AgruparPorDiaTest(SimpleTestCase):
    def test_ordena_del_mas_reciente_y_junta_rotulos_iguales(self):
        eventos = [
            Evento(date(2025, 12, 3), "Viejo"),
            Evento(datetime(2026, 11, 1, 8, 0), "Hoy temprano"),
            Evento(datetime(2026, 11, 1, 17, 5), "Hoy tarde"),
            Evento(date(2026, 10, 20), "Hace 12 días"),
            Evento(date(2026, 10, 22), "Hace 10 días"),
        ]
        grupos = agrupar_por_dia(eventos, HOY)
        self.assertEqual([g.rotulo for g in grupos], ["Hoy", "Hace 1 semana", "3 dic 2025"])
        self.assertEqual([f.evento.titulo for f in grupos[0].eventos], ["Hoy tarde", "Hoy temprano"])
        self.assertEqual([f.evento.titulo for f in grupos[1].eventos], ["Hace 10 días", "Hace 12 días"])

    def test_marca_hora_en_grupo_de_un_dia_y_fecha_en_grupo_de_varios(self):
        grupos = agrupar_por_dia(
            [
                Evento(datetime(2026, 11, 1, 8, 0), "a"),
                Evento(datetime(2026, 10, 2, 10, 15), "b"),
                Evento(datetime(2025, 12, 3, 9, 30), "c"),
                Evento(date(2025, 11, 1), "d"),
            ],
            HOY,
        )
        marcas = [f.marca for g in grupos for f in g.eventos]
        self.assertEqual(marcas, ["8:00", "2 oct", "9:30", ""])
        self.assertEqual(grupos[2].eventos[0].completo, "3 dic 2025, 9:30")

    def test_fecha_de_otro_anio_en_grupo_de_varios_lleva_anio(self):
        (grupo,) = agrupar_por_dia([Evento(date(2026, 12, 28), "x")], date(2027, 1, 10))
        self.assertEqual(grupo.rotulo, "Hace 1 semana")
        self.assertEqual(grupo.eventos[0].marca, "28 dic 2026")

    @override_settings(USE_TZ=True, TIME_ZONE="America/Mexico_City")
    def test_datetime_con_zona_se_agrupa_en_hora_local(self):
        from datetime import UTC

        # 3:00 UTC del 1 nov son las 21:00 del 31 oct en Ciudad de México: ayer.
        (grupo,) = agrupar_por_dia([Evento(datetime(2026, 11, 1, 3, 0, tzinfo=UTC), "x")], HOY)
        self.assertEqual(grupo.rotulo, "Ayer")
        self.assertEqual(grupo.eventos[0].marca, "21:00")

    def test_sin_eventos(self):
        self.assertEqual(agrupar_por_dia([], HOY), [])


class DatosTest(SimpleTestCase):
    def test_valida_estados_y_tonos(self):
        with self.assertRaises(ValueError):
            Etapa("x", "rara")
        with self.assertRaises(ValueError):
            Clave("x", 1, tono="morado")
        with self.assertRaises(ValueError):
            Relacionado("x", [("F", None, "morado", "x", None)])

    def test_relacionado_convierte_tuplas_y_cuenta_por_omision(self):
        rel = Relacionado("x", [("F-1", "/1/"), ("F-2",)])
        self.assertEqual(rel.filas[0], FilaRelacionada("F-1", "/1/"))
        self.assertEqual(rel.cuenta, 2)
        self.assertEqual(Relacionado("x", [("F-1",)], cuenta=40).cuenta, 40)


class CabeceraTest(SimpleTestCase):
    def cab(self, **extra):
        datos = dict(
            titulo="A-0001",
            estado="Vigente",
            estado_tono="bien",
            subtitulo="Subtítulo",
            claves=[Clave("Monto", "$10.00"), Clave("Vence", "1 nov 2026", nota="Hoy", tono="error")],
        )
        return Cabecera(**(datos | extra))

    def test_pinta_titulo_estado_claves_y_acciones_del_proyecto(self):
        html = pintar(
            '{% cabecera_registro cab %}<a class="dm-btn" href="/editar/{{ pk }}/">Editar</a>{% endcabecera_registro %}',
            cab=self.cab(),
            pk=7,
        )
        self.assertIn(
            '<h1 id="dm-cabreg-titulo" class="dm-cabreg-titulo"><span class="dm-cabreg-nombre">'
            '<span class="dm-cabreg-palabra">A-0001</span></span>',
            html,
        )
        self.assertIn('<span class="dm-estado" data-tono="bien">Vigente</span>', html)
        self.assertIn('<div class="dm-cabreg-acciones"><a class="dm-btn" href="/editar/7/">Editar</a></div>', html)
        self.assertIn('<dt>Vence</dt><dd>1 nov 2026<small data-tono="error">Hoy</small></dd>', html)
        self.assertIn("<dt>Monto</dt><dd>$10.00</dd>", html)

    def test_sin_acciones_no_pinta_el_contenedor_y_escapa_el_titulo(self):
        html = pintar(
            "{% cabecera_registro cab %} {% endcabecera_registro %}", cab=self.cab(titulo="<b>x</b>", nivel=2)
        )
        self.assertNotIn("dm-cabreg-acciones", html)
        self.assertIn("<h2 ", html)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", html)

    def test_include_sin_acciones_y_etapas_dentro(self):
        html = pintar(
            '{% include "djangom/ui/_cabecera_registro.html" with cab=cab %}',
            cab=self.cab(etapas=[Etapa("Uno", "hecho"), Etapa("Dos", "actual")]),
        )
        self.assertIn('class="dm-etapas"', html)
        self.assertNotIn("dm-cabreg-acciones", html)

    def test_el_titulo_va_por_palabras_enteras(self):
        """coebsa (2026-11-01): con tres acciones, «IFB-SC-2026-0002» se partía en «IFB-SC-2026-» / «0002». Cada
        palabra va en su span sin corte interno y el texto no se encoge bajo ella: bajan las acciones."""
        html = pintar(
            "{% cabecera_registro cab %}{% endcabecera_registro %}", cab=self.cab(titulo="Orden  IFB-SC-2026-0002")
        )
        self.assertIn(
            '<span class="dm-cabreg-palabra">Orden</span> <span class="dm-cabreg-palabra">IFB-SC-2026-0002</span>', html
        )
        css = CSS.read_text()
        self.assertIn(".dm-cabreg-palabra { white-space: nowrap; }", css)
        self.assertIn(".dm-cabreg-texto { flex: 1 1 160px; }", css)
        regla_titulo = re.search(r"\.dm-cabreg-titulo \{[^}]*\}", css).group()
        self.assertNotIn("overflow-wrap", regla_titulo)

    def test_uso_mal_escrito_avisa(self):
        from django.template import TemplateSyntaxError

        with self.assertRaises(TemplateSyntaxError):
            pintar("{% cabecera_registro %}{% endcabecera_registro %}")


class EtapasTest(SimpleTestCase):
    def test_lista_ordenada_con_paso_actual_y_estado_en_texto(self):
        lista = [Etapa("Alta", "hecho"), Etapa("Vence", "alerta"), Etapa("Cierre")]
        html = pintar('{% etapas lista etiqueta="Etapas del trámite" %}', lista=lista)
        self.assertIn('<ol class="dm-etapas" aria-label="Etapas del trámite">', html)
        self.assertEqual(html.count('aria-current="step"'), 1)
        self.assertRegex(html, r'<li data-estado="alerta" aria-current="step" title="Vence">')
        for texto in ("(completada)", "(actual, requiere atención)", "(pendiente)"):
            self.assertIn(texto, html)

    def test_perdida_es_la_etapa_en_curso(self):
        html = pintar("{% etapas lista %}", lista=[Etapa("Uno", "hecho"), Etapa("Perdida", "perdida")])
        self.assertIn('<li data-estado="perdida" aria-current="step" title="Perdida">', html)
        self.assertIn('aria-label="Etapas"', html)

    def test_ocho_etapas_compactas_con_title(self):
        """coebsa: 8 etapas en ~735 px cortaban los nombres («Pri…»). Con más de 5, compactas; todas con title."""
        nombres = ["Prospecto", "Primer contacto", "Visita", "Cotización", "Negociación", "Pedido", "Entrega", "Cobro"]
        estados = ["hecho", "hecho", "hecho", "actual", "pendiente", "pendiente", "pendiente", "pendiente"]
        html = pintar("{% etapas lista %}", lista=[Etapa(n, e) for n, e in zip(nombres, estados, strict=True)])
        self.assertIn('<ol class="dm-etapas dm-etapas-compactas"', html)
        for nombre in nombres:
            self.assertIn(f'title="{nombre}"', html)
            self.assertIn(f'<span class="dm-etapa-nombre">{nombre}</span>', html)
        self.assertIn('aria-current="step" title="Cotización"', html)
        numeros = re.findall(r'<span class="dm-etapa-num" aria-hidden="true">(\d+)</span>', html)
        self.assertEqual(numeros, ["5", "6", "7", "8"])
        css = CSS.read_text(encoding="utf-8")
        self.assertIn(".dm-etapas-compactas li[aria-current] { flex: 1 0 auto; }", css)

    def test_cinco_etapas_no_se_compactan(self):
        html = pintar("{% etapas lista %}", lista=[Etapa(str(i)) for i in range(5)])
        self.assertIn('<ol class="dm-etapas" aria-label="Etapas">', html)
        self.assertNotIn("dm-etapa-num", html)


class LineaTiempoTest(SimpleTestCase):
    def test_grupos_iconos_tono_y_hora(self):
        eventos = [
            Evento(
                datetime(2026, 11, 1, 8, 0), "Aviso", detalle="Por correo", tono="aviso", autor="Persona", url="/e/1/"
            ),
            Evento(date(2025, 12, 3), "Pago", tono="bien"),
        ]
        html = pintar('{% linea_tiempo eventos titulo="Actividad" hoy=hoy %}', eventos=eventos, hoy=HOY)
        self.assertIn('<h2 class="dm-lt-titulo">Actividad</h2>', html)
        self.assertIn('<h3 class="dm-lt-dia">Hoy</h3>', html)
        self.assertIn('<h3 class="dm-lt-dia">3 dic 2025</h3>', html)
        self.assertIn('data-tono="aviso"', html)
        self.assertIn('<a href="/e/1/">Aviso</a>', html)
        self.assertIn("Por correo · Persona", html)
        self.assertIn('<time datetime="2026-11-01T08:00:00" title="1 nov 2026, 8:00">8:00</time>', html)

    def test_vacio(self):
        html = pintar('{% linea_tiempo eventos vacio="Nada aún." %}', eventos=[])
        self.assertIn('<p class="dm-lt-vacio">Nada aún.</p>', html)
        self.assertNotIn("dm-lt-dia", html)


class RelacionadosTest(SimpleTestCase):
    def test_primeras_filas_cuenta_y_ver_todas(self):
        filas = [(f"F-{i}", f"/f/{i}/", "bien", "Activa", f"detalle {i}") for i in range(4)]
        rel = Relacionado("Otros", filas, cuenta=9, ver_todas="/todas/", limite=2)
        html = pintar("{% relacionados rel %}", rel=rel)
        self.assertIn('<span class="dm-cuenta">9</span>', html)
        self.assertEqual(len(re.findall(r'class="dm-rel-folio"', html)), 2)
        self.assertIn('<a class="dm-rel-folio" href="/f/0/">F-0</a>', html)
        self.assertNotIn("F-2", html)
        self.assertIn('<a class="dm-rel-pie" href="/todas/">Ver todas', html)

    def test_vacio_sin_ver_todas(self):
        html = pintar("{% relacionados rel %}", rel=Relacionado("Documentos", [], vacio="No hay documentos."))
        self.assertIn('<p class="dm-rel-vacio">No hay documentos.</p>', html)
        self.assertIn('<span class="dm-cuenta">0</span>', html)
        self.assertNotIn("dm-rel-pie", html)


class HojaYMuestraTest(SimpleTestCase):
    def test_base_carga_registro_css_despues_de_app_css(self):
        html = engines["django"].from_string('{% extends "djangom/base.html" %}').render({}, RequestFactory().get("/"))
        self.assertLess(html.index("djangom/ui/app.css"), html.index("djangom/ui/registro.css"))

    def test_css_trae_layout_y_se_apila_bajo_1024(self):
        css = CSS.read_text()
        self.assertIn("grid-template-columns: minmax(0, 1fr) 360px", css)
        self.assertIn("@media (max-width: 1024px) { .dm-ficha { grid-template-columns: minmax(0, 1fr); } }", css)
        self.assertIn("@media (max-width: 640px)", css)

    @override_settings(ROOT_URLCONF="tests.ui_muestra_urls")
    def test_la_muestra_pinta_los_cuatro_componentes(self):
        html = self.client.get("/muestra/").content.decode()
        for clase in (
            "dm-ficha",
            "dm-cabecera-registro",
            "dm-etapas",
            "dm-linea-tiempo",
            "dm-relacionados",
            "dm-lt-vacio",
        ):
            with self.subTest(clase=clase):
                self.assertIn(f'class="{clase}', html)
        self.assertIn("Registrar renovación", html)


class EventosDeHistorialTest(TestCase):
    """coebsa (2026-11-01): las fichas de operación y comercial convertían cada una la bitácora en eventos de la línea
    de tiempo. Una sola versión: alta, cambio de estado con tono (por valor guardado o por texto), varios campos,
    autor y sin una consulta por registro."""

    @classmethod
    def setUpTestData(cls):
        from django.contrib.auth import get_user_model

        cls.ana = get_user_model().objects.create_user("ana", first_name="Ana", last_name="López")

    def setUp(self):
        from djangom.auditoria import registrar

        self.registrar = registrar
        self.caso = Caso.objects.create(titulo="Revisión")
        Registro.objects.filter(object_id=str(self.caso.pk)).delete()

    def cambiar(self, evento, cambios, usuario=None, **extra):
        from django.utils import timezone

        self.momento = getattr(self, "momento", timezone.now()) + timedelta(minutes=1)
        return self.registrar(self.caso, usuario, evento, cambios, fecha=self.momento, **extra)

    def eventos(self, **extra):
        from djangom.auditoria import historial

        return eventos_de_historial(historial(self.caso), **extra)

    def test_alta_con_autor_y_nota(self):
        self.cambiar("creado", {"estado": [None, "abierta"]}, self.ana, nota="Desde el portal")
        (e,) = self.eventos()
        self.assertEqual((e.titulo, e.tono, e.autor, e.detalle), ("Alta", "info", "Ana López", "Desde el portal"))
        self.assertIn("<svg", str(e.icono))

    def test_cambio_de_estado_toma_el_tono_por_valor_o_por_texto(self):
        self.cambiar("estado", {"estado": ["abierta", "cerrada"]}, estado="estado")
        por_valor = self.eventos(tonos={Estado.CERRADA: "bien"})[0]
        self.assertEqual((por_valor.titulo, por_valor.tono), ("Pasó a «Cerrada»", "bien"))
        self.assertEqual(self.eventos(tonos={"Cerrada": "aviso"})[0].tono, "aviso")
        sin_tono = self.eventos()[0]
        self.assertIsNone(sin_tono.tono)
        self.assertEqual(sin_tono.autor, "El sistema")

    def test_un_campo_y_varios_campos(self):
        self.cambiar("campo", {"monto": [None, "10.50"]})
        self.cambiar("campo", {"titulo": ["Revisión", "Auditoría"], "urgente": [False, True]}, nota="Pidió el cliente")
        varios, uno = self.eventos()
        self.assertEqual((uno.titulo, uno.detalle), ("Cambió monto", "— → 10.50"))
        self.assertEqual(varios.titulo, "Cambió 2 campos")
        self.assertTrue(varios.detalle.startswith("Título: Revisión → Auditoría · "))
        self.assertTrue(varios.detalle.endswith(" · Pidió el cliente"))

    def test_nota_y_iconos_del_proyecto(self):
        self.cambiar("nota", {}, nota="Llamó para confirmar")
        (e,) = self.eventos(iconos={"nota": "N"})
        self.assertEqual((e.titulo, e.icono, e.detalle), ("Llamó para confirmar", "N", None))

    def test_consultas_constantes(self):
        def consultas_con(n):
            for _ in range(n):
                self.cambiar("estado", {"estado": ["abierta", "cerrada"]}, self.ana, estado="estado")
            from django.db import connection
            from django.test.utils import CaptureQueriesContext

            with CaptureQueriesContext(connection) as ctx:
                self.eventos(tonos={Estado.CERRADA: "bien"})
            return len(ctx.captured_queries)

        self.assertEqual(consultas_con(2), consultas_con(20))
