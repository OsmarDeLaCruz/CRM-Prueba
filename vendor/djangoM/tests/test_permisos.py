"""djangom.permisos: roles sobre auth.Group, permiso por módulo y nivel, alcance por fila, vistas y plantillas.

Las pruebas portadas conservan el hallazgo que las originó: Creativo (PermisosTest de test_vistas: sin rol no ve nada,
otra línea responde 404 también por POST, el administrador ve todas las líneas, el menú no muestra lo que el rol no
abre) y cimejal (PermisosTests y UsuariasTests de test_configuracion: 403 amable o JSON, nada cambia con un POST sin
permiso, la superusuaria entra sin grupo, un solo grupo de rol conservando los ajenos, el select de rol empieza
vacío). Las de la unión (sincronización idempotente, el código manda sobre el admin, renombrar un rol, podar, has_perm
de Django, htmx, filtro de plantilla, menú sin consultas) son nuevas. Los roles y módulos son neutros.

Las de 0.2.0 vienen de cimejal (crm/tests/test_permisos_roles.py y test_fugas_alcance.py): una consulta por petición,
la cuenta con dos grupos de rol (manda el más restrictivo: una ejecutiva de AFAMJAL con un grupo de más veía CIMEJAL),
el rol de una cuenta inactiva, la vista que se lee con un nivel y se cambia con otro, el 403 de Configuración y la
migración que juntó Prospección y Atención a afiliados en un rol.
"""

import json
from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Group, Permission
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.sql import emit_post_migrate_signal
from django.http import Http404
from django.template import Context, Template
from django.test import RequestFactory, TestCase, override_settings

from djangom import permisos
from djangom.permisos import registro
from djangom.permisos.contexto import permisos as contexto_permisos
from tests.app_prueba.models import Ficha, Linea

User = get_user_model()
AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}
HTMX = {"HTTP_HX_REQUEST": "true"}

PLANTILLAS = {
    "pruebas/permisos.html": (
        "{% load djangom_permisos %}<nav>{% for m in permisos.modulos %}"
        '<a href="{{ m.href }}" data-nivel="{{ m.nivel }}">{{ m.nombre }}</a>{% endfor %}</nav>'
        '<p class="rol">{{ permisos.rol }}</p>'
        '{% if user|puede:"registros.editar" %}<button>Editar</button>{% endif %}'
        '{% if user|puede:"reportes.ver" %}<a class="ir-reportes">Ver reportes</a>{% endif %}'
    ),
    "pruebas/ajustes_403.html": '<h1>Ajustes cerrados</h1><p class="mensaje">{{ mensaje }}</p>',
}
pantallas = override_settings(
    ROOT_URLCONF="tests.permisos_urls",
    LOGIN_URL="/entrar/",
    TEMPLATES=[
        {
            "BACKEND": "django.template.backends.django.DjangoTemplates",
            "OPTIONS": {
                "loaders": [
                    ("django.template.loaders.locmem.Loader", PLANTILLAS),
                    "django.template.loaders.app_directories.Loader",
                ],
                "context_processors": [
                    "django.template.context_processors.request",
                    "django.contrib.auth.context_processors.auth",
                    "django.contrib.messages.context_processors.messages",
                    "djangom.permisos.contexto.permisos",
                ],
            },
        }
    ],
)


def declarar():
    """Lo que un proyecto pondría en el ready() de su app."""
    permisos.registrar_modulo("registros", "Registros", url="fichas")
    permisos.registrar_modulo("reportes", "Reportes", url="reportes")
    permisos.registrar_modulo("ajustes", "Ajustes")
    permisos.registrar_rol("captura", "Captura", {"registros": "editar"})
    permisos.registrar_rol("consulta", "Consulta", {"registros": "ver", "reportes": "ver"})
    permisos.registrar_rol("supervision", "Supervisión", {"registros": "administrar", "reportes": "editar"})
    permisos.registrar_rol("admin", "Administración general", todo=True)

    @permisos.registrar_alcance(Ficha)
    def fichas_visibles(usuario, qs):
        # Con un rol combinado, la regla de cada parte una tras otra: queda lo que todas dejan ver.
        for rol in permisos.rol_de(usuario).partes:
            if rol.clave == "captura":
                qs = permisos.solo_lo_mio("responsable")(usuario, qs)
            else:
                qs = permisos.solo_de("linea", lambda u: u.lineas_prueba.all())(usuario, qs)
        return qs


