"""djangom.acciones, revisión de seguridad 2026-10-31: los campos secretos de una entrada nunca quedan en claro.

Hallazgo: `permisos.crear_usuario` ocultaba la contraseña solo en la ejecución que salía bien; negada, fallida o con la
entrada inválida, `Ejecucion.datos` guardaba el diccionario crudo con la contraseña real. Ahora `Secreto` marca el campo
en el esquema y el ejecutor lo tapa por nombre en toda ruta.
"""

import hashlib
import hmac
import json

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from pydantic import Field

from djangom import acciones, permisos
from djangom.acciones import Efecto, Entrada, Secreto, accion, registro, secretos
from djangom.acciones.models import Confirmacion, Ejecucion, EstadoConfirmacion, Resultado
from djangom.permisos import registro as registro_permisos

User = get_user_model()
CLAVE = "Temporal-2026-x-secreta"
DATOS = {"usuario": "nueva", "nombre": "Nueva", "contrasena": CLAVE}


class _Sub(Entrada):
    llave: Secreto = ""
    nombre: str = ""


class _Con(Entrada):
    contrasena: Secreto = Field(min_length=1)
    subs: list[_Sub] = []
    otra: _Sub | None = None


class MecanismoTests(SimpleTestCase):
    def test_esquema_marca_el_campo(self):
        esquema = _Con.model_json_schema()["properties"]["contrasena"]
        self.assertEqual((esquema["secreto"], esquema["writeOnly"], esquema["minLength"]), (True, True, 1))

    def test_enmascara_crudo_y_anidado(self):
        crudo = {"contrasena": "a", "subs": [{"llave": "b", "nombre": "x"}], "otra": {"llave": "c"}, "extra": "d"}
        self.assertEqual(
            secretos.enmascarar(_Con, crudo),
            {"contrasena": "***", "subs": [{"llave": "***", "nombre": "x"}], "otra": {"llave": "***"}, "extra": "d"},
        )
        self.assertEqual(_Con(contrasena="a", otra={"llave": "c"}).model_dump(mode="json")["otra"]["llave"], "***")

    def test_huella_cambia_con_el_secreto(self):
        uno = secretos.huella(_Con, _Con(contrasena="a"))
        self.assertEqual(len(uno), 64)
        self.assertEqual(uno, secretos.huella(_Con, _Con(contrasena="a")))
        self.assertNotEqual(uno, secretos.huella(_Con, _Con(contrasena="b")))
        self.assertEqual(secretos.huella(_Sub, None), "")

    def test_catalogo_sin_contrasenas_en_texto_plano(self):
        """Todo campo de contraseña, secreto o llave del catálogo es `Secreto`."""
        sueltos = [
            f"{a.nombre}.{campo}"
            for a in registro.todas()
            if a.entrada is not None
            for campo in a.entrada.model_fields
            if any(p in campo for p in ("contrasena", "password", "secreto", "api_key"))
            and campo not in secretos.campos(a.entrada)
        ]
        self.assertEqual(sueltos, [])


class _CuentaIn(Entrada):
    usuario: str
    nombre: str = ""
    contrasena: Secreto = Field(min_length=1)


