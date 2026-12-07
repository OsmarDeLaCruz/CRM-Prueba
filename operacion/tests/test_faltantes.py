"""«Falta material»: el diálogo guarda qué falta, la OT espera material, avisa al vendedor y a compras (a nadie más),
compras genera la solicitud con un clic y el faltante se atiende al volver a proceso o a mano."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse

from abasto.models import SolicitudCompra
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as s
from operacion import servicios_faltantes as sf
from operacion.models import EstadoFaltante, EstadoMaterial, EstadoOT, FaltanteOT

EO = EstadoOT


class Datos(Base):
    def setUp(self):
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.vendedor = self.usuario("ventas", "vende@prueba.mx")
        self.taller = self.usuario("taller", "taller@prueba.mx")
        self.compras = self.usuario("compras", "compras@prueba.mx")
        self.coe = fabrica.razon("COE")
        self.ot = s.crear_ot(self.vendedor, razon_social=self.coe,
                             datos={"cliente": fabrica.cliente(), "descripcion": "Ensamble"})  # fmt: skip

    def url(self, nombre, *args):
        return reverse(f"operacion:{nombre}", args=[self.ot.pk, *args])

    def reportar(self, usuario=None, **extra):
        self.client.force_login(usuario or self.taller)
        datos = {"tipo": ["sello", "base", "otro", "otro"], "descripcion": ["Sello 1 3/4", "Base 3x4", "", ""],
                 "cantidad": ["2", "", "", ""], "nota": "Equipo 1", **extra}  # fmt: skip
        return self.client.post(self.url("ot_faltante"), datos)


class Servicio(Datos):
    def test_partidas_ignora_vacias_y_valida(self):
        partidas = sf.partidas_de(["sello", "otro"], ["Sello", ""], ["1,5", ""])
        self.assertEqual(partidas, [{"tipo": "sello", "descripcion": "Sello", "cantidad": Decimal("1.5")}])
        for args in ((["otro"], [""], [""]), (["x"], ["Algo"], [""]), (["otro"], ["Algo"], ["-1"]),
                     (["otro"], ["Algo"], ["abc"]), (["otro"], [""], ["3"])):  # fmt: skip
            with self.assertRaises(ValidationError):
                sf.partidas_de(*args)

    def test_reportar_pasa_a_esperando_y_anota(self):
        f = sf.reportar_faltante(self.ot, self.taller, [{"tipo": "cople", "descripcion": "Cople L-100", "cantidad": None}])
        self.ot.refresh_from_db()
        self.assertEqual((self.ot.estado, f.reportado_por, f.estado), (EO.ESPERANDO_MATERIAL, self.taller, "pendiente"))
        self.assertEqual(str(f), "Cople: Cople L-100")

    def test_no_reporta_en_ot_cancelada(self):
        s.cancelar_ot(self.ot, self.dir, "x")
        with self.assertRaises(ValidationError):
            sf.reportar_faltante(self.ot, self.taller, [{"tipo": "otro", "descripcion": "x", "cantidad": None}])

    def test_volver_a_proceso_lo_atiende(self):
        f = sf.reportar_faltante(self.ot, self.taller, [{"tipo": "otro", "descripcion": "x", "cantidad": None}])
        s.cambiar_estado_ot(self.ot, self.taller, EO.EN_PROCESO)
        f.refresh_from_db()
        self.assertEqual((f.estado, f.atendido_por), (EstadoFaltante.ATENDIDO, self.taller))

    def test_cancelar_ot_lo_atiende(self):
        f = sf.reportar_faltante(self.ot, self.taller, [{"tipo": "otro", "descripcion": "x", "cantidad": None}])
        s.cancelar_ot(self.ot, self.dir, "ya no va")
        f.refresh_from_db()
        self.assertEqual(f.estado, EstadoFaltante.ATENDIDO)


class Vistas(Datos):
    def test_dialogo_en_detalle_y_taller(self):
        self.client.force_login(self.taller)
        self.assertContains(self.client.get(self.url("ot_detalle")), f'id="ot-faltante-{self.ot.pk}"')
        self.assertContains(self.client.get(reverse("operacion:ot_taller")), f'data-dm-abrir="ot-faltante-{self.ot.pk}"')

    def test_taller_reporta_desde_el_dialogo(self):
        respuesta = self.reportar(next=reverse("operacion:ot_taller"))
        self.assertRedirects(respuesta, reverse("operacion:ot_taller"), fetch_redirect_response=False)
        f = FaltanteOT.objects.get()
        self.assertEqual([(p.tipo, p.descripcion, p.cantidad) for p in f.partidas.all()],
                         [("sello", "Sello 1 3/4", Decimal("2")), ("base", "Base 3x4", None)])  # fmt: skip
        self.assertEqual(f.nota, "Equipo 1")
        self.ot.refresh_from_db()
        self.assertEqual(self.ot.estado, EO.ESPERANDO_MATERIAL)
        detalle = self.client.get(self.url("ot_detalle"))
        self.assertContains(detalle, "Faltantes reportados")
        self.assertContains(detalle, "Falta material: Sello: Sello 1 3/4")

    def test_sin_lineas_no_guarda(self):
        self.reportar(descripcion=["", "", "", ""], cantidad=["", "", "", ""])
        self.assertFalse(FaltanteOT.objects.exists())

    def test_ventas_y_compras_no_reportan(self):
        for usuario in (self.vendedor, self.compras):
            self.assertEqual(self.reportar(usuario).status_code, 403)
        self.assertFalse(FaltanteOT.objects.exists())

    def avisos(self, usuario):
        self.client.force_login(usuario)
        return self.client.get(reverse("avisos")).content.decode()

    def test_aviso_para_vendedor_y_compras_no_para_otros(self):
        self.reportar()
        self.assertIn("Faltante de material en tus órdenes", self.avisos(self.vendedor))
        self.assertIn("Faltante de material por pedir a compras", self.avisos(self.compras))
        self.assertNotIn("Faltante", self.avisos(self.taller))
        self.assertNotIn("Faltante", self.avisos(self.usuario("ventas", "otro@prueba.mx")))
        self.assertNotIn("Faltante", self.avisos(self.usuario("almacen", "almacen@prueba.mx")))
        self.assertIn(self.url("ot_detalle") + "#faltantes", self.avisos(self.compras))

    def test_compras_genera_la_solicitud(self):
        self.reportar()
        f = FaltanteOT.objects.get()
        self.client.force_login(self.compras)
        self.assertContains(self.client.get(self.url("ot_detalle")), "Generar solicitud de compra")
        self.client.post(self.url("ot_faltante_comprar", f.pk))
        f.refresh_from_db()
        solicitud = SolicitudCompra.objects.get()
        self.assertEqual((f.solicitud, solicitud.orden_trabajo), (solicitud, self.ot))
        self.assertEqual(sorted(p.cantidad for p in solicitud.partidas.all()), [Decimal("1"), Decimal("2")])
        self.assertEqual(set(self.ot.materiales.values_list("estado", flat=True)), {EstadoMaterial.REQUIERE_COMPRA})
        self.assertNotIn("por pedir a compras", self.avisos(self.compras))
        self.assertIn("en tus órdenes", self.avisos(self.vendedor))
        self.client.force_login(self.compras)
        self.client.post(self.url("ot_faltante_comprar", f.pk))
        self.assertEqual(SolicitudCompra.objects.count(), 1)

    def test_almacen_no_genera_solicitud(self):
        self.reportar()
        f = FaltanteOT.objects.get()
        self.client.force_login(self.usuario("almacen", "almacen@prueba.mx"))
        self.assertEqual(self.client.post(self.url("ot_faltante_comprar", f.pk)).status_code, 403)

    def test_vendedor_lo_marca_atendido_y_otro_no(self):
        self.reportar()
        f = FaltanteOT.objects.get()
        self.client.force_login(self.usuario("ventas", "otro@prueba.mx"))
        # La OT de otro vendedor ni se encuentra.
        self.assertEqual(self.client.post(self.url("ot_faltante_atender", f.pk)).status_code, 404)
        self.client.force_login(self.vendedor)
        self.client.post(self.url("ot_faltante_atender", f.pk), {"resolucion": "Se cambió el sello"})
        f.refresh_from_db()
        self.assertEqual((f.estado, f.resolucion), (EstadoFaltante.ATENDIDO, "Se cambió el sello"))
        self.assertNotIn("Faltante", self.avisos(self.vendedor))

    def test_listado_filtra_ot_con_faltante(self):
        otra = s.crear_ot(self.dir, razon_social=self.coe, datos={"cliente": fabrica.cliente(), "descripcion": "Otra"})
        self.reportar()
        self.client.force_login(self.dir)
        r = self.client.get(reverse("operacion:ordenes_trabajo") + "?lista=1&faltante=1")
        self.assertContains(r, self.ot.folio)
        self.assertNotContains(r, otra.folio)
