"""Pendientes del núcleo de djangom.acciones (núcleo fase 1, 2026-10-31): permiso calculado, el ValidationError
original en ReglaDeNegocio, PeriodoIn y PaginaIn comunes, paridad de formularios y alcance heredado del contacto
para direcciones, personas y pagos.
"""

import tempfile
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.test import SimpleTestCase, override_settings

from djangom import acciones, permisos
from djangom.acciones import Efecto, PaginaIn, PeriodoIn, accion, paginar, paridad, registro
from djangom.contactos.models import Direccion, PersonaDeContacto
from tests.app_prueba.models import Ficha
from tests.contactos_base import AJUSTES
from tests.contactos_base import Base as BaseContactos
from tests.test_acciones import Base, RenombrarIn


def permiso_de_renombrar(usuario, ficha, datos):
    """Renombrar a «urgente» exige administrar; lo demás, editar."""
    if datos is not None and datos.titulo == "urgente":
        return "fichas.administrar"
    return "fichas.editar"


class PermisoCalculadoTests(Base):
    """Antes el permiso se fijaba al cargar: una acción no podía pedir más según lo que se le manda."""

    def setUp(self):
        self.addCleanup(registro.quitar, "fichas.retitular")
        accion("fichas.retitular", permiso=permiso_de_renombrar, efecto=Efecto.ESCRIBE, entrada=RenombrarIn,
               modelo=Ficha)(lambda u, f, d: f)  # fmt: skip

    def test_el_minimo_decide_catalogo_y_revision_previa(self):
        definicion = registro.obtener("fichas.retitular")
        self.assertEqual(definicion.permiso_base, "fichas.editar")
        self.assertIn(definicion, acciones.catalogo(self.captura))
        self.assertNotIn(definicion, acciones.catalogo(self.consulta))
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("fichas.retitular", self.consulta, {"id": self.mia.pk, "titulo": "x"})

    def test_el_calculado_se_revisa_con_los_datos(self):
        acciones.ejecutar("fichas.retitular", self.captura, {"id": self.mia.pk, "titulo": "normal"})
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("fichas.retitular", self.captura, {"id": self.mia.pk, "titulo": "urgente"})
        self.assertEqual(self.ultima().resultado, "negada")
        jefe_ve = Ficha.objects.create(titulo="De jefe", linea=self.linea, responsable=self.jefe)
        acciones.ejecutar("fichas.retitular", self.jefe, {"id": jefe_ve.pk, "titulo": "urgente"})

    def test_lo_ajeno_sigue_siendo_no_encontrado(self):
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("fichas.retitular", self.captura, {"id": self.ajena.pk, "titulo": "urgente"})

    def test_una_funcion_sin_minimo_no_se_registra(self):
        self.addCleanup(registro.quitar, "fichas.mal")
        with self.assertRaises(ImproperlyConfigured):
            accion("fichas.mal", permiso=lambda u, o, d: d.algo, efecto=Efecto.LEE)(lambda u, d: None)
        with self.assertRaises(ImproperlyConfigured):
            accion("fichas.mal", permiso=lambda u, o, d: "sinpunto", efecto=Efecto.LEE)(lambda u, d: None)


class ReglaDeNegocioOriginalTests(Base):
    """Las vistas rehacían el ValidationError leyendo `__cause__`; ahora viaja en el error."""

    def test_trae_el_validation_error_con_sus_campos(self):
        with self.assertRaises(acciones.ReglaDeNegocio) as error:
            self.crear("por-campo")
        self.assertIsInstance(error.exception.validacion, ValidationError)
        self.assertEqual(error.exception.validacion.message_dict["titulo"], ["Repetido."])

    def test_una_excepcion_propia_queda_en_original(self):
        with self.assertRaises(acciones.ReglaDeNegocio) as error:
            acciones.ejecutar("fichas.renombrar", self.captura, {"id": self.mia.pk, "titulo": "rota"})
        self.assertEqual(type(error.exception.original).__name__, "Rota")
        self.assertIsNone(error.exception.validacion)


class ListaIn(PeriodoIn, PaginaIn):
    q: str = ""


