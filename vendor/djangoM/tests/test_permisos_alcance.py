"""djangom.permisos: alcance al otro lado de un JOIN (filtro_por, visibles_por) y campos de formulario por permiso.

T2-10, cimejal b64be83 y bc513e5: la lista de Eventos contaba empresas y personas de módulos que el rol no ve, y un
rol con Eventos sin Prospección borraba eventos con asistencias de prospectos. `visibles` filtra el modelo de la
consulta; un `Count` o un filtro que cruza la relación no pasaba por el alcance del otro modelo.
"""

from decimal import Decimal

from django import forms
from django.core.exceptions import ImproperlyConfigured
from django.db.models import Count

from djangom import permisos
from tests.app_prueba.models import Cuenta, Ficha, Linea
from tests.test_permisos import Base


class FiltroPorTests(Base):
    def conteos(self, usuario):
        filtro = permisos.filtro_por(usuario, Linea, "fichas")
        qs = Linea.objects.annotate(n=Count("fichas", filter=filtro)).order_by("nombre")
        return list(qs.values_list("nombre", "n"))

    def test_el_conteo_por_join_respeta_el_alcance_del_otro_modelo(self):
        """T2-10, cimejal b64be83: Count("fichas") sin filtro contaba la ficha de la línea B, que consulta no ve."""
        sin_filtro = Linea.objects.annotate(n=Count("fichas")).order_by("nombre").values_list("nombre", "n")
        self.assertEqual(list(sin_filtro), [("Línea A", 2), ("Línea B", 1)])
        self.assertEqual(self.conteos(self.consulta), [("Línea A", 2), ("Línea B", 0)])
        self.assertEqual(self.conteos(self.captura), [("Línea A", 1), ("Línea B", 0)])

    def test_administrador_sin_filtro_y_sin_rol_nada(self):
        self.assertEqual(
            permisos.filtro_por(self.admin, Linea, "fichas"), permisos.filtro_por(self.root, Linea, "fichas")
        )
        self.assertFalse(permisos.filtro_por(self.admin, Linea, "fichas"))
        self.assertEqual(self.conteos(self.admin), [("Línea A", 2), ("Línea B", 1)])
        for u in (self.sin_rol, self.inactivo):
            with self.subTest(u=u.username):
                self.assertEqual(self.conteos(u), [("Línea A", 0), ("Línea B", 0)])

    def test_modelo_sin_alcance_no_agrega_filtro(self):
        self.assertFalse(permisos.filtro_por(self.consulta, Ficha, "linea"))
        self.assertEqual(permisos.visibles_por(self.consulta, Ficha, "linea").count(), 3)

    def test_ruta_invalida(self):
        for ruta in ("", "__", "titulo"):
            with self.subTest(ruta=ruta), self.assertRaises(ImproperlyConfigured):
                permisos.filtro_por(self.consulta, Ficha, ruta)


class VisiblesPorTests(Base):
    def test_por_relacion_a_muchos_sin_repetir_y_lo_ajeno_fuera(self):
        """T2-10, cimejal bc513e5: lo que se puede borrar o marcar desde el evento sale de lo que se ve del otro lado."""
        self.assertEqual(list(permisos.visibles_por(self.consulta, Linea, "fichas__")), [self.linea_a])
        self.assertEqual(list(permisos.visibles_por(self.captura, Linea.objects.all(), "fichas")), [self.linea_a])
        self.assertEqual(permisos.visibles_por(self.admin, Linea, "fichas").count(), 2)
        self.assertFalse(permisos.visibles_por(self.sin_rol, Linea, "fichas").exists())

    def test_llave_foranea_nula_no_restringe_y_otra_organizacion_vacia(self):
        self.temporal()
        permisos.registrar_alcance(Linea, permisos.solo_de("pk", lambda u: u.lineas_prueba.values("pk")))
        suya = Cuenta.objects.create(nombre="De A", linea=self.linea_a)
        Cuenta.objects.create(nombre="De B", linea=self.linea_b)
        suelta = Cuenta.objects.create(nombre="Sin línea")
        visibles = permisos.visibles_por(self.consulta, Cuenta, "linea")
        self.assertEqual(sorted(visibles.values_list("pk", flat=True)), sorted([suya.pk, suelta.pk]))
        self.assertFalse(
            permisos.visibles_por(self.consulta, Cuenta.objects.filter(linea=self.linea_b), "linea").exists()
        )


