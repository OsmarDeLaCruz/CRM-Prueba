"""djangom.permisos.cuentas: ajuste de permisos por cuenta sobre el rol y gestión de cuentas como servicio (T2-02).

Origen: coebsa resolvió el ajuste escribiendo `usuario._djangom_rol` y `_djangom_codigos` desde un middleware (095fe22,
`nucleo/ajustes.py`) y le siguieron siete arreglos de escaladas; cada prueba de `EscaladasTests` lleva el suyo:
6a889b4 (devolver al rol lo que un administrador quitó), 9e10415 (el módulo de usuarios solo lo cambia un
administrador; validar dentro del candado), 615b77a (no gestionar cuentas con más), ff63f90 (los ajustes sobreviven al
cambio de rol; quien guarda se revalida bajo el candado), 11dfa25 (sin reasignar si el rol no cambia) y f2306a1 (un
formulario abierto de antes no revierte un cambio de rol). cimejal reimplementó los roles en base
(`crm/permisos.py`, 711 líneas) por la misma falta.
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import caches
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings

from djangom import acciones, contexto, permisos
from djangom.auditoria import historial
from djangom.permisos import cuentas, nucleo
from djangom.permisos import registro as registro_permisos
from djangom.permisos.models import AjusteDePermisos

User = get_user_model()
CACHE_COMPARTIDA = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "cuentas"}}


class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_modulo("reportes_c", "Reportes C")
        gestor = {"usuarios": "administrar", "contactos": "editar", "reportes_c": "ver"}
        permisos.registrar_rol("gestor_c", "Gestión C", gestor)
        permisos.registrar_rol("vendedor_c", "Vendedor C", {"contactos": "editar", "reportes_c": "editar"})
        permisos.registrar_rol("captura_c", "Captura C", {"contactos": "ver"})
        permisos.registrar_rol("jefe_c", "Jefe C", {"contactos": "administrar"})
        permisos.registrar_rol("todo_c", "Todo C", todo=True)
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.gestor = cls.cuenta("gestor", "gestor_c")
        cls.gestor2 = cls.cuenta("gestor2", "gestor_c")
        cls.vendedor = cls.cuenta("vende", "vendedor_c")
        cls.captura = cls.cuenta("capt", "captura_c")
        cls.jefe = cls.cuenta("jefe", "jefe_c")
        cls.director = cls.cuenta("dire", "todo_c")
        cls.raiz = User.objects.create_superuser("raiz", "r@ejemplo.test", None)

    @classmethod
    def cuenta(cls, nombre, rol):
        u = User.objects.create_user(nombre)
        permisos.asignar_rol(u, rol)
        return u

    def fresco(self, usuario):
        return User.objects.get(pk=usuario.pk)

    def nivel(self, usuario, modulo):
        return permisos.nivel_de(self.fresco(usuario), modulo)


class AjusteEnPuedeTests(Base):
    def test_dar_y_quitar_sobre_el_rol(self):
        AjusteDePermisos.objects.create(usuario=self.vendedor, modulo="reportes_c", nivel="administrar")
        AjusteDePermisos.objects.create(usuario=self.vendedor, modulo="contactos", nivel="ninguno")
        u = self.fresco(self.vendedor)
        self.assertTrue(permisos.puede(u, "reportes_c.administrar"))
        self.assertFalse(permisos.puede(u, "contactos.ver"))
        self.assertNotIn("contactos", [m.clave for m in permisos.modulos_visibles(u)])
        self.assertEqual(permisos.rol_de(u).clave, "vendedor_c")
        self.assertEqual(permisos.rol_de(u).partes, (registro_permisos.roles["vendedor_c"],))

    def test_un_permiso_suelto_no_devuelve_lo_quitado(self):
        """coebsa 095fe22: el ajuste quita también los sueltos del admin de ese módulo."""
        self.vendedor.user_permissions.add(Permission.objects.get(codename="editar_contactos"))
        AjusteDePermisos.objects.create(usuario=self.vendedor, modulo="contactos", nivel="ver")
        self.assertEqual(self.nivel(self.vendedor, "contactos"), "ver")

    def test_una_consulta_por_peticion_con_ajustes(self):
        """El presupuesto de `puede` no cambia: rol, permisos y ajustes salen en la misma consulta."""
        AjusteDePermisos.objects.create(usuario=self.vendedor, modulo="reportes_c", nivel="administrar")
        u = self.fresco(self.vendedor)
        with self.assertNumQueries(1):
            self.assertTrue(permisos.puede(u, "reportes_c.administrar"))
            self.assertTrue(permisos.puede(u, "contactos.editar"))
            self.assertEqual(permisos.nivel_de(u, "reportes_c"), "administrar")

    def test_todo_y_superusuario_no_se_ajustan(self):
        AjusteDePermisos.objects.create(usuario=self.director, modulo="contactos", nivel="ninguno")
        self.assertTrue(permisos.puede(self.fresco(self.director), "contactos.administrar"))

    @override_settings(CACHES=CACHE_COMPARTIDA, DJANGOM={"PERMISOS_CACHE": True})
    def test_guardar_un_ajuste_invalida_la_cache(self):
        caches["default"].clear()
        self.assertTrue(permisos.puede(self.fresco(self.vendedor), "contactos.editar"))
        cuentas.guardar_ajustes(self.vendedor, {"contactos": "ver"}, por=self.raiz)
        self.assertFalse(permisos.puede(self.fresco(self.vendedor), "contactos.editar"))

    def test_rol_vigente_de_cuenta_sin_consultas_con_prefetch(self):
        AjusteDePermisos.objects.create(usuario=self.vendedor, modulo="contactos", nivel="ver")
        u = User.objects.prefetch_related("groups", "ajustes_de_permisos").get(pk=self.vendedor.pk)
        with self.assertNumQueries(0):
            self.assertEqual(nucleo.rol_vigente_de_cuenta(u).nivel("contactos"), "ver")


class EscaladasTests(Base):
    def guardar(self, cuenta, ajustes, por):
        return cuentas.guardar_ajustes(cuenta, ajustes, por=self.fresco(por))

    def test_no_da_lo_que_no_tiene(self):
        """coebsa 6a889b4: el gestor solo ve Reportes C; no puede dar más que eso."""
        with self.assertRaisesMessage(ValidationError, "más de lo que tú tienes"):
            self.guardar(self.captura, {"reportes_c": "editar"}, self.gestor)
        self.guardar(self.captura, {"reportes_c": "ver", "contactos": "ninguno"}, self.gestor)
        self.assertEqual(
            (self.nivel(self.captura, "reportes_c"), self.nivel(self.captura, "contactos")), ("ver", "ninguno")
        )

    def test_no_devuelve_al_rol_lo_que_un_administrador_quito(self):
        """coebsa 6a889b4: volver al nivel del rol también es dar; se mide contra lo vigente y lo que tiene el gestor.
        El rol de la vendedora edita Reportes C y el gestor solo lo ve: con el recorte del administrador ya la
        gestiona, pero no le devuelve lo que él no tiene."""
        self.guardar(self.vendedor, {"reportes_c": "ninguno"}, self.raiz)
        with self.assertRaisesMessage(ValidationError, "más de lo que tú tienes"):
            self.guardar(self.vendedor, {"reportes_c": None}, self.gestor)
        self.assertEqual(self.nivel(self.vendedor, "reportes_c"), "ninguno")
        self.guardar(self.vendedor, {"reportes_c": "ver"}, self.gestor)

    def test_el_modulo_de_usuarios_solo_lo_cambia_un_administrador(self):
        """coebsa 9e10415: dos gestores se devolvían entre sí lo quitado."""
        with self.assertRaisesMessage(ValidationError, "solo lo cambia un administrador"):
            self.guardar(self.gestor2, {"usuarios": "ver"}, self.gestor)
        self.guardar(self.gestor2, {"usuarios": "ver"}, self.director)
        self.assertEqual(self.nivel(self.gestor2, "usuarios"), "ver")
        # Ya con menos que el gestor, tampoco se le devuelve.
        with self.assertRaisesMessage(ValidationError, "solo lo cambia un administrador"):
            self.guardar(self.gestor2, {"usuarios": None}, self.gestor)

    def test_nadie_se_ajusta_a_si_mismo(self):
        for quien in (self.gestor, self.director):
            with self.subTest(quien.username), self.assertRaisesMessage(ValidationError, "otra persona"):
                self.guardar(quien, {"contactos": "ver"}, quien)
        with self.assertRaisesMessage(ValidationError, "otra persona"):
            cuentas.cambiar_rol(self.gestor, "vendedor_c", por=self.fresco(self.gestor))

    def test_no_gestiona_a_quien_tiene_mas(self):
        """coebsa 615b77a: quien edita usuarios sin ser administrador no toca cuentas de Dirección ni del superusuario,
        ni a una cuenta a la que un administrador le dio más que a él."""
        for cuenta in (self.vendedor, self.jefe, self.director, self.raiz):
            with self.subTest(cuenta.username), self.assertRaises(ValidationError):
                self.guardar(cuenta, {"contactos": "ver"}, self.gestor)
            with self.subTest(cuenta.username, via="rol"), self.assertRaises(ValidationError):
                cuentas.cambiar_rol(cuenta, "vendedor_c", por=self.fresco(self.gestor))
        self.guardar(self.captura, {"reportes_c": "administrar"}, self.raiz)
        with self.assertRaisesMessage(ValidationError, "más permisos que tú"):
            cuentas.cambiar_rol(self.captura, None, por=self.fresco(self.gestor))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "más permisos que tú"):
            acciones.ejecutar("permisos.desactivar", self.fresco(self.gestor), {"id": self.captura.pk}, via="web")

    def test_quien_guarda_se_revalida_bajo_el_candado(self):
        """coebsa ff63f90: el objeto del gestor trae su permiso de antes; un administrador se lo acaba de quitar."""
        gestor = self.fresco(self.gestor)
        self.assertTrue(permisos.puede(gestor, "usuarios.administrar"))
        cuentas.guardar_ajustes(self.gestor, {"usuarios": "ver"}, por=self.raiz)
        with self.assertRaisesMessage(ValidationError, "Ya no tienes permiso"):
            cuentas.guardar_ajustes(self.captura, {"contactos": "ninguno"}, por=gestor)
        with self.assertRaisesMessage(ValidationError, "Ya no tienes permiso"):
            cuentas.cambiar_rol(self.captura, None, por=gestor)

    def test_los_ajustes_sobreviven_al_cambio_de_rol(self):
        """coebsa ff63f90: cambiar el rol no borra lo que un administrador recortó."""
        self.guardar(self.vendedor, {"contactos": "ver"}, self.raiz)
        cuentas.cambiar_rol(self.vendedor, "gestor_c", por=self.fresco(self.raiz))
        self.assertEqual(self.nivel(self.vendedor, "contactos"), "ver")
        self.assertEqual(self.nivel(self.vendedor, "usuarios"), "administrar")

    def test_sin_reasignar_si_no_cambia_y_sin_pisar_un_cambio_ajeno(self):
        """coebsa 11dfa25 y f2306a1."""
        antes = historial(self.captura).count()
        cuentas.cambiar_rol(self.captura, "captura_c", por=self.fresco(self.gestor))
        self.assertEqual(historial(self.captura).count(), antes)
        cuentas.cambiar_rol(self.captura, None, por=self.fresco(self.raiz))
        with self.assertRaisesMessage(ValidationError, "mientras editabas"):
            cuentas.cambiar_rol(self.captura, "gestor_c", por=self.fresco(self.gestor), visto="captura_c")
        self.assertIsNone(permisos.rol_de(self.fresco(self.captura)))
        cuentas.cambiar_rol(self.captura, "captura_c", por=self.fresco(self.gestor), visto=None)

    def test_solo_personas(self):
        with contexto.usar(via="mcp"):
            with self.assertRaisesMessage(ValidationError, "una persona"):
                self.guardar(self.vendedor, {"contactos": "ver"}, self.raiz)
            with self.assertRaisesMessage(ValidationError, "una persona"):
                cuentas.cambiar_rol(self.vendedor, None, por=self.fresco(self.raiz))
        for nombre, datos in (("guardar_ajustes", {"ajustes": {"contactos": "ver"}}), ("asignar_rol", {"rol": None})):
            with self.subTest(nombre), self.assertRaises(acciones.FueraDeAlcance):
                acciones.ejecutar(f"permisos.{nombre}", self.raiz, {"id": self.vendedor.pk, **datos}, via="mcp")
        self.assertFalse(AjusteDePermisos.objects.exists())

    def test_cuentas_que_no_se_ajustan(self):
        sin_rol = User.objects.create_user("sinrol")
        otra_raiz = User.objects.create_superuser("raiz2", "r2@ejemplo.test", None)
        for cuenta in (self.director, sin_rol, otra_raiz):
            with self.subTest(cuenta.username), self.assertRaisesMessage(ValidationError, "se le cambia el rol"):
                self.guardar(cuenta, {"contactos": "ver"}, self.raiz)
        with self.assertRaises(ValidationError):
            self.guardar(self.vendedor, {"inventado": "ver"}, self.raiz)


class AccionesYBitacoraTests(Base):
    def test_guardar_por_accion_deja_bitacora_y_solo_guarda_diferencias(self):
        hecho = acciones.ejecutar(
            "permisos.guardar_ajustes",
            self.raiz,
            {"id": self.vendedor.pk, "ajustes": {"contactos": "ver", "reportes_c": "editar"}},
            via="web",
        )
        modulos = {m["modulo"]: m for m in hecho.salida["modulos"]}
        self.assertEqual((modulos["contactos"]["ajuste"], modulos["contactos"]["vigente"]), ("ver", "ver"))
        self.assertIsNone(modulos["reportes_c"]["ajuste"])  # igual al rol: no se guarda
        self.assertEqual(list(AjusteDePermisos.objects.values_list("modulo", flat=True)), ["contactos"])
        registro = historial(self.vendedor).first()
        self.assertEqual(registro.cambios, {"Permisos: Contactos": ["Editar", "Ver"]})
        leido = acciones.ejecutar("permisos.ajustes", self.gestor, {"id": self.vendedor.pk}, via="mcp")
        self.assertEqual({m["modulo"]: m["vigente"] for m in leido.salida["modulos"]}["contactos"], "ver")

    def test_cambio_de_rol_en_bitacora(self):
        acciones.ejecutar("permisos.asignar_rol", self.gestor, {"id": self.captura.pk, "rol": None}, via="web")
        self.assertEqual(historial(self.captura).first().cambios, {"rol": ["Captura C", ""]})


class UltimoAdministradorTests(Base):
    """Auditoría 2026-11-08: siempre queda una cuenta activa que administre usuarios. `desactivar` no tomaba el candado
    ni releía a quien la pedía: con un objeto de usuario viejo (otro gestor le quitó el rol un momento antes) dejaba al
    CRM sin nadie con «usuarios.administrar»."""

    def solo_gestores(self):
        User.objects.filter(pk__in=[self.raiz.pk, self.director.pk]).update(is_active=False)

    def test_desactivar_con_gestor_viejo_no_deja_cero(self):
        self.solo_gestores()
        viejo = self.fresco(self.gestor)
        self.assertTrue(permisos.puede(viejo, "usuarios.administrar"))  # ya leído: la petición empezó antes
        cuentas.cambiar_rol(self.gestor, "captura_c", por=self.fresco(self.gestor2))
        with self.assertRaises(acciones.ReglaDeNegocio):
            acciones.ejecutar("permisos.desactivar", viejo, {"id": self.gestor2.pk}, via="web")
        self.assertTrue(self.fresco(self.gestor2).is_active)

    def test_la_regla_rechaza_el_cambio_que_deja_cero(self):
        self.solo_gestores()
        User.objects.filter(pk=self.gestor2.pk).update(is_active=False)
        nucleo.asignar_rol(self.gestor, "captura_c")
        with self.assertRaisesMessage(ValidationError, "al menos una cuenta activa"):
            cuentas._exigir_administrador()
        nucleo.asignar_rol(self.gestor, "gestor_c")
        cuentas._exigir_administrador()

    def test_cuenta_capaz_por_rol_todo_superusuario_o_ajuste(self):
        self.solo_gestores()
        User.objects.filter(pk__in=[self.gestor.pk, self.gestor2.pk]).update(is_active=False)
        with self.assertRaises(ValidationError):
            cuentas._exigir_administrador()
        AjusteDePermisos.objects.create(usuario=self.vendedor, modulo="usuarios", nivel="administrar")
        cuentas._exigir_administrador()
        AjusteDePermisos.objects.all().delete()
        User.objects.filter(pk=self.director.pk).update(is_active=True)
        cuentas._exigir_administrador()

    def test_desactivar_al_penultimo_si_se_puede(self):
        self.solo_gestores()
        cuentas.cambiar_rol(self.gestor2, "captura_c", por=self.fresco(self.gestor))
        acciones.ejecutar("permisos.desactivar", self.fresco(self.gestor), {"id": self.gestor2.pk}, via="web")
        self.assertFalse(self.fresco(self.gestor2).is_active)
