"""djangom.permisos.pruebas: la matriz rol × ruta, sus centinelas y `recorrer_como`, sobre las rutas de prueba de
djangom.permisos, djangom.reportes y djangom.paleta juntas (tests/permisos_matriz_urls.py).

T3-05 de la auditoría de CRM (2026-11-08): coebsa (`nucleo/tests/test_matriz_roles.py` y `test_matriz_post.py`,
commits cbc8470 y 3ba82b5) y cimejal (`crm/tests/test_botones_sin_permiso.py`) escribieron cada uno su matriz; de
~32 commits de fugas por rol en cimejal y ~19 en coebsa, la mayoría eran una ruta nueva que nadie decidió quién veía,
un costo que se colaba en un Excel o un botón visible que daba 403.
"""

import sys
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from djangom import permisos
from djangom.permisos import registro
from djangom.permisos.pruebas import Matriz, por_columnas, rutas, texto_de
from djangom.reportes import nucleo as reportes
from djangom.reportes import registrar
from tests import test_permisos as base_permisos
from tests import test_reportes as base_reportes
from tests.app_prueba.models import Ficha, Linea
from tests.permisos_matriz_urls import COSTO

User = get_user_model()
ROLES = ("direccion", "captura", "consulta", "admin", "sin_rol", "anonimo")
CON_MILES = "77,771.13"

# Lo que cada rol recibe; «-/302»: solo POST. Las fichas son de la línea A; «[ajena]» es una de la línea B.
TABLA = {
    #                                              dir      cap      con      adm      nadie    anon
    "fichas":                                     "200      200      200      200      403      302",
    "ficha":                                      "200      200      200      200      403      302",
    "ficha[ajena]":                               "404      404      404      200      403      302",
    "ficha_editar":                               "405/403  405/302  405/403  405/302  405/403  405/302",
    "ficha_mixta":                                "200/403  200/200  200/403  200/200  403/403  302/302",
    "ficha_mixta_clase":                          "200/403  200/200  200/403  200/200  403/403  302/302",
    "ajustes":                                    "403      403      403      200      403      302",
    "reportes":                                   "200      403      200      200      403      302",
    "/pagina/":                                   "200      200      200      200      200      200",
    "/salud/":                                    "200      200      200      200      200      200",
    "costo":                                      "200      200      200      200      403      302",
    "costo_excel":                                "200      200      200      200      403      302",
    "djangom_reportes:catalogo":                  "200      403      200      200      403      302",
    "djangom_reportes:detalle[casos]":            "200      403      200      200      403      302",
    "djangom_reportes:detalle[costos]":           "200      403      403      200      403      302",
    "djangom_reportes:detalle[costos]?formato=xlsx": "200   403      403      200      403      302",
    "djangom_paleta:buscar":                      "200      200      200      200      200      302",
}  # fmt: skip
COSTOS_OCULTOS = (COSTO, CON_MILES)
fugas = override_settings(ROOT_URLCONF="tests.permisos_matriz_fugas_urls")


# Las plantillas de las pruebas de permisos (la página con menú) más las de la suite (base.html de los reportes).
PLANTILLAS = [
    {
        **settings.TEMPLATES[0],
        "APP_DIRS": False,
        "OPTIONS": {
            **settings.TEMPLATES[0]["OPTIONS"],
            "context_processors": [
                *settings.TEMPLATES[0]["OPTIONS"]["context_processors"],
                "djangom.permisos.contexto.permisos",
            ],
            "loaders": [
                ("django.template.loaders.locmem.Loader", base_permisos.PLANTILLAS),
                "django.template.loaders.filesystem.Loader",
                "django.template.loaders.app_directories.Loader",
            ],
        },
    }
]


@override_settings(ROOT_URLCONF="tests.permisos_matriz_urls", LOGIN_URL="/entrar/", TEMPLATES=PLANTILLAS)
class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        registro.restaurar(({}, {}, {}))
        base_permisos.declarar()
        permisos.registrar_modulo("costos", "Costos")
        permisos.registrar_rol("direccion", "Dirección", {"registros": "ver", "reportes": "ver", "costos": "ver"})
        registrar(base_reportes.ReporteDeCostos)
        cls.addClassCleanup(reportes.quitar, "costos")
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar(podar=True)
        linea_a, linea_b = Linea.objects.create(nombre="A"), Linea.objects.create(nombre="B")
        cuentas = {}
        for rol in ROLES[:4]:
            cuentas[rol] = User.objects.create_user(rol)
            permisos.asignar_rol(cuentas[rol], rol)
            linea_a.miembros.add(cuentas[rol])
        cuentas["sin_rol"] = User.objects.create_user("nadie")
        cuentas["anonimo"] = None
        cls.cuentas = cuentas
        cls.propia = Ficha.objects.create(titulo="Propia", linea=linea_a, responsable=cuentas["captura"])
        cls.ajena = Ficha.objects.create(titulo="Ajena", linea=linea_b)
        cls.matriz = cls.armar(TABLA)

    @classmethod
    def armar(cls, tabla, roles=ROLES, **extra) -> Matriz:
        return Matriz(
            por_columnas(roles, tabla),
            usuarios={rol: cls.cuentas[rol] for rol in roles},
            parametros={
                "ficha[ajena]": lambda: [cls.ajena.pk],
                "ficha": lambda: [cls.propia.pk],
                "ficha_editar": lambda: [cls.propia.pk],
                "ficha_mixta": lambda: [cls.propia.pk],
                "ficha_mixta_clase": lambda: [cls.propia.pk],
                "djangom_reportes:detalle[casos]": ["casos"],
                "djangom_reportes:detalle[costos]": ["costos"],
            },
            cuerpos={fila: {"titulo": "Cambiada"} for fila in ("ficha_editar", "ficha_mixta", "ficha_mixta_clase")},
            centinelas={"captura": COSTOS_OCULTOS, "consulta": COSTOS_OCULTOS},
            **extra,
        )