class Base(TestCase):
    """Registra los módulos y roles de las pruebas, sincroniza y deja el registro como estaba al terminar."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        # Desde vacío: los módulos de djangoM instalados (adjuntos, actividades…) se registran en ready() y las pruebas
        # cuentan módulos y permisos exactos.
        registro.restaurar(({}, {}, {}))
        declarar()
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar(podar=True)  # fuera los permisos que el migrate creó para los módulos instalados
        cls.linea_a = Linea.objects.create(nombre="Línea A")
        cls.linea_b = Linea.objects.create(nombre="Línea B")
        cls.captura = cls.usuario("cap", "captura", cls.linea_a)
        cls.consulta = cls.usuario("con", "consulta", cls.linea_a)
        cls.supervision = cls.usuario("sup", "supervision", cls.linea_a)
        cls.admin = cls.usuario("adm", "admin")
        cls.root = User.objects.create_superuser("root", password=None)
        cls.sin_rol = User.objects.create_user("nadie")
        cls.inactivo = cls.usuario("ido", "consulta", cls.linea_a)
        cls.inactivo.is_active = False
        cls.inactivo.save()
        cls.de_captura = Ficha.objects.create(titulo="A de captura", linea=cls.linea_a, responsable=cls.captura)
        cls.de_consulta = Ficha.objects.create(titulo="A de consulta", linea=cls.linea_a, responsable=cls.consulta)
        cls.de_b = Ficha.objects.create(titulo="B suelta", linea=cls.linea_b)

    @classmethod
    def usuario(cls, nombre, rol=None, linea=None):
        u = User.objects.create_user(nombre)  # sin contraseña: force_login no la pide y no se paga el hash
        if rol:
            permisos.asignar_rol(u, rol)
        if linea:
            linea.miembros.add(u)
        return u

    def fresco(self, usuario):
        """El usuario recién leído, sin lo que el objeto de la clase haya guardado de su rol y permisos."""
        return User.objects.get(pk=usuario.pk)

    def temporal(self):
        """Lo que la prueba registre de más se quita al terminar."""
        self.addCleanup(registro.restaurar, registro.copia())


# --- Sincronización ---------------------------------------------------------------------------------


class SincronizarTests(Base):
    def codigos(self, nombre_grupo):
        return set(Group.objects.get(name=nombre_grupo).permissions.values_list("codename", flat=True))

    def test_crea_permisos_por_nivel_acumulativos(self):
        modulos = Permission.objects.filter(content_type__app_label="djangom_permisos")
        self.assertEqual(modulos.count(), 9)  # 3 módulos x ver/editar/administrar
        self.assertEqual(modulos.get(codename="editar_registros").name, "Editar Registros")
        self.assertEqual(self.codigos("Captura"), {"ver_registros", "editar_registros"})
        self.assertEqual(self.codigos("Consulta"), {"ver_registros", "ver_reportes"})
        self.assertEqual(len(self.codigos("Administración general")), 9)

    def test_es_idempotente(self):
        grupos, permisos_antes = Group.objects.count(), Permission.objects.count()
        resumen = permisos.sincronizar()
        self.assertEqual(set(resumen.values()), {0})
        self.assertEqual((Group.objects.count(), Permission.objects.count()), (grupos, permisos_antes))

    def test_el_codigo_manda_y_lo_ajeno_se_conserva(self):
        grupo = Group.objects.get(name="Captura")
        ajeno = Permission.objects.get(codename="view_user")
        grupo.permissions.add(Permission.objects.get(codename="administrar_registros"), ajeno)
        self.assertEqual(permisos.sincronizar()["grupos_cambiados"], 1)
        self.assertEqual(self.codigos("Captura"), {"ver_registros", "editar_registros", "view_user"})

    def test_renombrar_un_rol_conserva_a_sus_usuarios(self):
        self.temporal()
        permisos.registrar_rol("captura", "Captura de datos", {"registros": "editar"}, antes=["Captura"])
        self.assertEqual(permisos.sincronizar()["grupos_renombrados"], 1)
        self.assertFalse(Group.objects.filter(name="Captura").exists())
        self.assertEqual(permisos.rol_de(self.fresco(self.captura)).nombre, "Captura de datos")

    def test_podar_solo_si_se_pide(self):
        self.temporal()
        permisos.registrar_modulo("extra", "Extra")
        permisos.sincronizar()
        del registro.modulos["extra"]
        self.assertEqual(permisos.sincronizar()["permisos_podados"], 0)
        self.assertTrue(Permission.objects.filter(codename="ver_extra").exists())
        self.assertEqual(permisos.sincronizar(podar=True)["permisos_podados"], 3)
        self.assertFalse(Permission.objects.filter(codename="ver_extra").exists())

    def test_una_errata_en_un_rol_no_quita_permisos_en_silencio(self):
        self.temporal()
        permisos.registrar_rol("otro", "Otro", {"registro": "ver"})
        with self.assertRaisesMessage(ImproperlyConfigured, "registro"):
            permisos.sincronizar()

    def test_registrar_valida(self):
        self.temporal()
        for llamada in (
            lambda: permisos.registrar_modulo("Ventas", "Ventas"),
            lambda: permisos.registrar_modulo("ventas", ""),
            lambda: permisos.registrar_rol("otro", "Otro", {"registros": "leer"}),
            lambda: permisos.registrar_rol("otro", "Captura"),  # mismo grupo que «captura»
        ):
            with self.subTest(), self.assertRaises(ImproperlyConfigured):
                llamada()

    def test_antes_junta_todos_los_grupos_viejos(self):
        # cimejal 0007_roles_djangom: Prospección y Atención a afiliados pasaron a un solo rol; renombrar solo el
        # primero dejaba a las usuarias del segundo sin rol.
        self.temporal()
        vieja = Group.objects.create(name="Vieja captura")
        ajeno = Permission.objects.get(codename="view_user")
        vieja.permissions.add(ajeno, Permission.objects.get(codename="administrar_registros"))
        otra = self.usuario("otra")
        vieja.user_set.add(otra)
        permisos.registrar_rol(
            "captura", "Captura de datos", {"registros": "editar"}, antes=["Captura", "Vieja captura"]
        )
        resumen = permisos.sincronizar()
        self.assertEqual((resumen["grupos_renombrados"], resumen["grupos_unidos"]), (1, 1))
        self.assertFalse(Group.objects.filter(name__in=["Captura", "Vieja captura"]).exists())
        grupo = Group.objects.get(name="Captura de datos")
        self.assertEqual(set(grupo.user_set.values_list("username", flat=True)), {"cap", "otra"})
        self.assertEqual(self.codigos("Captura de datos"), {"ver_registros", "editar_registros", "view_user"})
        self.assertEqual(permisos.rol_de(self.fresco(otra)).clave, "captura")
        self.assertEqual(set(permisos.sincronizar().values()), {0})

    def test_antes_junta_aunque_el_grupo_del_rol_ya_exista(self):
        self.temporal()
        vieja = Group.objects.create(name="Vieja captura")
        otra = self.usuario("otra")
        vieja.user_set.add(otra)
        permisos.registrar_rol("captura", "Captura", {"registros": "editar"}, antes=["Vieja captura"])
        resumen = permisos.sincronizar()
        self.assertEqual((resumen["grupos_renombrados"], resumen["grupos_unidos"]), (0, 1))
        self.assertEqual(permisos.rol_de(self.fresco(otra)).clave, "captura")

    def test_antes_no_puede_ser_un_rol_vigente_ni_de_dos_roles(self):
        for antes in (("captura", ["Consulta"]), ("otro", ["Vieja"])):
            with self.subTest(antes=antes):
                self.temporal()
                permisos.registrar_rol("captura", "Captura", {"registros": "editar"}, antes=["Vieja"])
                permisos.registrar_rol(antes[0], antes[0].title(), antes=antes[1])
                with self.assertRaises(ImproperlyConfigured):
                    permisos.sincronizar()

    def test_comando(self):
        salida = StringIO()
        call_command("sincronizar_permisos", stdout=salida)
        self.assertIn("grupos_creados: 0", salida.getvalue())

    def test_cada_migrate_deja_los_grupos_como_dice_el_codigo(self):
        Group.objects.filter(name="Consulta").delete()
        emit_post_migrate_signal(verbosity=0, interactive=False, db="default")
        self.assertEqual(self.codigos("Consulta"), {"ver_registros", "ver_reportes"})

    def test_has_perm_de_django_entiende_el_rol(self):
        # La razón de guardar el rol en auth.Group: Django, el admin y PermissionRequiredMixin dicen lo mismo.
        consulta = self.fresco(self.consulta)
        self.assertTrue(consulta.has_perm("djangom_permisos.ver_registros"))
        self.assertFalse(consulta.has_perm("djangom_permisos.editar_registros"))

    def test_un_permiso_suelto_del_admin_cuenta(self):
        consulta = self.fresco(self.consulta)
        consulta.user_permissions.add(Permission.objects.get(codename="ver_ajustes"))
        self.assertTrue(permisos.puede(self.fresco(consulta), "ajustes.ver"))


# --- Rol y nivel ------------------------------------------------------------------------------------


class RolTests(Base):
    def test_un_solo_rol_y_los_grupos_ajenos_se_quedan(self):
        # cimejal asignar_grupo: deja a la usuaria en un solo grupo del CRM y conserva los que no son del CRM.
        u = self.fresco(self.captura)
        u.groups.add(Group.objects.create(name="Boletín"))
        permisos.asignar_rol(u, "consulta")
        self.assertEqual(set(u.groups.values_list("name", flat=True)), {"Boletín", "Consulta"})
        permisos.asignar_rol(u, None)
        self.assertEqual(set(u.groups.values_list("name", flat=True)), {"Boletín"})

    def test_asignar_rol_no_deja_permisos_viejos_en_el_objeto(self):
        u = self.fresco(self.captura)
        self.assertTrue(permisos.puede(u, "registros.editar"))
        permisos.asignar_rol(u, "consulta")
        self.assertFalse(permisos.puede(u, "registros.editar"))
        self.assertEqual(permisos.rol_de(u).clave, "consulta")

    def test_asignar_un_rol_cuyo_grupo_no_existe_lo_crea_con_permisos(self):
        Group.objects.filter(name="Supervisión").delete()
        u = self.fresco(self.sin_rol)
        permisos.asignar_rol(u, "supervision")
        self.assertTrue(permisos.puede(u, "registros.administrar"))

    def test_con_dos_grupos_de_rol_manda_el_mas_restrictivo(self):
        # Antes mandaba el primero registrado (0.1.0); ver RolCombinadoTests.
        u = self.fresco(self.consulta)
        u.groups.add(Group.objects.get(name="Captura"))
        rol = permisos.rol_de(self.fresco(u))
        self.assertEqual(rol.clave, "captura+consulta")
        self.assertEqual([r.clave for r in rol.partes], ["captura", "consulta"])

    def test_superusuario_sin_grupo_entra_a_todo(self):
        # cimejal test_superusuario_entra_aunque_no_tenga_grupo.
        self.assertIsNone(permisos.rol_de(self.root))
        self.assertTrue(permisos.es_admin(self.root))
        self.assertTrue(permisos.puede(self.root, "ajustes.administrar"))
        self.assertEqual(permisos.nombre_rol(self.root), "Administración")

    def test_rol_de_administrador_ve_todo_aunque_no_se_haya_sincronizado(self):
        # Creativo: el administrador general ve todo; aquí, aunque alguien le quite los permisos al grupo en el admin.
        Group.objects.get(name="Administración general").permissions.clear()
        admin = self.fresco(self.admin)
        self.assertTrue(permisos.es_admin(admin))
        self.assertTrue(permisos.puede(admin, "ajustes.administrar"))
        self.assertEqual(permisos.nivel_de(admin, "reportes"), "administrar")

    def test_sin_rol_no_ve_nada(self):
        # Creativo: rol_de None → lineas_de vacío; la barra dice «Sin rol asignado».
        u = self.sin_rol
        self.assertIsNone(permisos.rol_de(u))
        self.assertEqual(permisos.nombre_rol(u), "Sin rol asignado")
        self.assertFalse(permisos.puede(u, "registros.ver"))
        self.assertEqual(permisos.modulos_visibles(u), [])
        self.assertFalse(permisos.visibles(u, Ficha).exists())
        self.assertFalse(permisos.visibles(u, Linea).exists())

    def test_inactivo_no_puede_nada(self):
        self.assertIsNone(permisos.rol_de(self.inactivo))
        self.assertFalse(permisos.puede(self.inactivo, "registros.ver"))
        self.assertFalse(permisos.visibles(self.inactivo, Ficha).exists())

    def test_niveles_acumulativos(self):
        u = self.fresco(self.captura)
        self.assertTrue(permisos.puede(u, "registros.ver"))
        self.assertTrue(permisos.puede(u, "registros", "editar"))
        self.assertFalse(permisos.puede(u, "registros.administrar"))
        self.assertFalse(permisos.puede(u, "reportes.ver"))
        self.assertEqual(permisos.nivel_de(u, "registros"), "editar")
        self.assertEqual(permisos.nivel_de(u, "reportes"), "ninguno")
        self.assertEqual(
            [m.clave for m in permisos.modulos_visibles(self.fresco(self.supervision))], ["registros", "reportes"]
        )

    def test_modulo_o_nivel_desconocido_es_un_error(self):
        for args in (("registro.ver",), ("registros.leer",), ("registros", "ninguno"), ("registros",)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                permisos.puede(self.captura, *args)

    def test_opciones_de_rol_empiezan_vacias(self):
        # cimejal GRUPO_CHOICES: el select empieza en «Elige un grupo»; antes caía en Dirección sin tocarlo.
        opciones = permisos.opciones_de_rol()
        self.assertEqual(opciones[0], ("", "Elige un rol"))
        self.assertEqual([clave for clave, _ in opciones[1:]], ["captura", "consulta", "supervision", "admin"])


class ConsultasTests(Base):
    """cimejal `_cargar`: `puede` pasaba por has_perm (rol en una consulta, permisos en otras dos) en cada página."""

    def test_una_consulta_por_peticion(self):
        u = self.fresco(self.consulta)
        with self.assertNumQueries(1):
            self.assertTrue(permisos.puede(u, "registros.ver"))
            self.assertFalse(permisos.puede(u, "registros.editar"))
            self.assertFalse(permisos.es_admin(u))
            self.assertEqual(permisos.rol_de(u).clave, "consulta")
            self.assertEqual(permisos.nivel_de(u, "reportes"), "ver")
            self.assertEqual(len(permisos.modulos_visibles(u)), 2)

    def test_superusuario_sin_consultas(self):
        root = self.fresco(self.root)
        with self.assertNumQueries(0):
            self.assertTrue(permisos.puede(root, "ajustes.administrar"))

    def test_olvidar_vuelve_a_leer(self):
        u = self.fresco(self.consulta)
        self.assertFalse(permisos.puede(u, "ajustes.ver"))
        u.user_permissions.add(Permission.objects.get(codename="ver_ajustes"))
        self.assertFalse(permisos.puede(u, "ajustes.ver"))  # lo leído vale toda la petición
        permisos.olvidar(u)
        self.assertTrue(permisos.puede(u, "ajustes.ver"))

    def test_un_grupo_ajeno_al_rol_suma_sus_permisos_de_modulo(self):
        u = self.fresco(self.consulta)
        extra = Group.objects.create(name="Ajustes sueltos")
        extra.permissions.add(Permission.objects.get(codename="editar_ajustes"))
        u.groups.add(extra)
        u = self.fresco(u)
        self.assertEqual(permisos.nivel_de(u, "ajustes"), "editar")
        self.assertEqual(permisos.rol_de(u).clave, "consulta")


@pantallas
class RolCombinadoTests(Base):
    """cimejal CuentaConDosRoles: alguien metió a la cuenta en dos grupos de rol desde el admin."""

    def con_grupos(self, usuario, *grupos):
        usuario.groups.add(*Group.objects.filter(name__in=grupos))
        return self.fresco(usuario)

    def test_nivel_mas_bajo_por_modulo(self):
        u = self.con_grupos(self.consulta, "Captura")
        self.assertTrue(permisos.puede(u, "registros.ver"))
        self.assertFalse(permisos.puede(u, "registros.editar"))  # captura edita, consulta no
        self.assertFalse(permisos.puede(u, "reportes.ver"))  # consulta ve reportes, captura no
        self.assertEqual(permisos.nombre_rol(u), "Captura + Consulta")
        self.assertEqual([m.clave for m in permisos.modulos_visibles(u)], ["registros"])

    def test_los_permisos_de_los_grupos_de_rol_no_se_suman(self):
        # has_perm de Django suma los dos grupos; puede no.
        u = self.con_grupos(self.consulta, "Captura")
        self.assertTrue(u.has_perm("djangom_permisos.editar_registros"))
        self.assertFalse(permisos.puede(u, "registros.editar"))

    def test_un_permiso_suelto_si_cuenta(self):
        u = self.consulta
        u.user_permissions.add(Permission.objects.get(codename="editar_registros"))
        u = self.con_grupos(u, "Captura")
        self.assertTrue(permisos.puede(u, "registros.editar"))

    def test_administrador_con_otro_rol_no_es_administrador(self):
        # cimejal test_gerencia_mas_afamjal_no_es_admin_y_no_ve_cimejal.
        u = self.con_grupos(self.consulta, "Administración general")
        self.assertFalse(permisos.es_admin(u))
        self.assertFalse(permisos.puede(u, "ajustes.ver"))
        self.assertNotIn("B suelta", permisos.visibles(u, Ficha).values_list("titulo", flat=True))
        dos_admin = permisos.combinar([registro.roles["admin"], registro.roles["admin"]])
        self.assertTrue(dos_admin.todo)

    def test_el_alcance_recorre_las_partes(self):
        u = self.con_grupos(self.consulta, "Captura")
        titulos = sorted(permisos.visibles(u, Ficha).values_list("titulo", flat=True))
        self.assertEqual(titulos, ["A de consulta"])  # lo suyo (captura) y de su línea (consulta)

    def test_la_vista_niega_lo_que_un_rol_no_da(self):
        u = self.con_grupos(self.consulta, "Captura")
        self.client.force_login(u)
        r = self.client.post(f"/fichas/{self.de_consulta.pk}/editar/", {"titulo": "x"}, **AJAX)
        self.assertEqual(r.status_code, 403)

    def test_rol_de_grupos_y_combinar(self):
        self.assertIsNone(permisos.rol_de_grupos(["Boletín"]))
        self.assertIsNone(permisos.combinar([]))
        self.assertIs(permisos.rol_de_grupos(["Consulta", "Boletín"]), registro.roles["consulta"])
        # El orden es el de registro, no el de los grupos.
        self.assertEqual(permisos.rol_de_grupos(["Supervisión", "Consulta"]).clave, "consulta+supervision")
        self.assertEqual(registro.roles["consulta"].partes, (registro.roles["consulta"],))


class RolDeCuentaTests(Base):
    """cimejal `rol_de_cuenta`: la pantalla de usuarias y el responsable de un registro preguntan por cualquier
    cuenta; `rol_de` da None a una inactiva."""

    def test_inactiva_conserva_su_rol(self):
        self.assertIsNone(permisos.rol_de(self.inactivo))
        self.assertEqual(permisos.rol_de_cuenta(self.inactivo).clave, "consulta")

    def test_sin_grupo_o_superusuario_sin_grupo(self):
        self.assertIsNone(permisos.rol_de_cuenta(self.sin_rol))
        self.assertIsNone(permisos.rol_de_cuenta(self.root))

    def test_combinada(self):
        u = self.fresco(self.consulta)
        u.groups.add(Group.objects.get(name="Captura"))
        self.assertEqual(permisos.rol_de_cuenta(u).clave, "captura+consulta")

    def test_con_prefetch_no_consulta(self):
        cuentas = list(User.objects.filter(username__in=["cap", "con", "ido"]).prefetch_related("groups"))
        with self.assertNumQueries(0):
            self.assertEqual(
                sorted(permisos.rol_de_cuenta(c).clave for c in cuentas), ["captura", "consulta", "consulta"]
            )


# --- Filas ------------------------------------------------------------------------------------------


class FilasTests(Base):
    def titulos(self, usuario, consulta=Ficha):
        return sorted(permisos.visibles(usuario, consulta).values_list("titulo", flat=True))

    def test_solo_lo_mio(self):
        self.assertEqual(self.titulos(self.captura), ["A de captura"])

    def test_solo_mis_lineas(self):
        # Creativo test_vendedor_solo_ve_clientes_de_su_linea.
        self.assertEqual(self.titulos(self.consulta), ["A de captura", "A de consulta"])

    def test_el_administrador_ve_todas_las_lineas(self):
        # Creativo test_admin_ve_todas_las_lineas: rol de administrador y superusuario.
        for u in (self.admin, self.root):
            with self.subTest(u=u.username):
                self.assertEqual(len(self.titulos(u)), 3)

    def test_visibles_respeta_el_filtro_que_trae(self):
        self.assertEqual(
            self.titulos(self.consulta, Ficha.objects.filter(responsable=self.consulta)), ["A de consulta"]
        )
        self.assertEqual(self.titulos(self.consulta, Ficha.objects), ["A de captura", "A de consulta"])

    def test_exigir_ajeno_es_404(self):
        self.assertEqual(permisos.exigir(self.consulta, self.de_captura), self.de_captura)
        with self.assertRaises(Http404):
            permisos.exigir(self.consulta, self.de_b)
        with self.assertRaises(Http404):
            permisos.exigir(self.captura, self.de_consulta)

    def test_obtener_ajeno_es_404(self):
        self.assertEqual(permisos.obtener(self.captura, Ficha, pk=self.de_captura.pk), self.de_captura)
        with self.assertRaises(Http404):
            permisos.obtener(self.captura, Ficha, pk=self.de_b.pk)

    def test_modelo_sin_alcance_lo_ve_quien_tiene_rol(self):
        self.assertEqual(permisos.visibles(self.captura, Linea).count(), 2)

    def test_alcance_de_es_publico(self):
        """T1-08, fina portal/alcance.py:18: leía el alcance importando `permisos._registro` con un `shortcut:`."""
        from djangom.permisos import alcance_de

        self.assertIs(alcance_de, permisos.alcance_de)
        self.assertIn("alcance_de", permisos.__all__)
        self.assertIsNotNone(permisos.alcance_de(Ficha))
        self.assertIsNone(permisos.alcance_de(Linea))

    def test_modulo_del_modelo(self):
        """T1-01, coebsa 01e8e2f: el módulo que administra un modelo, para quien cuelga algo de sus filas."""
        self.temporal()
        self.assertIsNone(permisos.modulo_del_modelo(Ficha))
        permisos.registrar_modulo("registros", "Registros", url="fichas", modelos=[Ficha, "App_Prueba.Linea"])
        self.assertEqual(permisos.modulo_del_modelo(Ficha), "registros")
        self.assertEqual(permisos.modulo_del_modelo(self.de_b), "registros")
        self.assertEqual(permisos.modulo_del_modelo("app_prueba.linea"), "registros")


# --- Vistas -----------------------------------------------------------------------------------------


@pantallas
class VistasTests(Base):
    def test_lista_solo_con_lo_visible(self):
        self.client.force_login(self.consulta)
        r = self.client.get("/fichas/")
        self.assertContains(r, "A de captura")
        self.assertNotContains(r, "B suelta")

    def test_registro_ajeno_es_404_no_403(self):
        # Creativo: otra línea responde 404 para no confirmar que existe.
        self.client.force_login(self.consulta)
        self.assertEqual(self.client.get(f"/fichas/{self.de_captura.pk}/").status_code, 200)
        self.assertEqual(self.client.get(f"/fichas/{self.de_b.pk}/").status_code, 404)
        self.assertEqual(self.client.get("/fichas/999999/").status_code, 404)

    def test_post_sobre_ajeno_es_404_y_no_cambia(self):
        # Creativo test_pedido_de_otra_linea_no_se_mueve.
        self.client.force_login(self.captura)
        r = self.client.post(f"/fichas/{self.de_consulta.pk}/editar/", {"titulo": "cambiada"})
        self.assertEqual(r.status_code, 404)
        self.de_consulta.refresh_from_db()
        self.assertEqual(self.de_consulta.titulo, "A de consulta")
        r = self.client.post(f"/fichas/{self.de_captura.pk}/editar/", {"titulo": "cambiada"})
        self.assertRedirects(r, "/fichas/", fetch_redirect_response=False)

    def test_sin_nivel_403_con_la_pagina_de_error(self):
        # cimejal test_prospeccion_recibe_403_amable (vista de clase con el mixin).
        self.client.force_login(self.captura)
        r = self.client.get("/reportes/")
        self.assertEqual(r.status_code, 403)
        self.assertTemplateUsed(r, "403.html")

    def test_post_sin_nivel_no_cambia_nada(self):
        # cimejal test_prospeccion_no_puede_cambiar_nada: consulta ve la ficha de su línea, pero no la edita.
        self.client.force_login(self.consulta)
        r = self.client.post(f"/fichas/{self.de_consulta.pk}/editar/", {"titulo": "cambiada"})
        self.assertEqual(r.status_code, 403)
        self.de_consulta.refresh_from_db()
        self.assertEqual(self.de_consulta.titulo, "A de consulta")

    def test_fetch_y_htmx_reciben_json_403(self):
        # cimejal solo_direccion: «403 amable (o JSON)»; htmx lo lee en htmx:responseError como el 400 de responder.
        self.client.force_login(self.consulta)
        for cabeceras in (AJAX, HTMX):
            with self.subTest(cabeceras=cabeceras):
                r = self.client.post(f"/fichas/{self.de_consulta.pk}/editar/", {"titulo": "x"}, **cabeceras)
                self.assertEqual(r.status_code, 403)
                self.assertEqual(r["Content-Type"], "application/json")
                self.assertFalse(json.loads(r.content)["ok"])
                self.assertIn("No tienes permiso", json.loads(r.content)["error"])
                self.assertNotIn("X-CRM-Error", r)  # esa cabecera es del CSRF vencido

    @override_settings(DJANGOM={"PERMISOS_MENSAJE": "Esa sección no está en tu rol."})
    def test_el_mensaje_se_configura(self):
        self.client.force_login(self.captura)
        self.assertEqual(
            json.loads(self.client.get("/reportes/", **AJAX).content)["error"], "Esa sección no está en tu rol."
        )

    def test_sin_sesion(self):
        """La misma respuesta que SesionRequeridaMiddleware (djangom.web.middleware.respuesta_sin_sesion): antes
        `permisos` tenía su copia y mandaba al login sin next en fetch y htmx."""
        self.assertRedirects(self.client.get("/fichas/"), "/entrar/?next=/fichas/", fetch_redirect_response=False)
        r = self.client.get("/fichas/", **AJAX)
        self.assertEqual((r.status_code, json.loads(r.content)["login"]), (401, "/entrar/?next=/fichas/"))
        self.assertEqual(r["X-CRM-Sesion"], "vencida")
        r = self.client.get("/fichas/", **HTMX)
        self.assertEqual((r.status_code, r["HX-Redirect"]), (204, "/entrar/?next=/fichas/"))

    def test_superusuario_y_administrador_entran_a_todo(self):
        for u in (self.root, self.admin):
            with self.subTest(u=u.username):
                self.client.force_login(u)
                self.assertEqual(self.client.get("/reportes/").status_code, 200)
                self.assertContains(self.client.get("/fichas/"), "B suelta")

    def test_un_nivel_mal_escrito_falla_al_decorar(self):
        with self.assertRaises(ImproperlyConfigured):
            permisos.requiere("registros.leer")
        with self.assertRaises(ImproperlyConfigured):
            permisos.requiere("registros.ver", editar="registros.cambiar")

    def test_editar_pide_otro_nivel_a_lo_que_no_es_lectura(self):
        # cimejal test_contabilidad_solo_lee: Contabilidad abre la ficha con «ver» y su POST es 403 sin cambiar nada.
        for ruta in ("mixta", "mixta-clase"):
            with self.subTest(ruta=ruta):
                url = f"/fichas/{self.de_consulta.pk}/{ruta}/"
                self.client.force_login(self.consulta)
                self.assertEqual(self.client.get(url).status_code, 200)
                self.assertEqual(self.client.head(url).status_code, 200)
                for metodo in ("post", "put", "delete", "options"):
                    self.assertEqual(getattr(self.client, metodo)(url, **AJAX).status_code, 403, metodo)
                self.de_consulta.refresh_from_db()
                self.assertEqual(self.de_consulta.titulo, "A de consulta")
        self.client.force_login(self.supervision)
        r = self.client.post(f"/fichas/{self.de_consulta.pk}/mixta/", {"titulo": "cambiada"})
        self.assertEqual(r.status_code, 200)
        self.de_consulta.refresh_from_db()
        self.assertEqual(self.de_consulta.titulo, "cambiada")

    def test_el_modulo_trae_su_403_igual_en_pagina_y_json(self):
        # cimejal: Configuración pintaba su página («solo para Gerencia») y a fetch le respondía el texto genérico.
        self.temporal()
        permisos.registrar_modulo(
            "ajustes",
            "Ajustes",
            mensaje_sin_permiso="Solo supervisión cambia los ajustes.",
            plantilla_sin_permiso="pruebas/ajustes_403.html",
        )
        self.client.force_login(self.consulta)
        r = self.client.get("/ajustes/")
        self.assertEqual(r.status_code, 403)
        self.assertTemplateUsed(r, "pruebas/ajustes_403.html")
        self.assertContains(
            r, '<p class="mensaje">Solo supervisión cambia los ajustes.</p>', status_code=403, html=True
        )
        for cabeceras in (AJAX, HTMX):
            r = self.client.get("/ajustes/", **cabeceras)
            self.assertEqual(json.loads(r.content)["error"], "Solo supervisión cambia los ajustes.")
        # Otro módulo sigue con el 403 de siempre.
        self.client.force_login(self.captura)
        self.assertTemplateUsed(self.client.get("/reportes/"), "403.html")


# --- Plantillas -------------------------------------------------------------------------------------


@pantallas
class PlantillasTests(Base):
    def test_filtro_puede(self):
        self.client.force_login(self.captura)
        r = self.client.get("/pagina/")
        self.assertContains(r, "<button>Editar</button>")
        self.assertNotContains(r, "Ver reportes")
        self.client.force_login(self.consulta)
        r = self.client.get("/pagina/")
        self.assertNotContains(r, "<button>Editar</button>")
        self.assertContains(r, "Ver reportes")

    def test_el_menu_trae_solo_los_modulos_que_abre(self):
        # Creativo test_recepcion_sin_analitica_ni_facturacion: el menú no lleva a lo que daría 403.
        self.client.force_login(self.captura)
        r = self.client.get("/pagina/")
        self.assertContains(r, '<a href="/fichas/" data-nivel="editar">Registros</a>', html=True)
        self.assertNotContains(r, 'href="/reportes/"')
        self.assertContains(r, '<p class="rol">Captura</p>', html=True)
        self.client.force_login(self.supervision)
        r = self.client.get("/pagina/")
        self.assertContains(r, '<a href="/reportes/" data-nivel="editar">Reportes</a>', html=True)
        self.assertNotContains(r, "Ajustes")

    def test_el_menu_no_consulta_hasta_pintarse(self):
        # Creativo ConteosMenu: un parcial de htmx que no trae el menú no paga sus consultas.
        request = RequestFactory().get("/")
        request.user = self.fresco(self.consulta)
        with self.assertNumQueries(0):
            menu = contexto_permisos(request)["permisos"]
        self.assertEqual([m.clave for m in menu.modulos], ["registros", "reportes"])
        with self.assertNumQueries(0):
            self.assertEqual(len(menu.modulos), 2)
            self.assertEqual(menu.rol, "Consulta")

    def test_sin_sesion_no_hay_menu(self):
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        self.assertEqual(contexto_permisos(request), {})

    def test_filtro_con_modulo_desconocido(self):
        plantilla = '{% load djangom_permisos %}{% if user|puede:"nada.ver" %}si{% else %}no{% endif %}'
        self.assertEqual(Template(plantilla).render(Context({"user": self.root})), "no")
        with override_settings(DEBUG=True), self.assertRaises(ValueError):
            Template(plantilla).render(Context({"user": self.root}))


CACHE_COMPARTIDA = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "permisos"}}


@override_settings(CACHES=CACHE_COMPARTIDA, DJANGOM={"PERMISOS_CACHE": True})
class MemoriaTests(Base):
    """Banco de carga (2026-10-31): la consulta de rol y permisos se pagaba en cada página de cada módulo, ~4 ms con un
    núcleo. Con caché compartida se lee una vez; una revocación vale al instante (cimejal crm/cache.py)."""

    def setUp(self):
        from django.core.cache import caches

        caches["default"].clear()

    def test_segunda_peticion_sin_consulta(self):
        self.assertTrue(permisos.puede(self.fresco(self.consulta), "registros.ver"))
        u = self.fresco(self.consulta)
        with self.assertNumQueries(0):
            self.assertTrue(permisos.puede(u, "registros.ver"))
            self.assertFalse(permisos.puede(u, "registros.editar"))
            self.assertEqual(permisos.rol_de(u).clave, "consulta")

    def test_cambiar_de_rol_vale_al_instante(self):
        self.assertTrue(permisos.puede(self.fresco(self.captura), "registros.editar"))
        permisos.asignar_rol(self.captura, "consulta")
        self.assertFalse(permisos.puede(self.fresco(self.captura), "registros.editar"))
        self.assertEqual(permisos.rol_de(self.fresco(self.captura)).clave, "consulta")

    def test_dar_y_quitar_un_permiso_suelto_vale_al_instante(self):
        """El rol sale del código; lo que sí vive en la base son los permisos que el admin da a una cuenta."""
        permiso = Permission.objects.get(content_type__app_label="djangom_permisos", codename="ver_reportes")
        self.assertFalse(permisos.puede(self.fresco(self.sin_rol), "reportes.ver"))
        self.sin_rol.user_permissions.add(permiso)
        self.assertTrue(permisos.puede(self.fresco(self.sin_rol), "reportes.ver"))
        self.sin_rol.user_permissions.remove(permiso)
        self.assertFalse(permisos.puede(self.fresco(self.sin_rol), "reportes.ver"))

    def test_sacarlo_del_grupo_vale_al_instante(self):
        self.assertTrue(permisos.puede(self.fresco(self.consulta), "registros.ver"))
        self.consulta.groups.clear()
        self.assertFalse(permisos.puede(self.fresco(self.consulta), "registros.ver"))

    def test_si_la_cache_pierde_la_version_no_revive_lo_viejo(self):
        """Redis con allkeys-lru puede expulsar la versión: la nueva es aleatoria y no coincide con ninguna anterior."""
        from django.core.cache import caches

        from djangom.permisos.memoria import VERSION

        self.assertTrue(permisos.puede(self.fresco(self.captura), "registros.editar"))
        caches["default"].delete(VERSION)
        permisos.asignar_rol(self.captura, "consulta")
        caches["default"].delete(VERSION)
        self.assertFalse(permisos.puede(self.fresco(self.captura), "registros.editar"))

    def test_lo_leido_antes_del_commit_no_sobrevive_a_la_revocacion(self):
        """Consejo (2026-10-31): una petición que lee la base mientras otra revoca el rol, antes del commit, guardaba los
        permisos viejos bajo la versión nueva y valían hasta 300 s. Ahora guarda bajo la versión que vio al empezar, y el
        commit la vuelve a cambiar."""
        from djangom.permisos import memoria

        with self.captureOnCommitCallbacks(execute=True):
            permisos.asignar_rol(self.captura, "consulta")
            durante, _ = memoria.leer(self.captura.pk)
            memoria.guardar(self.captura.pk, durante, ({"captura"}, frozenset({"editar_registros"})))
        despues, guardado = memoria.leer(self.captura.pk)
        self.assertNotEqual(durante, despues)
        self.assertIsNone(guardado)
        self.assertFalse(permisos.puede(self.fresco(self.captura), "registros.editar"))

    @override_settings(DJANGOM={})
    def test_apagada_con_cache_por_proceso(self):
        """LocMem es de cada worker: una revocación en uno no la vería otro, así que sin forzarla no se usa."""
        from djangom.permisos.memoria import encendida

        self.assertFalse(encendida())
        permisos.puede(self.fresco(self.consulta), "registros.ver")
        u = self.fresco(self.consulta)
        with self.assertNumQueries(1):
            permisos.puede(u, "registros.ver")


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "djangom_sin_tabla"}},
    DJANGOM={"PERMISOS_CACHE": True},
)
class MemoriaSinTablaTests(Base):
    def test_asignar_un_permiso_sin_la_tabla_de_la_cache_no_lanza(self):
        """Consejo 2026-10-31: en el primer migrate la tabla de la DatabaseCache aún no existe; post_migrate de
        permisos.sincronizar asigna permisos a grupos, m2m_changed llama a invalidar y cache.set lanzaba DatabaseError.
        Ahora avisa por logging y la transacción sigue sana (en Postgres, sin savepoint, quedaba abortada)."""
        grupo = Group.objects.create(name="sin-tabla")
        permiso = Permission.objects.get(content_type__app_label="djangom_permisos", codename="ver_reportes")
        with self.assertLogs("djangom.permisos.memoria", "WARNING"):
            grupo.permissions.add(permiso)
        self.assertEqual(list(grupo.permissions.all()), [permiso])
