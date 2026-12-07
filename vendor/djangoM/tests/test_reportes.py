"""djangom.reportes: un reporte declarado sale igual en pantalla, Excel, PDF y por acción.

Forma común de coebsa y cimejal (catálogo por permiso, un resultado con varias salidas) y comparativo de días cerrados
de Creativo (H107: un periodo en curso no se compara contra uno completo). Nuevas: filtro inválido que no descarga un
archivo vacío, y que ninguna salida se salte el permiso del reporte.
"""

import base64
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest import mock, skipUnless

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from openpyxl import load_workbook

from djangom import acciones, contexto, permisos
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion
from djangom.exportar import DependenciaFaltante, _dependencias, html_pdf
from djangom.permisos import registro as registro_permisos
from djangom.reportes import (
    Columna,
    FiltrosInvalidos,
    Grafica,
    Indicador,
    Reporte,
    cambio_relativo,
    nucleo,
    registrar,
    servicios,
    vistas,
)
from djangom.reportes import acciones as acciones_reportes
from tests.app_prueba.models import Caso, Estado
from tests.app_prueba.reportes import CasosPorVencimiento

try:
    _dependencias.weasyprint()
    HAY_WEASYPRINT = True
except DependenciaFaltante:
    HAY_WEASYPRINT = False

User = get_user_model()
pantallas = override_settings(ROOT_URLCONF="tests.reportes_urls", LOGIN_URL="/entrar/")

CONTRATO = {
    "reportes.catalogo": ("lee", "reportes.ver"),
    "reportes.correr": ("lee", "reportes.ver"),
    "reportes.exportar": ("lee", "reportes.ver"),
}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TITULO = "Casos por vencimiento"


class ReporteDeCostos(Reporte):
    clave = "costos"
    titulo = "Costos"
    modulo = "costos"
    periodo = None
    contaminado = True
    columnas = (Columna("nombre", "Nombre"), Columna("costo", "Costo", "dinero"))

    def filas(self, ctx):
        return iter([{"nombre": "Uno", "costo": Decimal("10.50")}, ("Dos", Decimal("20"))])


class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_modulo("reportes", "Reportes")
        permisos.registrar_modulo("costos", "Costos")
        permisos.registrar_rol("analista", "Analista", {"reportes": "ver"})
        permisos.registrar_rol("direccion", "Dirección", {"reportes": "ver", "costos": "ver"})
        registrar(ReporteDeCostos)
        cls.addClassCleanup(nucleo.quitar, "costos")
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.ana = cls.usuario("ana", "analista")
        cls.dora = cls.usuario("dora", "direccion")
        cls.nadie = User.objects.create_user("nadie", "nadie@ejemplo.test")
        cls.mes = "2026-03"
        Caso.objects.create(titulo="Uno", vence=date(2026, 3, 2), monto=Decimal("100.50"), estado=Estado.ABIERTA)
        Caso.objects.create(titulo="Dos", vence=date(2026, 3, 9), monto=Decimal("200"), estado=Estado.CERRADA)
        Caso.objects.create(titulo="Tres", vence=date(2026, 3, 20), monto=Decimal("300.25"), estado=Estado.ABIERTA)
        Caso.objects.create(
            titulo="Del mes previo", vence=date(2026, 2, 10), monto=Decimal("50"), estado=Estado.ABIERTA
        )

    @classmethod
    def usuario(cls, nombre, rol):
        usuario = User.objects.create_user(nombre, f"{nombre}@ejemplo.test", first_name=nombre.title())
        permisos.asignar_rol(usuario, rol)
        return usuario

    def correr(self, usuario, **datos):
        with contexto.usar(via="mcp"):
            return acciones.ejecutar("reportes.correr", usuario, datos)

    def exportar(self, usuario, **datos):
        with contexto.usar(via="mcp"):
            return acciones.ejecutar("reportes.exportar", usuario, datos)

    def ver(self, usuario, ruta="/reportes/casos/", **parametros):
        self.client.force_login(usuario)
        return self.client.get(ruta, parametros)