class MatrizTests(Base):
    def test_toda_ruta_declarada_y_cada_rol_con_su_codigo(self):
        self.matriz.afirmar(self)

    def test_los_post_se_deshacen(self):
        self.assertEqual(self.matriz.recorrer(), [])
        self.propia.refresh_from_db()
        self.assertEqual(self.propia.titulo, "Propia")

    def test_cuenta_sin_columna_truena(self):
        with self.assertRaisesMessage(ValueError, "sin_rol"):
            Matriz({"admin": {}}, usuarios={"admin": None, "sin_rol": None})
        with self.assertRaisesMessage(ValueError, "«x» trae 1 columnas y hay 2 roles"):
            por_columnas(("a", "b"), {"x": "200"})

    def test_por_columnas(self):
        self.assertEqual(
            por_columnas(("a", "b"), {"x": "200 -/302", "y": "403/403 -"}),
            {"a": {"x": 200, "y": (403, 403)}, "b": {"x": (None, 302), "y": None}},
        )

    def test_rutas_por_nombre_o_por_url_y_excluir(self):
        todas = rutas()
        self.assertIn("fichas/<int:pk>/", todas)
        self.assertEqual(todas["informes/<slug:clave>/"], "djangom_reportes:detalle")
        self.assertEqual(todas["pagina/"], "pagina")
        self.assertEqual(todas["salud/"], "/salud/")
        self.assertNotIn("paleta/buscar/", rutas(excluir=("djangom_paleta:",)))

    def test_una_diferencia_se_reporta_con_rol_metodo_y_fila(self):
        tabla = {"ajustes": "200 403", "ficha_mixta": "200/200 200/200"}
        fallas = self.armar(tabla, roles=("consulta", "admin")).recorrer()
        self.assertEqual(
            fallas,
            [
                "consulta GET «ajustes»: 403, se esperaba 200.",
                "consulta POST «ficha_mixta»: 403, se esperaba 200.",
                "admin GET «ajustes»: 200, se esperaba 403.",
            ],
        )

    def test_botones_visibles_de_cada_rol_llevan_a_donde_puede_entrar(self):
        """cimejal test_botones_sin_permiso: el menú y las páginas que cada rol abre no le enseñan un 403."""
        for rol in ROLES[:4]:
            with self.subTest(rol=rol):
                self.assertEqual(self.matriz.recorrer_como(rol), [])


@fugas
class FugasTests(Base):
    def test_ruta_nueva_sin_declarar_falla_con_su_nombre(self):
        fallas = self.matriz.sin_declarar()
        self.assertEqual(len(fallas), 1, fallas)
        self.assertIn("«botones»", fallas[0])
        self.assertIn("direccion, captura, consulta, admin, sin_rol, anonimo", fallas[0])

    def test_fila_que_ya_no_existe_falla(self):
        matriz = self.armar({**TABLA, "botones": "200 200 200 200 403 302", "quitada": "200 200 200 200 200 200"})
        self.assertEqual(
            matriz.sin_declarar(),
            sorted(f"Fila «quitada» de {rol} no lleva a ninguna ruta (NoReverseMatch)." for rol in ROLES),
        )

    def test_centinela_en_html_y_en_excel(self):
        """coebsa cbc8470: el costo se colaba en el Excel de un rol que no lo veía en pantalla."""
        fallas = self.armar({"costo": "200 200", "costo_excel": "200 200"}, roles=("direccion", "consulta")).recorrer()
        self.assertEqual(
            fallas,
            [
                f"consulta GET «costo» muestra lo que no debe: {COSTO}.",
                f"consulta GET «costo_excel» muestra lo que no debe: {COSTO}.",
            ],
        )

    def test_pdf_que_no_se_puede_leer_no_pasa_limpio(self):
        pdf = SimpleNamespace(streaming=False, content=b"%PDF-1.7 ...")
        with mock.patch.dict(sys.modules, {"pypdf": None}):
            self.assertIsNone(texto_de(pdf))
        self.assertEqual(texto_de(SimpleNamespace(streaming=False, content=b"PK\x03\x04roto")), None)

    def test_recorrer_como_atrapa_el_boton_que_da_403(self):
        fallas = self.matriz.recorrer_como("consulta", ["botones"])
        self.assertEqual(
            fallas,
            [
                "consulta: «botones» muestra «Ajustes» (GET /ajustes/), que da 403.",
                f"consulta: «botones» muestra «form» (POST /fichas/{self.propia.pk}/editar/), que da 403.",
            ],
        )
        self.assertEqual(self.matriz.recorrer_como("admin", ["botones"]), [])
