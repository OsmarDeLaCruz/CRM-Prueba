"""Decisión del 15 nov: quien tiene empresas asignadas no abre nada de otra empresa por ningún medio, tampoco con la URL
directa (documento, PDF o archivo). Dirección y Administración sin empresas asignadas siguen viendo todo."""

from django.urls import reverse

from comercial import servicios as comercial
from nucleo import ajustes
from nucleo.models import FichaUsuario
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as operacion


class OtraEmpresa(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.cdm = fabrica.razon("CDM")
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.cliente = fabrica.cliente()
        self.p = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=5)
        self.cot_cdm = self.cotizacion(self.cdm)
        self.cot_coe = self.cotizacion(self.coe)
        self.ot_cdm = self.ot(self.cdm)
        self.ot_coe = self.ot(self.coe)
        self.lev_cdm = comercial.crear_levantamiento(self.dir, razon_social=self.cdm, datos={"cliente": self.cliente})

    def cotizacion(self, razon):
        return comercial.guardar_cotizacion(None, self.dir, razon_social=razon, datos={"cliente": self.cliente},
                                            partidas=[{"producto": self.p, "cantidad": 1, "precio_unitario": 1000}])  # fmt: skip

    def ot(self, razon):
        return operacion.crear_ot(self.dir, razon_social=razon, datos={"cliente": self.cliente, "descripcion": "Ensamble"},
                                  equipos=[{"bomba": "Goulds 3196", "cantidad": 1}])  # fmt: skip

    def cuenta(self, rol, *empresas):
        cuenta = self.usuario(rol, f"{rol}-{len(empresas)}-c@prueba.mx")
        ficha, _ = FichaUsuario.objects.get_or_create(usuario=cuenta)
        ficha.razones.set(empresas)
        return cuenta

    def codigo(self, cuenta, nombre, pk):
        self.client.force_login(cuenta)
        return self.client.get(reverse(nombre, args=[pk])).status_code


class CandadoPorUrl(OtraEmpresa):
    def test_cotizacion_de_otra_empresa_da_404_en_detalle_y_pdf(self):
        cuenta = self.cuenta("administracion", self.coe)
        for nombre in ("comercial:cotizacion_detalle", "comercial:cotizacion_pdf"):
            self.assertEqual(self.codigo(cuenta, nombre, self.cot_cdm.pk), 404, nombre)
            self.assertEqual(self.codigo(cuenta, nombre, self.cot_coe.pk), 200, nombre)

    def test_orden_de_trabajo_de_otra_empresa_da_404(self):
        cuenta = self.cuenta("administracion", self.coe)
        self.assertEqual(self.codigo(cuenta, "operacion:ot_detalle", self.ot_cdm.pk), 404)
        self.assertEqual(self.codigo(cuenta, "operacion:ot_detalle", self.ot_coe.pk), 200)

    def test_levantamiento_de_otra_empresa_da_404(self):
        cuenta = self.cuenta("administracion", self.coe)
        self.assertEqual(self.codigo(cuenta, "comercial:levantamiento_detalle", self.lev_cdm.pk), 404)

    def test_el_candado_no_depende_de_la_empresa_elegida_en_el_encabezado(self):
        cuenta = self.cuenta("administracion", self.coe, self.cdm)
        self.client.force_login(cuenta)
        self.client.post(reverse("cambiar_empresa"), {"empresa": str(self.coe.pk)})
        # Con dos empresas asignadas abre las dos aunque tenga elegida una.
        self.assertEqual(self.client.get(reverse("comercial:cotizacion_detalle", args=[self.cot_cdm.pk])).status_code, 200)

    def test_una_accion_por_post_sobre_otra_empresa_tampoco_pasa(self):
        cuenta = self.cuenta("administracion", self.coe)
        self.client.force_login(cuenta)
        r = self.client.post(reverse("operacion:ot_estado", args=[self.ot_cdm.pk]), {"destino": "cancelada"})
        self.assertEqual(r.status_code, 404)

    def test_sin_empresas_asignadas_ve_las_tres(self):
        for nombre, pk in (("comercial:cotizacion_detalle", self.cot_cdm.pk), ("operacion:ot_detalle", self.ot_cdm.pk)):
            self.assertEqual(self.codigo(self.dir, nombre, pk), 200, nombre)
        admin = self.usuario("administracion", "admin-todas@prueba.mx")
        self.assertEqual(self.codigo(admin, "comercial:cotizacion_detalle", self.cot_cdm.pk), 200)


class VistaPreviaDelRol(Base):
    def test_cada_rol_trae_lo_que_da_en_la_pantalla(self):
        previa = ajustes.permisos_por_rol()
        self.assertEqual(previa["ventas"]["m"]["cotizaciones"][1], "VCE")
        self.assertEqual(previa["almacen"]["m"]["cotizaciones"][1], "")
        self.assertTrue(previa["almacen"]["b"]["recibir_compra"])
        self.assertFalse(previa["ventas"]["b"]["recibir_compra"])

    def test_la_pantalla_la_incluye_y_nada_se_guarda_al_elegir_el_rol(self):
        fabrica.razon("COE")
        direccion = self.usuario("direccion", "dir@prueba.mx")
        cuenta = self.usuario("ventas", "vende@prueba.mx")
        self.client.force_login(direccion)
        r = self.client.get(reverse("configuracion:usuario_editar", args=[cuenta.pk]))
        self.assertContains(r, 'id="permisos-por-rol"')
        self.assertContains(r, "data-co-rol-aviso")
        self.assertContains(r, 'data-co-modulo="cotizaciones"')
