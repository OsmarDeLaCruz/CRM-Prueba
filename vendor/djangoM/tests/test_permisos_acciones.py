"""djangom.permisos por acciones: paridad fase 1, 2026-10-31.

Roles y usuarios como acciones: listar roles con sus niveles y usuarios con su rol (lee), asignar rol, crear usuario
con contraseña temporal y activar o desactivar (configuracion). El código manda sobre los roles (solo se asignan los
declarados) y nadie da más de lo que tiene.
"""

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from djangom import acciones, permisos
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion
from djangom.permisos import acciones as acciones_permisos
from djangom.permisos import cuentas, nucleo
from djangom.permisos import registro as registro_permisos
from djangom.web.contrasena_temporal import tiene_contrasena_temporal

User = get_user_model()
CONTRATO = {
    "permisos.activar": ("configuracion", "usuarios.administrar"),
    "permisos.ajustes": ("lee", "usuarios.ver"),
    "permisos.guardar_ajustes": ("configuracion", "usuarios.administrar"),
    "permisos.asignar_rol": ("configuracion", "usuarios.administrar"),
    "permisos.crear_usuario": ("configuracion", "usuarios.administrar"),
    "permisos.desactivar": ("configuracion", "usuarios.administrar"),
    "permisos.roles": ("lee", "usuarios.ver"),
    "permisos.usuarios": ("lee", "usuarios.ver"),
}


class ParidadTests(SimpleTestCase):
    def test_nucleo_cubierto_y_contrato(self):
        self.assertEqual(paridad.huecos(nucleo, acciones_permisos.SIN_ACCION), [])
        self.assertEqual(paridad.huecos(cuentas, acciones_permisos.SIN_ACCION_CUENTAS), [])
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("permisos.")}
        self.assertEqual(propias, CONTRATO)


class AccionesTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_rol("gestor", "Gestión de usuarios", {"usuarios": "administrar", "contactos": "editar"})
        permisos.registrar_rol("vendedor_p", "Vendedor P", {"contactos": "editar"})
        permisos.registrar_rol("jefe_p", "Jefe P", {"contactos": "administrar"})
        permisos.registrar_rol("todo_p", "Todo P", todo=True)
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.gestor = User.objects.create_user("gestor")
        permisos.asignar_rol(cls.gestor, "gestor")
        cls.vendedor = User.objects.create_user("vende")
        permisos.asignar_rol(cls.vendedor, "vendedor_p")
        cls.jefe = User.objects.create_user("jefe")
        permisos.asignar_rol(cls.jefe, "jefe_p")
        cls.raiz = User.objects.create_superuser("raiz", "r@ejemplo.test", "x")

    def correr(self, nombre, usuario, datos=None, **kw):
        via = "web" if nombre in ("asignar_rol", "guardar_ajustes", "crear_usuario", "activar", "desactivar") else "mcp"
        return acciones.ejecutar(f"permisos.{nombre}", usuario, datos, via=via, **kw)

    def test_listas(self):
        roles = {r["clave"]: r for r in self.correr("roles", self.gestor).salida["roles"]}
        self.assertEqual(roles["jefe_p"]["niveles"]["contactos"], "administrar")
        self.assertFalse(roles["jefe_p"]["puedes_asignar"])
        filas = self.correr("usuarios", self.gestor, {"rol": "vendedor_p"}).salida["usuarios"]
        self.assertEqual([(u["usuario"], u["rol"]["clave"]) for u in filas], [("vende", "vendedor_p")])

    def test_asignar_sin_dar_mas_de_lo_que_tiene(self):
        hecho = self.correr("asignar_rol", self.gestor, {"id": self.vendedor.pk, "rol": "gestor"})
        self.assertEqual(hecho.salida["rol"]["clave"], "gestor")
        for rol in ("jefe_p", "todo_p", "inventado"):
            with self.subTest(rol), self.assertRaises(acciones.ReglaDeNegocio):
                self.correr("asignar_rol", self.gestor, {"id": self.vendedor.pk, "rol": rol})
        with self.assertRaises(acciones.ReglaDeNegocio):  # alguien con más que él
            self.correr("asignar_rol", self.gestor, {"id": self.jefe.pk, "rol": None})
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("desactivar", self.gestor, {"id": self.raiz.pk})
        self.correr("asignar_rol", self.raiz, {"id": self.jefe.pk, "rol": "todo_p"})

    def test_crear_activar_y_desactivar(self):
        datos = {"usuario": "nueva", "nombre": "Nueva", "contrasena": "Temporal-2026-x", "rol": "vendedor_p"}
        hecho = self.correr("crear_usuario", self.gestor, datos)
        cuenta = User.objects.get(username="nueva")
        self.assertTrue(cuenta.check_password("Temporal-2026-x"))
        self.assertTrue(tiene_contrasena_temporal(cuenta))
        self.assertEqual(Ejecucion.objects.get(pk=hecho.ejecucion).datos["contrasena"], "***")
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("crear_usuario", self.gestor, {**datos, "usuario": "NUEVA"})
        self.correr("desactivar", self.gestor, {"id": cuenta.pk})
        self.assertFalse(User.objects.get(pk=cuenta.pk).is_active)
        self.correr("activar", self.gestor, {"id": cuenta.pk})
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("desactivar", self.gestor, {"id": self.gestor.pk})

    def test_crear_usuario_devuelve_datos_con_el_id(self):
        """MaxiFum, 2026-11-15: se esperaba el usuario y crear_usuario devuelve un dict (contrato de toda acción). El
        docstring dice qué llaves trae y que el objeto sale de valor["id"]."""
        datos = {"usuario": "otra", "nombre": "Otra", "contrasena": "Temporal-2026-x", "rol": "vendedor_p"}
        hecho = self.correr("crear_usuario", self.gestor, datos)
        self.assertEqual(set(hecho.valor), {"id", "usuario", "nombre", "correo", "activo", "superusuario", "rol"})
        self.assertEqual(User.objects.get(pk=hecho.valor["id"]).username, "otra")
        self.assertIn('valor["id"]', acciones_permisos.crear_usuario.__doc__)

    def test_crear_usuario_correo_unico_y_actor_releido(self):
        """Auditoría 2b (PR #11): crear_usuario no revisaba el correo ni releía a quien da de alta bajo candado, como sí
        lo hace «Mi cuenta» (djangom.web.unicidad)."""
        datos = {"usuario": "con_correo", "correo": "Repetido@X.mx", "contrasena": "Temporal-2026-x"}
        self.correr("crear_usuario", self.gestor, datos)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "correo"):
            self.correr("crear_usuario", self.gestor, {**datos, "usuario": "otra", "correo": "repetido@x.MX"})
        viejo = User.objects.get(pk=self.gestor.pk)
        self.assertTrue(permisos.puede(viejo, "usuarios.administrar"))  # su permiso queda en la caché del objeto
        permisos.asignar_rol(User.objects.get(pk=self.gestor.pk), "vendedor_p")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Ya no tienes permiso"):
            self.correr("crear_usuario", viejo, {**datos, "usuario": "tercera", "correo": ""})
        self.assertFalse(User.objects.filter(username="tercera").exists())

    def test_crear_usuario_solo_personas(self):
        """Auditoría 2026-11-08: un agente con «usuarios.administrar» daba de alta cuentas con contraseña, igual que
        ya no puede asignar un rol. Por cualquier vía de agente, FueraDeAlcance y ninguna cuenta nueva."""
        datos = {"usuario": "por_agente", "contrasena": "Temporal-2026-x"}
        for via in ("mcp", "rest"):
            with self.subTest(via), self.assertRaises(acciones.FueraDeAlcance):
                acciones.ejecutar("permisos.crear_usuario", self.raiz, datos, via=via)
        self.assertFalse(User.objects.filter(username="por_agente").exists())

    def test_alta_o_edicion_sin_rol_es_sin_acceso(self):
        """T1-15, cimejal e2a4e08: una alta sin tocar el rol quedaba en el primero (Dirección) y editar a alguien sin
        rol lo subía a él. Aquí, sin rol no hay módulo ni fila, aunque el modelo no tenga alcance propio."""
        from tests.app_prueba.models import Linea

        Linea.objects.create(nombre="Línea")
        nueva = self.correr("crear_usuario", self.gestor, {"usuario": "sinrol", "contrasena": "Temporal-2026-x"})
        self.assertIsNone(nueva.salida["rol"])
        self.correr("asignar_rol", self.raiz, {"id": self.vendedor.pk, "rol": None})
        self.assertEqual(permisos.visibles(self.gestor, Linea).count(), 1)  # con rol, el modelo sin alcance se ve
        for cuenta in (User.objects.get(username="sinrol"), User.objects.get(pk=self.vendedor.pk)):
            with self.subTest(cuenta=cuenta.username):
                self.assertIsNone(permisos.rol_de(cuenta))
                self.assertEqual(permisos.modulos_visibles(cuenta), [])
                self.assertFalse(any(permisos.puede(cuenta, m, "ver") for m in registro_permisos.modulos))
                self.assertEqual(permisos.visibles(cuenta, Linea).count(), 0)

    def test_permiso_alcance_ajeno_y_simular(self):
        with self.assertRaises(acciones.SinPermiso):
            self.correr("usuarios", self.vendedor, {})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("activar", self.gestor, {"id": 999999})
        with self.assertRaises(acciones.FueraDeAlcance):  # quién entra lo decide una persona, no un agente
            acciones.ejecutar("permisos.desactivar", self.gestor, {"id": self.vendedor.pk}, via="mcp")
        self.correr("desactivar", self.gestor, {"id": self.vendedor.pk}, simular=True)
        self.assertTrue(User.objects.get(pk=self.vendedor.pk).is_active)