class PeriodoYPaginaTests(Base):
    def test_periodo_un_solo_modo(self):
        self.assertEqual(ListaIn(mes="2026-10").parametros(), {"periodo": "mes", "mes": "2026-10"})
        self.assertEqual(
            ListaIn(desde="2026-01-01").parametros("cierre"),
            {"cierre_periodo": "rango", "cierre_desde": "2026-01-01", "cierre_hasta": ""},
        )
        with self.assertRaises(ValueError):
            ListaIn(mes="2026-10", desde="2026-01-01")

    def test_paginar_recorre_mas_alla_del_tope(self):
        for n in range(5):
            Ficha.objects.create(titulo=f"F{n}", linea=self.linea, responsable=self.captura)
        qs = Ficha.objects.order_by("pk")
        vistas, recorridas = [], 0
        pagina = 1
        while pagina:
            filas, resumen = paginar(qs, ListaIn(pagina=pagina, limite=3))
            vistas += filas
            recorridas += 1
            self.assertEqual(resumen["total"], 7)
            pagina = resumen["siguiente"]
        self.assertEqual((len(vistas), recorridas, resumen["ocultas"]), (7, 3, 0))
        filas, resumen = paginar(qs, ListaIn(pagina=9, limite=3))
        self.assertEqual((filas, resumen["total"], resumen["siguiente"]), ([], 7, None))
        filas, resumen = paginar(list(range(5)), ListaIn(limite=2))
        self.assertEqual((filas, resumen["siguiente"], resumen["ocultas"]), ([0, 1], 2, 3))

    def test_las_listas_aceptan_pagina(self):
        for nombre in ("contactos.lista", "ventas.listado", "embudo.lista", "compras.ordenes",
                       "automatizaciones.ejecuciones"):  # fmt: skip
            entrada = registro.obtener(nombre).entrada
            self.assertTrue(issubclass(entrada, PaginaIn), nombre)
            self.assertGreaterEqual(registro.obtener(nombre).version, 2, nombre)


class ParidadDeFormulariosTests(SimpleTestCase):
    """Antes `paridad` solo leía vistas: un save() de formulario escribía sin dejar huella en la bitácora."""

    def revisar(self, codigo):
        with tempfile.TemporaryDirectory() as carpeta:
            archivo = Path(carpeta) / "forms.py"
            archivo.write_text(codigo, encoding="utf-8")
            return paridad.formularios_que_escriben(archivo)

    def test_detecta_save_que_escribe(self):
        codigo = (
            "class AltaForm:\n"
            "    def clean(self):\n"
            "        self.cleaned_data.update(x=1)\n"
            "    def save(self):\n"
            "        obj = super().save(commit=False)\n"
            "        obj.save()\n"
            "        Ficha.objects.filter(pk=1).update(titulo='x')\n"
            "        return obj\n"
            "class BuenaForm:\n"
            "    def save(self, usuario):\n"
            "        return acciones.ejecutar('fichas.crear', usuario, self.cleaned_data)\n"
        )
        self.assertEqual(self.revisar(codigo), ["forms.py:6 AltaForm.save", "forms.py:7 AltaForm.save"])

    def test_ningun_formulario_de_djangom_escribe(self):
        from importlib import import_module

        raiz = Path(acciones.__file__).parent.parent
        for archivo in sorted([*raiz.glob("*/forms.py"), *raiz.glob("*/formularios.py")]):
            try:
                servicios = import_module(f"djangom.{archivo.parent.name}.servicios")
            except ImportError:
                servicios = None
            with self.subTest(archivo=archivo.parent.name):
                self.assertEqual(paridad.formularios_que_escriben(archivo, servicios), [])

    def test_form_save_en_una_vista(self):
        import types

        servicios = types.ModuleType("tests.falso.servicios")
        with tempfile.TemporaryDirectory() as carpeta:
            archivo = Path(carpeta) / "vistas.py"
            archivo.write_text("def v(request, form):\n    form.save(commit=False)\n    form.save()\n")
            self.assertEqual(paridad.escrituras_directas(archivo, servicios), ["vistas.py:3 form.save"])


@override_settings(DJANGOM={**AJUSTES, "CONTACTOS_ALCANCE_POR_RESPONSABLE": True})
class AlcanceHeredadoTests(BaseContactos):
    """Antes una dirección, persona o pago se obtenía por id sin pasar por la visibilidad del contacto."""

    def setUp(self):
        self.ajeno = self.crear(responsable=self.otro_vendedor)
        self.direccion = Direccion.objects.create(contacto=self.ajeno, calle="Juárez", cp="44100")
        self.persona = PersonaDeContacto.objects.create(contacto=self.ajeno, nombre="Lu")

    def test_obtener_da_404_sobre_lo_ajeno(self):
        from django.http import Http404

        for modelo, obj in ((Direccion, self.direccion), (PersonaDeContacto, self.persona)):
            with self.subTest(modelo=modelo.__name__), self.assertRaises(Http404):
                permisos.obtener(self.vendedor, modelo, pk=obj.pk)
            self.assertEqual(permisos.obtener(self.otro_vendedor, modelo, pk=obj.pk), obj)
            self.assertEqual(permisos.obtener(self.jefe, modelo, pk=obj.pk), obj)

    def test_la_accion_responde_no_encontrado(self):
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("contactos.actualizar_direccion", self.vendedor, {"id": self.direccion.pk, "calle": "X"})

    def test_sin_alcance_en_el_padre_no_agrega_consulta(self):
        with override_settings(DJANGOM=AJUSTES):
            self.assertEqual(permisos.obtener(self.vendedor, Direccion, pk=self.direccion.pk), self.direccion)

    def test_pago_hereda_del_contacto(self):
        self.assertEqual(permisos.registro.padres["djangom_pagos.pago"], ("contacto",))

    def test_heredar_exige_llave_foranea(self):
        with self.assertRaises(ImproperlyConfigured):
            permisos.heredar_alcance(Direccion, "calle")