def filas_excel(contenido: bytes, hoja: str = TITULO, columnas: int = 3) -> list[list]:
    """Las filas de datos: las que siguen al encabezado, que es la que empieza con el primer título."""
    libro = load_workbook(BytesIO(contenido))
    filas = [list(f[:columnas]) for f in libro[hoja].iter_rows(values_only=True)]
    inicio = next(i for i, f in enumerate(filas) if f[0] == "Título")
    return [f for f in filas[inicio + 1 :] if f[1] is not None]


class DeclaracionTests(SimpleTestCase):
    def test_autodescubre_reportes_py(self):
        self.assertIsInstance(nucleo.obtener("casos"), CasosPorVencimiento)

    def test_la_misma_clase_no_repite_y_otra_con_la_clave_es_error(self):
        registrar(CasosPorVencimiento)

        class Otra(CasosPorVencimiento):
            pass

        with self.assertRaisesMessage(ImproperlyConfigured, "repetido"):
            registrar(Otra)

    def test_declaraciones_invalidas(self):
        def clase(**attrs):
            base = {"clave": "x", "titulo": "X", "columnas": (Columna("a", "A"),)}
            return type("Mal", (Reporte,), {**base, **attrs})

        casos = [
            ({"clave": "Con Espacio"}, "clave inválida"),
            ({"columnas": ()}, "columnas"),
            ({"permiso": "ventas"}, "permiso inválido"),
            ({"filtros": {"mes": forms.CharField()}}, "nombre reservado"),
            ({"periodo": None, "comparar": True}, "necesita periodo"),
        ]
        for attrs, mensaje in casos:
            with self.subTest(attrs=attrs), self.assertRaisesMessage(ImproperlyConfigured, mensaje):
                registrar(clase(**attrs))
        self.assertRaises(nucleo.ReporteDesconocido, nucleo.obtener, "x")


class IndicadorTests(SimpleTestCase):
    def test_cambio_relativo_casos_dorados(self):
        casos = [
            (150, 100, "0.5000"),
            (50, 100, "-0.5000"),
            (-50, -100, "0.5000"),
            (100, 100, "0.0000"),
            (Decimal("1"), Decimal("3"), "-0.6667"),
            (0, 100, "-1.0000"),
        ]
        for actual, anterior, esperado in casos:
            with self.subTest(actual=actual, anterior=anterior):
                self.assertEqual(cambio_relativo(actual, anterior), Decimal(esperado))
        self.assertIsNone(cambio_relativo(100, 0))
        self.assertIsNone(cambio_relativo(100, None))
        self.assertIsNone(cambio_relativo(None, 100))

    def test_formato_por_djangom_formato(self):
        i = Indicador("v", "Ventas", Decimal("1500"), formato="dinero", anterior=Decimal("1000"))
        self.assertEqual(
            (i.texto, i.texto_anterior, i.texto_cambio, i.tendencia), ("$1,500.00", "$1,000.00", "+50 %", "sube")
        )
        i = Indicador("n", "Piezas", 3, anterior=4)
        self.assertEqual((i.texto, i.texto_cambio, i.tendencia), ("3", "-25 %", "baja"))
        self.assertEqual(Indicador("n", "Piezas", 3).tendencia, "")
        self.assertRaises(ValueError, Indicador, "x", "X", 1, formato="raro")

    def test_un_porcentaje_cambia_en_puntos(self):
        i = Indicador("m", "Margen", Decimal("0.12"), formato="porcentaje", anterior=Decimal("0.10"))
        self.assertEqual((i.texto, i.cambio, i.texto_cambio), ("12 %", Decimal("0.02"), "+2 pts"))

    def test_compara_el_tramo_comparable_y_muestra_el_valor(self):
        i = Indicador("v", "Ventas", 300, anterior=100, comparable=150)
        self.assertEqual((i.texto, i.cambio), ("300", Decimal("0.5000")))


class GraficaTests(SimpleTestCase):
    def test_columnas_y_barras_con_decimal(self):
        for tipo in ("columnas", "barras"):
            with self.subTest(tipo=tipo):
                g = Grafica("Ventas <x>", [("Ene", Decimal("10.5")), ("Feb", Decimal("0"))], tipo=tipo)
                self.assertIn("<svg", g.svg(720))
                self.assertNotIn("<x>", g.svg(720))
                self.assertIn('class="adaptable', g.adaptable())

    def test_sin_datos_no_dibuja(self):
        self.assertEqual(Grafica("Nada", []).svg(720), "")
        self.assertEqual(Grafica("Nada", []).adaptable(), "")
        self.assertRaises(ValueError, Grafica, "X", [], tipo="pastel")