class BitacoraTests(TestCase):
    """`permisos.crear_usuario` es solo de personas desde 2026-11-08: la bitácora se prueba por la pantalla, y la
    confirmación (que solo pide una vía de agente) con `secretos.crear_cuenta`, una acción de prueba con el mismo
    campo secreto."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())

        @accion("secretos.crear_cuenta", permiso="usuarios.administrar", efecto=Efecto.CONFIGURACION, entrada=_CuentaIn)
        def crear_cuenta(usuario, datos):
            User.objects.create_user(datos.usuario, password=datos.contrasena)
            return {"usuario": datos.usuario}

        cls.addClassCleanup(registro.quitar, "secretos.crear_cuenta")
        permisos.registrar_rol("gestor_s", "Gestión", {"usuarios": "administrar"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.gestor = User.objects.create_user("gestor_s")
        permisos.asignar_rol(cls.gestor, "gestor_s")
        cls.nadie = User.objects.create_user("nadie_s")

    def crear(self, usuario, datos=DATOS, **kw):
        return acciones.ejecutar("permisos.crear_usuario", usuario, datos, via="web", **kw)

    def assertSinClave(self):
        filas = list(Ejecucion.objects.values("resultado", "datos", "motivo", "salida"))
        self.assertTrue(filas)
        self.assertNotIn(CLAVE, json.dumps(filas, default=str))

    def test_negada_no_guarda_la_contrasena(self):
        with self.assertRaises(acciones.SinPermiso):
            self.crear(self.nadie)
        fila = Ejecucion.objects.get(resultado=Resultado.NEGADA)
        self.assertEqual(fila.datos["contrasena"], "***")
        self.assertSinClave()

    def test_entrada_invalida_no_guarda_la_contrasena(self):
        with self.assertRaises(acciones.EntradaInvalida):
            self.crear(self.gestor, {**DATOS, "sobra": 1})
        self.assertEqual(Ejecucion.objects.get().datos["contrasena"], "***")
        self.assertSinClave()

    def test_fallida_simulada_ok_y_lote(self):
        self.crear(self.gestor, simular=True)
        self.crear(self.gestor)
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.crear(self.gestor)  # ya existe
        with self.assertRaises(acciones.ReglaDeNegocio):
            acciones.lote([("permisos.crear_usuario", {**DATOS, "usuario": "otra"}),
                           ("permisos.crear_usuario", DATOS)], self.gestor, via="web")  # fmt: skip
        resultados = sorted(Ejecucion.objects.values_list("resultado", flat=True))
        self.assertEqual(resultados.count(Resultado.SIMULADA), 1)
        self.assertEqual(resultados.count(Resultado.OK), 1)
        self.assertGreaterEqual(len(resultados), 4)
        self.assertTrue(User.objects.get(username="nueva").check_password(CLAVE))
        self.assertSinClave()

    @override_settings(DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"], "confirmar": ["secretos.*"]}})
    def test_confirmacion_ampara_solo_esa_contrasena(self):
        """La Confirmacion guardaba `datos` con "***" y la comparaba con "***": aprobada, servía con otra contraseña."""

        def crear(datos=DATOS, **kw):
            return acciones.ejecutar("secretos.crear_cuenta", self.gestor, datos, via="mcp", **kw)

        with self.assertRaises(acciones.RequiereConfirmacion) as caso:
            crear()
        confirmacion = Confirmacion.objects.get(pk=caso.exception.confirmacion)
        self.assertEqual(confirmacion.datos["contrasena"], "***")
        self.assertEqual(len(confirmacion.huella_secretos), 64)
        Confirmacion.objects.filter(pk=confirmacion.pk).update(estado=EstadoConfirmacion.APROBADA)
        with self.assertRaises(acciones.ConfirmacionInvalida):
            crear({**DATOS, "contrasena": "Otra-clave-2026-zz"}, confirmacion=confirmacion.pk)
        self.assertFalse(User.objects.filter(username="nueva").exists())
        crear(confirmacion=confirmacion.pk)
        self.assertTrue(User.objects.get(username="nueva").check_password(CLAVE))
        self.assertSinClave()


class _Mapas(Entrada):
    por_llave: dict[str, _Sub] = {}
    sueltos: dict[str, Secreto] = {}
    lista: list[Secreto] = []
    opcional: Secreto | None = None


class ContenedoresTests(SimpleTestCase):
    """Consejo 2026-10-31: un secreto dentro de `dict[str, Modelo]`, `dict[str, Secreto]`, `list[Secreto]` o
    `Secreto | None` salía en claro en la bitácora (el árbol aplicaba los campos del modelo a las llaves del
    diccionario) y no entraba en la huella de la confirmación, que entonces amparaba la misma llamada con otro
    secreto."""

    CRUDO = {"por_llave": {"a": {"llave": "s1", "nombre": "x"}}, "sueltos": {"b": "s2"}, "lista": ["s3"],
             "opcional": "s4"}  # fmt: skip

    def test_enmascara_diccionarios_y_listas(self):
        self.assertEqual(
            secretos.enmascarar(_Mapas, self.CRUDO),
            {"por_llave": {"a": {"llave": "***", "nombre": "x"}}, "sueltos": {"b": "***"}, "lista": "***",
             "opcional": "***"},
        )  # fmt: skip

    def test_la_huella_cubre_diccionarios_y_listas(self):
        base = secretos.huella(_Mapas, _Mapas.model_validate(self.CRUDO))
        self.assertEqual(len(base), 64)
        cambios = {"por_llave": {"a": {"llave": "otra"}}, "sueltos": {"b": "otra"}, "lista": ["otra"], "opcional": "o"}
        for campo, valor in cambios.items():
            with self.subTest(campo=campo):
                otro = _Mapas.model_validate({**self.CRUDO, campo: valor})
                self.assertNotEqual(base, secretos.huella(_Mapas, otro))

    def test_la_huella_de_un_secreto_simple_no_cambia(self):
        """Las confirmaciones pendientes guardan la huella: el arreglo no la mueve para un campo de primer nivel."""
        texto = json.dumps({".contrasena": "a"}, sort_keys=True, ensure_ascii=False)
        llave = f"djangom.acciones.secretos:{settings.SECRET_KEY}".encode()
        esperada = hmac.new(llave, texto.encode(), hashlib.sha256).hexdigest()
        self.assertEqual(secretos.huella(_Con, _Con(contrasena="a")), esperada)
