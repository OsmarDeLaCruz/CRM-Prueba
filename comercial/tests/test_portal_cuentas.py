"""Frontera del portal: ligar una cuenta externa ya existente a un cliente (nunca una interna, nunca una ajena) y
«Mis equipos» con la base instalada de ese cliente y de ningún otro."""

from datetime import date

from django.contrib.auth import get_user_model
from django.urls import reverse
from djangom import permisos
from djangom.web.contrasena_temporal import quitar_contrasena_temporal

from comercial import servicios as s
from comercial.models import CuentaPortal
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios_equipos as se
from operacion.models import Equipo, EquipoInstalado

CORREO = "cliente.portal@demo.coebsa.mx"


class LigarCuenta(Base):
    def setUp(self):
        self.admin = self.entrar("direccion")
        self.cliente = fabrica.cliente()
        self.otro = fabrica.cliente("Cervecera del Norte")
        self.url = reverse("comercial:portal_cliente", args=[self.cliente.pk])

    def alta(self, correo=CORREO):
        return self.client.post(self.url, {"accion": "cuenta", "nombre": "Ana", "apellidos": "", "correo": correo})

    def ligar(self, correo=CORREO):
        return self.client.post(self.url, {"accion": "cuenta_ligar", "correo": correo}, follow=True)

    def test_alta_con_correo_externo_ofrece_ligar_y_no_liga_hasta_confirmar(self):
        externa = self.usuario("cliente_portal", CORREO)
        contrasena = externa.password
        r = self.alta()
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'value="cuenta_ligar"')
        self.assertFalse(CuentaPortal.objects.exists())
        r = self.ligar()
        self.assertContains(r, "quedó ligada")
        enlace = CuentaPortal.objects.get()
        self.assertEqual((enlace.usuario, enlace.cliente, enlace.activo), (externa, self.cliente, True))
        externa.refresh_from_db()
        self.assertEqual(externa.password, contrasena)
        self.assertEqual(get_user_model().objects.filter(username__iexact=CORREO).count(), 1)

    def test_el_correo_no_distingue_mayusculas_y_tambien_empata_por_email(self):
        externa = self.usuario("cliente_portal", "usuario-suelto")
        externa.email = CORREO
        externa.save()
        self.assertContains(self.alta(CORREO.upper()), 'value="cuenta_ligar"')
        self.ligar(CORREO.upper())
        self.assertEqual(CuentaPortal.objects.get().usuario, externa)
        self.assertFalse(get_user_model().objects.filter(username__iexact=CORREO).exists())

    def _sin_tocar(self, cuenta, rol_antes):
        self.assertFalse(CuentaPortal.objects.filter(usuario=cuenta).exists())
        cuenta = get_user_model().objects.get(pk=cuenta.pk)
        self.assertEqual(permisos.rol_de_cuenta(cuenta).clave if permisos.rol_de_cuenta(cuenta) else None, rol_antes)
        self.assertEqual(s.cuenta_de(cuenta), None)

    def test_cuenta_interna_ni_se_liga_ni_se_convierte(self):
        for rol in ("direccion", "administracion", "ventas", "compras", "almacen", "taller"):
            with self.subTest(rol=rol):
                correo = f"interno-{rol}@coebsa.mx"
                cuenta = self.usuario(rol, correo)
                r = self.alta(correo)
                self.assertContains(r, "interna", status_code=422)
                self.assertNotContains(r, 'value="cuenta_ligar"', status_code=422)
                self.assertContains(self.ligar(correo), "interna")
                self._sin_tocar(cuenta, rol)

    def test_superusuario_o_staff_con_rol_de_portal_no_se_ligan(self):
        for bandera in ("is_superuser", "is_staff"):
            with self.subTest(bandera=bandera):
                correo = f"{bandera}@coebsa.mx"
                cuenta = self.usuario("cliente_portal", correo)
                setattr(cuenta, bandera, True)
                cuenta.save()
                self.assertContains(self.alta(correo), "interna", status_code=422)
                self.assertContains(self.ligar(correo), "interna")
                self._sin_tocar(cuenta, "cliente_portal")

    def test_cuenta_con_dos_roles_cuenta_como_interna(self):
        cuenta = self.usuario("cliente_portal", "doble@coebsa.mx")
        cuenta.groups.add(*self.usuario("ventas", "v@coebsa.mx").groups.all())
        self.assertContains(self.ligar("doble@coebsa.mx"), "interna")
        self.assertFalse(CuentaPortal.objects.filter(usuario=cuenta).exists())

    def test_cuenta_sin_rol_no_se_liga(self):
        cuenta = self.usuario(None, "sinrol@coebsa.mx")
        self.assertContains(self.alta("sinrol@coebsa.mx"), "no tiene el rol", status_code=422)
        self.assertContains(self.ligar("sinrol@coebsa.mx"), "no tiene el rol")
        self._sin_tocar(cuenta, None)

    def test_correo_de_una_interna_en_otra_cuenta_externa_no_liga_a_ciegas(self):
        self.usuario("ventas", CORREO)
        externa = self.usuario("cliente_portal", "otra-cuenta")
        externa.email = CORREO
        externa.save()
        self.assertContains(self.alta(), "más de una cuenta", status_code=422)
        self.assertContains(self.ligar(), "más de una cuenta")
        self.assertFalse(CuentaPortal.objects.exists())

    def test_ligada_a_otro_cliente_se_rechaza_sin_moverla(self):
        externa = self.usuario("cliente_portal", CORREO)
        enlace = CuentaPortal.objects.create(usuario=externa, cliente=self.otro)
        self.assertContains(self.alta(), "ya está ligada a otro cliente", status_code=422)
        self.assertContains(self.ligar(), "ya está ligada a otro cliente")
        enlace.refresh_from_db()
        self.assertEqual(enlace.cliente, self.otro)

    def test_ligada_a_otro_cliente_aunque_desactivada_se_rechaza(self):
        externa = self.usuario("cliente_portal", CORREO)
        CuentaPortal.objects.create(usuario=externa, cliente=self.otro, activo=False)
        self.assertContains(self.ligar(), "ya está ligada a otro cliente")
        self.assertEqual(CuentaPortal.objects.get().cliente, self.otro)

    def test_ya_ligada_a_este_cliente(self):
        CuentaPortal.objects.create(usuario=self.usuario("cliente_portal", CORREO), cliente=self.cliente)
        self.assertContains(self.alta(), "ya está ligada a este cliente", status_code=422)
        self.assertEqual(CuentaPortal.objects.count(), 1)

    def test_cuenta_desactivada_no_se_reactiva_por_ligarla(self):
        externa = self.usuario("cliente_portal", CORREO)
        externa.is_active = False
        externa.save()
        self.assertContains(self.alta(), "desactivada", status_code=422)
        self.assertContains(self.ligar(), "desactivada")
        externa.refresh_from_db()
        self.assertFalse(externa.is_active)
        self.assertFalse(CuentaPortal.objects.exists())

    def test_ligar_correo_inexistente_no_crea_nada(self):
        antes = get_user_model().objects.count()
        self.assertContains(self.ligar("nadie@cliente.mx"), "No hay ninguna cuenta")
        self.assertContains(self.ligar(""), "No hay ninguna cuenta")
        self.assertEqual(get_user_model().objects.count(), antes)
        self.assertFalse(CuentaPortal.objects.exists())

    def test_correo_nuevo_sigue_dando_de_alta(self):
        r = self.alta("nueva@cliente.mx")
        self.assertTemplateUsed(r, "comercial/portal/cuenta_lista.html")
        self.assertEqual(CuentaPortal.objects.get().usuario.username, "nueva@cliente.mx")

    def test_quien_no_edita_clientes_no_puede_ligar(self):
        externa = self.usuario("cliente_portal", CORREO)
        for rol in ("compras", "taller", "cliente_portal"):
            with self.subTest(rol=rol):
                self.client.force_login(self.usuario(rol, f"{rol}-2@prueba.mx"))
                r = self.client.post(self.url, {"accion": "cuenta_ligar", "correo": CORREO})
                self.assertEqual(r.status_code, 403)
        self.assertFalse(CuentaPortal.objects.filter(usuario=externa).exists())

    def test_una_cuenta_del_portal_no_se_liga_a_si_misma_a_otro_cliente(self):
        propia = self.usuario("cliente_portal", CORREO)
        CuentaPortal.objects.create(usuario=propia, cliente=self.otro)
        self.client.force_login(propia)
        r = self.client.post(self.url, {"accion": "cuenta_ligar", "correo": CORREO})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(CuentaPortal.objects.get().cliente, self.otro)