class AccionesTests(Base):
    def test_paridad_y_contrato(self):
        self.assertEqual(paridad.huecos(servicios, acciones_reportes.SIN_ACCION), [])
        self.assertEqual(paridad.escrituras_directas(Path(vistas.__file__), servicios), [])
        propias = {
            a.nombre: (a.efecto.value, a.permiso_base) for a in registro.todas() if a.nombre.startswith("reportes.")
        }
        self.assertEqual(propias, CONTRATO)

    def test_catalogo_filtrado_por_permiso(self):
        salida = acciones.ejecutar("reportes.catalogo", self.ana, {}).salida
        self.assertEqual([r["clave"] for r in salida["reportes"]], ["casos"])
        self.assertEqual((salida["total"], salida["ocultas"]), (1, 0))
        estado = salida["reportes"][0]["filtros"][0]
        self.assertEqual((estado["clave"], estado["tipo"], estado["requerido"]), ("estado", "opcion", False))
        self.assertIn({"valor": "cerrada", "texto": Estado.CERRADA.label}, estado["opciones"])
        salida = acciones.ejecutar("reportes.catalogo", self.dora, {}).salida
        self.assertEqual({r["clave"] for r in salida["reportes"]}, {"casos", "costos"})
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("reportes.catalogo", self.nadie, {})

    def test_correr_con_tope_total_y_ocultas(self):
        salida = self.correr(self.ana, reporte="casos", mes=self.mes, limite=2).salida
        self.assertEqual([f["titulo"] for f in salida["filas"]], ["Uno", "Dos"])
        self.assertEqual((salida["total"], salida["ocultas"], salida["siguiente"]), (3, 1, 2))
        self.assertEqual(salida["filas"][0]["monto"], "100.50")
        self.assertEqual(salida["periodo"]["desde"], "2026-03-01")
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr(self.ana, reporte="casos", limite=201)

    def test_correr_trae_indicadores_y_comparacion_de_periodo_cerrado(self):
        salida = self.correr(self.ana, reporte="casos", mes=self.mes).salida
        monto = salida["indicadores"][0]
        self.assertEqual((Decimal(monto["valor"]), Decimal(monto["anterior"])), (Decimal("600.75"), Decimal("50")))
        self.assertEqual((monto["cambio"], monto["tendencia"]), ("11.0150", "sube"))
        self.assertEqual(salida["anterior"]["desde"], "2026-02-01")
        self.assertEqual(salida["grafica"]["tipo"], "barras")

    def test_periodo_en_curso_compara_solo_dias_cerrados(self):
        hoy = date(2026, 3, 10)
        ctx = servicios.contexto_de(nucleo.obtener("casos"), {"mes": "2026-03", "periodo": "mes"}, self.ana, hoy)
        self.assertEqual((ctx.comparable.desde, ctx.comparable.hasta), (date(2026, 3, 1), date(2026, 3, 9)))
        self.assertEqual((ctx.anterior.desde, ctx.anterior.hasta), (date(2026, 2, 1), date(2026, 2, 9)))
        self.assertIn("contra", ctx.texto_comparacion)
        self.assertIn(f"Comparación: {ctx.texto_comparacion}.", html_pdf(servicios.tablas(ctx)))
        indicador = nucleo.obtener("casos").indicadores(ctx)[0]
        self.assertEqual(indicador.valor, Decimal("600.75"))  # el periodo completo
        self.assertEqual(indicador.comparable, Decimal("300.50"))  # 1-9 mar: Uno y Dos
        self.assertEqual(indicador.anterior, Decimal("0"))  # 1-9 feb: el de febrero vence el 10

    def test_filtro_invalido_por_campo(self):
        with self.assertRaises(acciones.ReglaDeNegocio) as error:
            self.correr(self.ana, reporte="casos", filtros={"estado": "inventado"})
        self.assertEqual(error.exception.errores[0]["campo"], "estado")
        with self.assertRaises(acciones.ReglaDeNegocio) as error:
            self.correr(self.ana, reporte="casos", filtros={"minimo": "-1"})
        self.assertEqual(error.exception.errores[0]["campo"], "minimo")

    def test_filtro_no_declarado_es_error(self):
        with self.assertRaises(acciones.ReglaDeNegocio) as error:
            self.correr(self.ana, reporte="casos", filtros={"raro": 1})
        self.assertEqual(error.exception.errores[0]["campo"], "raro")

    def test_filtro_aplicado(self):
        salida = self.correr(self.ana, reporte="casos", mes=self.mes, filtros={"estado": "cerrada"}).salida
        self.assertEqual([f["titulo"] for f in salida["filas"]], ["Dos"])
        salida = self.correr(self.ana, reporte="casos", mes=self.mes, filtros={"minimo": 250}).salida
        self.assertEqual([f["titulo"] for f in salida["filas"]], ["Tres"])

    def test_periodo_fuera_de_limites_se_ignora_con_aviso(self):
        salida = self.correr(self.ana, reporte="casos", mes="1900-01").salida
        self.assertTrue(salida["avisos"])

    def test_permiso_del_reporte(self):
        for accion in (self.correr, self.exportar):
            with self.subTest(accion=accion.__name__), self.assertRaises(acciones.SinPermiso):
                accion(self.ana, reporte="costos")
        with self.assertRaises(acciones.SinPermiso):
            self.correr(self.nadie, reporte="casos")
        self.assertEqual(self.correr(self.dora, reporte="costos").salida["total"], 2)

    def test_reporte_que_no_existe(self):
        with self.assertRaises(acciones.NoEncontrado):
            self.correr(self.ana, reporte="no-existe")

    def test_servicio_tampoco_se_salta_el_permiso(self):
        with self.assertRaises(PermissionDenied):
            servicios.contexto_de(nucleo.obtener("costos"), {}, self.ana)

    def test_texto_de_terceros_marca_contaminado(self):
        hecho = self.correr(self.dora, reporte="costos")
        self.assertTrue(Ejecucion.objects.get(pk=hecho.ejecucion).contaminado)
        hecho = self.correr(self.ana, reporte="casos")
        self.assertFalse(Ejecucion.objects.get(pk=hecho.ejecucion).contaminado)

    def test_la_lectura_no_guarda_la_salida(self):
        hecho = self.exportar(self.ana, reporte="casos", mes=self.mes)
        self.assertIsNone(Ejecucion.objects.get(pk=hecho.ejecucion).salida)

    def test_exportar_avisa_si_recorta(self):
        with override_settings(DJANGOM={"REPORTES_ACCION_MAX_FILAS": 2}):
            salida = self.exportar(self.ana, reporte="casos", mes=self.mes).salida
        self.assertEqual((salida["filas"], salida["recortado"]), (2, True))
        self.assertIn("Solo van las primeras 2", salida["aviso"])
        libro = load_workbook(BytesIO(base64.b64decode(salida["contenido_base64"])))
        textos = [c for f in libro[TITULO].iter_rows(values_only=True) for c in f if isinstance(c, str)]
        self.assertIn(salida["aviso"], textos)

    def test_exportar_sin_extra_es_regla_de_negocio(self):
        with mock.patch("djangom.reportes.servicios.generar_pdf", side_effect=DependenciaFaltante("falta")):
            with self.assertRaises(acciones.ReglaDeNegocio):
                self.exportar(self.ana, reporte="casos", formato="pdf")


