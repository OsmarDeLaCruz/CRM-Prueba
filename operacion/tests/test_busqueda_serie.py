"""Equipos › Buscar por número de serie: actas, base instalada y OT históricas, cada resultado con su procedencia y
solo lo que el rol puede ver."""

from django.urls import reverse

from catalogos.models import OrdenTrabajoHistorica
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios_equipos as se
from operacion.models import EquipoInstalado


class BuscarPorSerie(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente()
        self.url = reverse("operacion:equipos")
        self.instalado = EquipoInstalado.objects.create(cliente=self.cliente, marca="Goulds", modelo="3196",
                                                        numero_serie="QA-SN-0001", area="Caldera", notas="NOTA-INTERNA")  # fmt: skip
        self.ot = OrdenTrabajoHistorica.objects.create(folio="5001", cliente=self.cliente, cliente_texto="Lácteos",
                                                       bomba="Goulds viejo", numero_serie="QA-SN-0002")  # fmt: skip
        self.acta = se.crear_acta(self.usuario("direccion"), razon_social=self.coe,
                                  datos={"cliente": self.cliente}, series=[{"bomba": "QA-SN-0003"}])  # fmt: skip

    def buscar(self, serie="QA-SN"):
        return self.client.get(self.url, {"serie": serie})

    def test_encuentra_en_base_instalada_con_procedencia_y_enlace_al_cliente(self):
        self.entrar("ventas")
        r = self.buscar("qa-sn-0001")
        self.assertContains(r, "Base instalada")
        self.assertContains(r, "QA-SN-0001")
        self.assertContains(r, reverse("catalogos:cliente_detalle", args=[self.cliente.pk]) + "?pestana=base")
        self.assertNotContains(r, "NOTA-INTERNA")
        self.assertNotContains(r, "No hay ningún equipo")

    def test_encuentra_en_historicos_con_procedencia_y_enlace(self):
        self.entrar("ventas")
        r = self.buscar("QA-SN-0002")
        self.assertContains(r, "OT histórica")
        self.assertContains(r, "Goulds viejo")
        self.assertContains(r, reverse("catalogos:historicos") + "?pestana=ot&amp;q=5001")
        self.assertContains(r, reverse("catalogos:cliente_detalle", args=[self.cliente.pk]) + "?pestana=historicos")

    def test_historico_sin_cliente_ligado_muestra_el_texto_original(self):
        OrdenTrabajoHistorica.objects.create(folio="5002", cliente_texto="Cliente que ya no existe", numero_serie="VIEJA-9")
        self.entrar("ventas")
        self.assertContains(self.buscar("VIEJA-9"), "Cliente que ya no existe")

    def test_junta_las_tres_fuentes_y_sigue_encontrando_actas(self):
        self.entrar("administracion")
        r = self.buscar()
        for texto in ("Acta de nacimiento", "Base instalada", "OT histórica", self.acta.folio, "QA-SN-0001", "5001"):
            self.assertContains(r, texto)
        self.assertContains(r, reverse("operacion:equipo_detalle", args=[self.acta.pk]))

    def test_sin_modulo_de_clientes_no_ve_base_instalada_ni_enlaces_al_cliente(self):
        for rol in ("taller", "compras", "almacen"):
            with self.subTest(rol=rol):
                self.entrar(rol)
                r = self.buscar()
                self.assertNotContains(r, "QA-SN-0001")
                self.assertContains(r, "QA-SN-0002")
                self.assertContains(r, self.acta.folio)
                self.assertNotContains(r, reverse("catalogos:cliente_detalle", args=[self.cliente.pk]))

    def test_sin_modulo_de_ot_no_ve_historicos(self):
        cuenta = self.entrar("ventas")
        from nucleo.models import AjustePermisos

        AjustePermisos.objects.create(usuario=cuenta, modulos={"ordenes_trabajo": ""})
        r = self.buscar()
        self.assertNotContains(r, "QA-SN-0002")
        self.assertContains(r, "QA-SN-0001")

    def test_sin_resultados_dice_donde_busco(self):
        self.entrar("ventas")
        self.assertContains(self.buscar("NO-EXISTE"), "las actas, la base instalada y las OT históricas")
        self.entrar("taller")
        r = self.buscar("NO-EXISTE")
        self.assertContains(r, "las actas y las OT históricas")
        self.assertNotContains(r, "base instalada")

    def test_cliente_del_portal_no_entra(self):
        self.entrar("cliente_portal")
        self.assertEqual(self.buscar().status_code, 403)

    def test_serie_vacia_en_historico_no_empata(self):
        OrdenTrabajoHistorica.objects.create(folio="5003", cliente_texto="SIN-SERIE-NO-SALE")
        self.entrar("ventas")
        self.assertNotContains(self.buscar("QA"), "SIN-SERIE-NO-SALE")