class MisEquipos(Base):
    def setUp(self):
        self.admin = self.usuario("direccion")
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente()
        self.ajeno = fabrica.cliente("Cervecera del Norte")
        s.activar_portal(self.cliente, self.admin)
        cuenta = s.alta_cuenta_portal(self.cliente, self.admin, nombre="Ana", apellidos="", correo="ana@cliente.mx",
                                      contrasena="x-temporal-123")  # fmt: skip
        self.cuenta = cuenta.usuario
        quitar_contrasena_temporal(self.cuenta)
        self.url = reverse("portal:inicio") + "?pestana=equipos"
        self.client.force_login(self.cuenta)

    def instalado(self, cliente, serie, **extra):
        return EquipoInstalado.objects.create(cliente=cliente, marca="Goulds", modelo="3196", numero_serie=serie, **extra)

    def acta(self, cliente, serie, estado):
        acta = se.crear_acta(self.admin, razon_social=self.coe, datos={"cliente": cliente, "marca": "Baker",
                                                                       "modelo": "AB-1"}, series=[{"bomba": serie}])  # fmt: skip
        Equipo.objects.filter(pk=acta.pk).update(estado=estado, fecha_entrega=date(2026, 3, 2))
        return acta

    def test_ve_su_base_instalada_y_distingue_de_lo_entregado(self):
        self.instalado(self.cliente, "QA-SN-0001", area="Caldera")
        acta = self.acta(self.cliente, "ACTA-1", "entregado")
        r = self.client.get(self.url)
        self.assertContains(r, "QA-SN-0001")
        self.assertContains(r, "Caldera")
        # En teléfono solo se ven las celdas con data-movil: sin esto la tarjeta perdía la serie.
        self.assertContains(r, 'data-etiqueta="Serie" data-movil="meta"')
        self.assertContains(r, "Registrado")
        self.assertContains(r, "ACTA-1")
        self.assertContains(r, acta.folio)
        self.assertContains(r, "Entregado con acta")

    def test_no_ve_equipos_de_otro_cliente(self):
        self.instalado(self.ajeno, "AJENO-BASE")
        self.acta(self.ajeno, "AJENO-ACTA", "entregado")
        for consulta in ("", f"&cliente={self.ajeno.pk}", f"&cliente_id={self.ajeno.pk}"):
            with self.subTest(consulta=consulta):
                r = self.client.get(self.url + consulta)
                self.assertNotContains(r, "AJENO-BASE")
                self.assertNotContains(r, "AJENO-ACTA")
                self.assertContains(r, "Todavía no hay equipos")

    def test_sin_datos_internos(self):
        self.instalado(self.cliente, "QA-SN-0001", notas="NOTA-INTERNA-SECRETA", foto_placa="base-instalada/placas/p.png",
                       foto_equipo="base-instalada/equipos/e.png", creado_por=self.admin)  # fmt: skip
        r = self.client.get(self.url)
        self.assertContains(r, "QA-SN-0001")
        self.assertNotContains(r, "NOTA-INTERNA-SECRETA")
        self.assertNotContains(r, "base-instalada/")
        self.assertNotContains(r, self.admin.username)

    def test_acta_en_borrador_sigue_sin_verse(self):
        self.acta(self.cliente, "BORRADOR-1", "borrador")
        self.assertNotContains(self.client.get(self.url), "BORRADOR-1")

    def test_cuenta_sin_cliente_no_ve_equipos(self):
        self.instalado(self.cliente, "QA-SN-0001")
        self.client.force_login(self.usuario("cliente_portal", "suelta@cliente.mx"))
        r = self.client.get(self.url)
        self.assertNotContains(r, "QA-SN-0001")
        self.assertTemplateUsed(r, "comercial/portal/no_disponible.html")

    def test_cuenta_desactivada_del_enlace_no_ve_equipos(self):
        self.instalado(self.cliente, "QA-SN-0001")
        s.cambiar_cuenta_portal(self.cuenta.cuenta_portal, self.admin, False)
        self.assertNotContains(self.client.get(self.url), "QA-SN-0001", status_code=302)

    def test_base_instalada_sigue_cerrada_al_portal_por_sus_vistas_internas(self):
        equipo = self.instalado(self.ajeno, "AJENO-BASE")
        for url in (reverse("operacion:instalado_editar", args=[equipo.pk]),
                    reverse("catalogos:cliente_detalle", args=[self.cliente.pk]) + "?pestana=base",
                    reverse("operacion:equipos") + "?serie=AJENO"):  # fmt: skip
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_cuenta_recien_ligada_ve_solo_lo_de_su_cliente(self):
        self.instalado(self.cliente, "QA-SN-0001")
        self.instalado(self.ajeno, "AJENO-BASE")
        externa = self.usuario("cliente_portal", "cliente.portal@demo.coebsa.mx")
        self.client.force_login(self.admin)
        self.client.post(reverse("comercial:portal_cliente", args=[self.cliente.pk]),
                         {"accion": "cuenta_ligar", "correo": externa.username})  # fmt: skip
        self.client.force_login(externa)
        r = self.client.get(self.url)
        self.assertContains(r, "QA-SN-0001")
        self.assertNotContains(r, "AJENO-BASE")