@pantallas
class VistasTests(Base):
    def test_catalogo_por_permiso(self):
        r = self.ver(self.ana, "/reportes/")
        self.assertContains(r, TITULO)
        self.assertNotContains(r, "/reportes/costos/")
        self.assertContains(self.ver(self.dora, "/reportes/"), "/reportes/costos/")
        self.assertEqual(self.ver(self.nadie, "/reportes/").status_code, 403)

    def test_detalle_permiso_403_y_desconocido_404(self):
        self.assertEqual(self.ver(self.ana, "/reportes/costos/").status_code, 403)
        self.assertEqual(self.ver(self.ana, "/reportes/costos/", formato="xlsx").status_code, 403)
        self.assertEqual(self.ver(self.nadie, "/reportes/casos/").status_code, 403)
        self.assertEqual(self.ver(self.ana, "/reportes/no-existe/").status_code, 404)
        self.assertEqual(self.ver(self.dora, "/reportes/costos/").status_code, 200)

    def test_detalle_pinta_filtros_indicadores_y_tabla(self):
        r = self.ver(self.ana, periodo="mes", mes=self.mes)
        self.assertContains(r, "$100.50")
        self.assertContains(r, "Monto mínimo")
        self.assertContains(r, "<svg")
        self.assertContains(r, "formato=xlsx")
        self.assertNotContains(r, "Del mes previo")

    def test_filtro_invalido_no_da_filas_ni_archivo(self):
        for extra in ({}, {"formato": "xlsx"}, {"formato": "pdf"}):
            with self.subTest(extra=extra):
                r = self.ver(self.ana, periodo="mes", mes=self.mes, estado="inventado", **extra)
                self.assertEqual(r.status_code, 400)
                self.assertEqual(r["Content-Type"].split(";")[0], "text/html")
                self.assertContains(r, "Corrige los filtros", status_code=400)
                self.assertNotContains(r, "$100.50", status_code=400)

    def test_paginacion_con_tope(self):
        with override_settings(DJANGOM={"REPORTES_POR_PAGINA": 2}):
            r = self.ver(self.ana, periodo="mes", mes=self.mes)
            self.assertEqual(len(r.context["renglones"]), 2)
            self.assertEqual(r.context["pagina"].paginator.count, 3)
            self.assertContains(r, "pagina=2")
            r = self.ver(self.ana, periodo="mes", mes=self.mes, pagina=2)
            self.assertEqual(r.context["renglones"][0][0]["texto"], "Tres")
            self.assertNotIn("pagina=", r.context["consulta"])

    def test_mismas_filas_en_vista_exporte_y_accion(self):
        pantalla = self.ver(self.ana, periodo="mes", mes=self.mes, estado="abierta")
        vista = [[c["texto"] for c in f] for f in pantalla.context["renglones"]]
        self.assertEqual(vista, [["Uno", "2 mar 2026", "$100.50"], ["Tres", "20 mar 2026", "$300.25"]])

        r = self.ver(self.ana, periodo="mes", mes=self.mes, estado="abierta", formato="xlsx")
        self.assertEqual(r["Content-Type"], XLSX)
        self.assertIn("2026-03.xlsx", r["Content-Disposition"])
        excel = filas_excel(r.content)
        self.assertEqual(
            [(f[0], f[1].date(), Decimal(str(f[2]))) for f in excel],
            [("Uno", date(2026, 3, 2), Decimal("100.5")), ("Tres", date(2026, 3, 20), Decimal("300.25"))],
        )

        salida = self.correr(self.ana, reporte="casos", mes=self.mes, filtros={"estado": "abierta"}).salida
        self.assertEqual(
            [(f["titulo"], f["vence"], f["monto"]) for f in salida["filas"]],
            [("Uno", "2026-03-02", "100.50"), ("Tres", "2026-03-20", "300.25")],
        )

        exporte = self.exportar(self.ana, reporte="casos", mes=self.mes, filtros={"estado": "abierta"}).salida
        por_accion = filas_excel(base64.b64decode(exporte["contenido_base64"]))
        self.assertEqual([f[0] for f in por_accion], ["Uno", "Tres"])
        self.assertEqual((exporte["filas"], exporte["recortado"], exporte["aviso"]), (2, False, ""))

    def test_filas_declaradas_como_dicts_secuencias_y_generador(self):
        r = self.ver(self.dora, "/reportes/costos/")
        self.assertEqual([f[0]["texto"] for f in r.context["renglones"]], ["Uno", "Dos"])
        self.assertEqual(self.correr(self.dora, reporte="costos").salida["filas"][1], {"nombre": "Dos", "costo": "20"})

    def test_excel_lleva_indicadores_datos_de_grafica_y_metadatos(self):
        r = self.ver(self.ana, periodo="mes", mes=self.mes, estado="abierta", formato="xlsx")
        libro = load_workbook(BytesIO(r.content))
        self.assertEqual(libro.sheetnames[:2], [TITULO, "Indicadores"])
        self.assertTrue(any(n.startswith("Datos de la gráfica") for n in libro.sheetnames))
        metadatos = [c for f in libro["Metadatos"].iter_rows(values_only=True) for c in f if c]
        self.assertIn("Ana", " ".join(str(c) for c in metadatos))
        self.assertIn(Estado.ABIERTA.label, metadatos)

    def test_pdf_lleva_grafica_indicadores_y_filtros(self):
        ctx = servicios.contexto_de(nucleo.obtener("casos"), {"periodo": "mes", "mes": self.mes}, self.ana)
        with mock.patch("djangom.reportes.servicios.generar_pdf", return_value=b"%PDF") as generar:
            archivo = servicios.exportar(ctx, "pdf")
        self.assertEqual((archivo.contenido, archivo.nombre), (b"%PDF", f"{TITULO}-2026-03.pdf"))
        html = html_pdf(generar.call_args.args[0], **generar.call_args.kwargs)
        self.assertIn("<svg", html)
        self.assertIn("Indicadores", html)
        self.assertIn("Tres", html)
        self.assertIn("Periodo", html)

    @skipUnless(HAY_WEASYPRINT, "pide el extra pdf y pango")
    def test_pdf_real(self):
        r = self.ver(self.ana, periodo="mes", mes=self.mes, formato="pdf")
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))

    def test_pdf_sin_extra_responde_503(self):
        with mock.patch("djangom.reportes.servicios.generar_pdf", side_effect=DependenciaFaltante("falta")):
            r = self.ver(self.ana, periodo="mes", mes=self.mes, formato="pdf")
        self.assertEqual(r.status_code, 503)

    def test_sin_datos(self):
        parametros = {"periodo": "mes", "mes": "2025-01"}
        r = self.ver(self.ana, **parametros)
        self.assertContains(r, "Sin datos con estos filtros.")
        self.assertEqual(r.context["renglones"], [])
        r = self.ver(self.ana, formato="xlsx", **parametros)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(filas_excel(r.content), [])
        salida = self.correr(self.ana, reporte="casos", mes="2025-01").salida
        self.assertEqual((salida["filas"], salida["total"], salida["ocultas"]), ([], 0, 0))
        self.assertIsNone(salida["indicadores"][0]["cambio"])
        ctx = servicios.contexto_de(nucleo.obtener("casos"), parametros, self.ana)
        self.assertIn("Sin datos con estos filtros.", html_pdf(servicios.tablas(ctx)))