class CuentaForm(permisos.CamposPorPermiso, forms.ModelForm):
    campos_por_permiso = {"saldo": "reportes.editar"}

    class Meta:
        model = Cuenta
        fields = ["nombre", "saldo"]


class CamposPorPermisoTests(Base):
    """T2-11, coebsa 3610174, 9deda51, 70b16d3, 147cd4a: quien no ve costos recibía el campo escondido en la plantilla y
    un POST armado a mano lo cambiaba igual."""

    def guardar(self, usuario):
        cuenta = Cuenta.objects.create(nombre="C", saldo=Decimal("10.00"))
        form = CuentaForm({"nombre": "Nueva", "saldo": "999.00"}, instance=cuenta, usuario=usuario)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        cuenta.refresh_from_db()
        return form, cuenta

    def test_sin_permiso_quita_el_campo_y_descarta_su_post(self):
        for u in (self.captura, self.consulta, self.sin_rol, self.inactivo, None):
            with self.subTest(u=getattr(u, "username", None)):
                form, cuenta = self.guardar(u)
                self.assertNotIn("saldo", form.fields)
                self.assertNotIn("saldo", form.as_div())
                self.assertEqual(form.campos_quitados, ("saldo",))
                self.assertEqual((cuenta.nombre, cuenta.saldo), ("Nueva", Decimal("10.00")))

    def test_con_permiso_el_campo_se_guarda(self):
        for u in (self.supervision, self.admin, self.root):
            with self.subTest(u=u.username):
                form, cuenta = self.guardar(u)
                self.assertEqual(form.campos_quitados, ())
                self.assertEqual(cuenta.saldo, Decimal("999.00"))

    def test_errata_es_error(self):
        errata = type("Errata", (CuentaForm,), {"campos_por_permiso": {"sald": "reportes.editar"}})
        with self.assertRaises(ImproperlyConfigured):
            errata(usuario=self.admin)
        sin_modulo = type("SinModulo", (CuentaForm,), {"campos_por_permiso": {"saldo": "costos.ver"}})
        with self.assertRaises(ValueError):
            sin_modulo(usuario=self.admin)


class ComposicionTests(Base):
    """Auditoría de seguridad run-1, 2026-11-15 (patrón de raíz de `djangom.pagos.org-membership-bypass-de_organizacion-
    without-visibles` y `hoja.fk_relacionados_sin_alcance`): el alcance propio cortaba la composición, así que un modelo
    con regla propia y padre con regla dejaba ver hijos de padres que el usuario no ve. Ahora se intersectan."""

    def test_alcance_propio_y_heredado_se_intersectan(self):
        self.temporal()
        permisos.registrar_alcance(Linea, permisos.solo_de("pk", lambda u: u.lineas_prueba.values("pk")))
        permisos.heredar_alcance(Ficha, "linea")
        suya_ajena = Ficha.objects.create(titulo="B de captura", linea=self.linea_b, responsable=self.captura)
        visibles = permisos.visibles(self.captura, Ficha)
        self.assertEqual(list(visibles), [self.de_captura])
        self.assertNotIn(suya_ajena, visibles)
        self.assertFalse(permisos.visibles(self.captura, Ficha.objects.filter(pk=suya_ajena.pk)).exists())
        self.assertEqual(permisos.visibles(self.admin, Ficha).count(), 4)

    def test_restriccion_alcance_propio_y_heredado_se_aplican_los_tres(self):
        self.temporal()
        permisos.registrar_alcance(Linea, permisos.solo_de("pk", lambda u: u.lineas_prueba.values("pk")))
        permisos.heredar_alcance(Ficha, "linea")
        permisos.registrar_restriccion(Ficha, lambda u, qs: qs.exclude(titulo__startswith="A de"))
        Ficha.objects.create(titulo="B de captura", linea=self.linea_b, responsable=self.captura)
        otra = Ficha.objects.create(titulo="Otra de captura", linea=self.linea_a, responsable=self.captura)
        self.assertEqual(list(permisos.visibles(self.captura, Ficha)), [otra])