class ConAlcance(Reporte):
    """Como un proyecto da filtros y filas según lo que el usuario puede ver: `campos` y `filas` reciben al usuario."""

    clave = "con-alcance"
    titulo = "Con alcance"
    periodo = None
    columnas = (Columna("titulo", "Título"),)

    def campos(self, usuario):
        solo = Caso.objects.exclude(titulo="Ajeno") if usuario.username == "ana" else Caso.objects.all()
        return {
            "caso": forms.ModelChoiceField(label="Caso", required=False, queryset=solo.order_by("pk")),
            "estados": forms.MultipleChoiceField(label="Estados", required=False, choices=Estado.choices),
        }

    def filas(self, ctx):
        casos = Caso.objects.exclude(titulo="Ajeno") if ctx.usuario.username == "ana" else Caso.objects.all()
        if ctx.filtros["caso"]:
            casos = casos.filter(pk=ctx.filtros["caso"].pk)
        if ctx.filtros["estados"]:
            casos = casos.filter(estado__in=ctx.filtros["estados"])
        return casos.order_by("pk")


@pantallas
class AlcanceTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        registrar(ConAlcance)
        cls.addClassCleanup(nucleo.quitar, "con-alcance")

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.ajeno = Caso.objects.create(titulo="Ajeno", estado=Estado.ABIERTA)

    def test_las_cuatro_salidas_con_el_alcance_del_usuario(self):
        pantalla = self.ver(self.ana, "/reportes/con-alcance/")
        self.assertNotIn("Ajeno", [f[0]["texto"] for f in pantalla.context["renglones"]])
        self.assertNotContains(pantalla, "Ajeno")
        salida = self.correr(self.ana, reporte="con-alcance").salida
        self.assertNotIn("Ajeno", [f["titulo"] for f in salida["filas"]])
        self.assertIn("Ajeno", [f["titulo"] for f in self.correr(self.dora, reporte="con-alcance").salida["filas"]])
        libro = load_workbook(BytesIO(self.ver(self.ana, "/reportes/con-alcance/", formato="xlsx").content))
        self.assertNotIn("Ajeno", [c for f in libro["Con alcance"].iter_rows(values_only=True) for c in f])

    def test_opcion_ajena_es_filtro_invalido(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr(self.ana, reporte="con-alcance", filtros={"caso": self.ajeno.pk})
        self.assertEqual(self.ver(self.ana, "/reportes/con-alcance/", caso=self.ajeno.pk).status_code, 400)
        salida = self.correr(self.dora, reporte="con-alcance", filtros={"caso": self.ajeno.pk}).salida
        self.assertEqual([f["titulo"] for f in salida["filas"]], ["Ajeno"])
        self.assertEqual(salida["filtros"]["caso"]["id"], self.ajeno.pk)

    def test_catalogo_describe_opciones_por_usuario(self):
        filtros = {
            r["clave"]: r["filtros"] for r in acciones.ejecutar("reportes.catalogo", self.ana, {}).salida["reportes"]
        }["con-alcance"]
        self.assertEqual((filtros[0]["tipo"], filtros[1]["tipo"]), ("id", "opciones"))
        self.assertNotIn("Ajeno", str(filtros[0]["opciones"]))

    def test_varias_opciones_por_get_y_por_json(self):
        r = self.ver(self.ana, "/reportes/con-alcance/", estados=["abierta", "cerrada"])
        self.assertEqual(len(r.context["renglones"]), 4)
        r = self.ver(self.ana, "/reportes/con-alcance/", estados=["cerrada"])
        self.assertEqual([f[0]["texto"] for f in r.context["renglones"]], ["Dos"])
        salida = self.correr(self.ana, reporte="con-alcance", filtros={"estados": ["cerrada"]}).salida
        self.assertEqual([f["titulo"] for f in salida["filas"]], ["Dos"])


class FiltrosTests(Base):
    def test_obligatorio_con_initial_y_sin_valor(self):
        class ConObligatorio(ReporteDeCostos):
            clave = "obligatorio"
            filtros = {  # noqa: RUF012
                "dia": forms.IntegerField(label="Día", initial=5),
                "corte": forms.DateField(label="Corte"),
            }

        reporte = ConObligatorio()
        with self.assertRaises(FiltrosInvalidos) as error:
            servicios.contexto_de(reporte, {}, self.dora)
        self.assertEqual(list(error.exception.message_dict), ["corte"])
        ctx = servicios.contexto_de(reporte, {"corte": "2026-03-01"}, self.dora)
        self.assertEqual(ctx.filtros, {"dia": 5, "corte": date(2026, 3, 1)})
        self.assertEqual(ctx.etiquetas, [("Día", "5"), ("Corte", "1 mar 2026")])

    def test_etiquetas_con_el_texto_de_la_opcion(self):
        datos = {"mes": self.mes, "periodo": "mes", "estado": "cerrada"}
        ctx = servicios.contexto_de(nucleo.obtener("casos"), datos, self.ana)
        self.assertIn(("Estado", Estado.CERRADA.label), ctx.etiquetas)
        self.assertEqual(ctx.etiquetas[0][0], "Periodo")

    def test_sin_comparacion_si_el_periodo_no_tiene_dias_cerrados(self):
        hoy = timezone.localdate()
        datos = {"periodo": "rango", "desde": hoy.isoformat(), "hasta": (hoy + timedelta(5)).isoformat()}
        ctx = servicios.contexto_de(nucleo.obtener("casos"), datos, self.ana, hoy)
        self.assertIsNone(ctx.anterior)
        self.assertEqual(ctx.texto_comparacion, "")
