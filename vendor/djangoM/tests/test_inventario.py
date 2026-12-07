"""djangom.inventario: el libro de movimientos, el costo promedio, las reservas, el conteo físico y el recálculo.

Módulo en incubación, sin hallazgos de origen: los casos dorados del costo promedio están calculados a mano en cada
prueba. La regla que se prueba en todas viene de los POS de Hatch: un movimiento no se edita ni se borra; una
corrección es un reverso, y el saldo materializado siempre cuadra con el libro (`recalcular_existencias`).
Las pantallas están en tests/test_inventario_vistas.py; la concurrencia, en tests/test_inventario_hilos.py.
"""

from contextlib import contextmanager
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.db.models.sql.compiler import SQLCompiler
from django.test import TestCase, override_settings

from djangom.auditoria import Evento, historial
from djangom.catalogo.models import Categoria, Producto
from djangom.inventario import costo, servicios
from djangom.inventario.models import Almacen, Conteo, EstadoConteo, Existencia, Movimiento, Reserva, Tipo
from djangom.inventario.servicios import SinExistencia

D = Decimal
User = get_user_model()


def producto(codigo="P-1", **datos) -> Producto:
    datos.setdefault("nombre", f"Producto {codigo}")
    return Producto.objects.create(codigo=codigo, **datos)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_user("almacenista")
        cls.central = Almacen.objects.create(nombre="Central", clave="CEN", por_defecto=True)
        cls.tienda = Almacen.objects.create(nombre="Tienda", clave="T1")
        cls.tornillo = producto("TOR-1", costo=D("7"))

    def ex(self, prod=None, almacen=None) -> Existencia:
        return Existencia.objects.get(producto=prod or self.tornillo, almacen=almacen or self.central)

    def saldo(self, prod=None, almacen=None) -> tuple[Decimal, Decimal]:
        e = self.ex(prod, almacen)
        return e.cantidad, e.costo_promedio

    def sin_diferencias(self):
        self.assertEqual(servicios.recalcular_existencias(), [])


class ReglasDeCostoTests(TestCase):
    """Las dos reglas puras, sin base: lo que el docstring de costo.py promete."""

    def test_entrar_promedia(self):
        s = costo.entrar(costo.Saldo(D("10"), D("10")), D("5"), D("13"))
        self.assertEqual(s, costo.Saldo(D("15"), D("11.0000")))

    def test_entrar_sin_existencia_fija_el_costo(self):
        self.assertEqual(costo.entrar(costo.Saldo(), D("4"), D("9.5")).promedio, D("9.5000"))
        self.assertEqual(costo.entrar(costo.Saldo(D("-3"), D("7")), D("5"), D("10")), costo.Saldo(D("2"), D("10.0000")))

    def test_salir_al_promedio_no_lo_mueve(self):
        self.assertEqual(costo.salir(costo.Saldo(D("10"), D("11.2222")), D("4"), D("11.2222")).promedio, D("11.2222"))

    def test_salir_a_otro_costo_revalua_lo_que_queda(self):
        self.assertEqual(
            costo.salir(costo.Saldo(D("15"), D("15")), D("10"), D("10")), costo.Saldo(D("5"), D("25.0000"))
        )

    def test_salir_sin_que_quede_nada_conserva_el_promedio(self):
        self.assertEqual(costo.salir(costo.Saldo(D("2"), D("8")), D("2"), D("30")), costo.Saldo(D("0"), D("8")))

    def test_valor_negativo_deja_el_promedio_en_cero(self):
        self.assertEqual(costo.salir(costo.Saldo(D("5"), D("1")), D("1"), D("100")).promedio, D("0.0000"))

    def test_redondeo_a_cuatro_mitad_arriba(self):
        self.assertEqual(costo.redondear(D("11.22225")), D("11.2223"))


class CostoPromedioTests(Base):
    """Casos dorados del promedio ponderado móvil a través de los servicios."""

    def test_entradas_a_distintos_costos_y_salida(self):
        servicios.entrada(self.tornillo, self.central, 10, D("10"), usuario=self.usuario)
        self.assertEqual(self.saldo(), (D("10"), D("10")))
        servicios.entrada(self.tornillo, self.central, 5, D("13"))
        self.assertEqual(self.saldo(), (D("15"), D("11")))
        servicios.entrada(self.tornillo, self.central, 3, D("12.3333"))
        # (165 + 36.9999) / 18 = 11.222216…
        self.assertEqual(self.saldo(), (D("18"), D("11.2222")))
        salida = servicios.salida(self.tornillo, self.central, 4)
        self.assertEqual(salida.costo_unitario, D("11.2222"))
        self.assertEqual(salida.importe, D("44.89"))
        self.assertEqual(self.saldo(), (D("14"), D("11.2222")))
        self.sin_diferencias()

    def test_reverso_de_una_entrada_antigua(self):
        vieja = servicios.entrada(self.tornillo, self.central, 10, D("10"))
        servicios.entrada(self.tornillo, self.central, 10, D("20"))
        self.assertEqual(self.saldo(), (D("20"), D("15")))
        servicios.salida(self.tornillo, self.central, 5)
        reverso = servicios.revertir(vieja, self.usuario, "La factura era de otro proveedor")
        # Salen 10 a $10 (lo que costaron), no a $15: 15·15 − 10·10 = 125 entre 5 piezas.
        self.assertEqual(reverso.costo_unitario, D("10"))
        self.assertEqual(self.saldo(), (D("5"), D("25")))
        self.sin_diferencias()

    def test_reverso_de_una_salida_regresa_a_su_costo(self):
        servicios.entrada(self.tornillo, self.central, 10, D("10"))
        salida = servicios.salida(self.tornillo, self.central, 4)
        servicios.entrada(self.tornillo, self.central, 6, D("20"))
        self.assertEqual(self.saldo(), (D("12"), D("15")))
        servicios.revertir(salida, motivo="Se canceló la venta")
        # (12·15 + 4·10) / 16 = 13.75
        self.assertEqual(self.saldo(), (D("16"), D("13.75")))
        self.sin_diferencias()

    def test_traspaso_lleva_el_promedio_de_origen(self):
        servicios.entrada(self.tornillo, self.central, 10, D("10"))
        servicios.entrada(self.tornillo, self.tienda, 10, D("20"))
        mov = servicios.traspaso(self.tornillo, self.central, self.tienda, 5)
        self.assertEqual(mov.costo_unitario, D("10"))
        self.assertEqual(self.saldo(), (D("5"), D("10")))
        self.assertEqual(self.saldo(almacen=self.tienda), (D("15"), D("16.6667")))
        self.assertEqual(servicios.existencia(self.tornillo), D("20"))
        self.sin_diferencias()

    def test_ajuste_que_suma_sin_costo_entra_al_promedio(self):
        servicios.entrada(self.tornillo, self.central, 10, D("12"))
        mov = servicios.ajuste(self.tornillo, self.central, 2, motivo="Apareció en el pasillo")
        self.assertEqual((mov.costo_unitario, mov.destino, mov.origen), (D("12"), self.central, None))
        servicios.ajuste(self.tornillo, self.central, 3, costo="18")
        self.assertEqual(self.saldo(), (D("15"), D("13.2")))
        menos = servicios.ajuste(self.tornillo, self.central, "-5", costo="999")
        self.assertEqual((menos.cantidad, menos.origen, menos.costo_unitario), (D("5"), self.central, D("13.2")))
        self.assertEqual(self.saldo(), (D("10"), D("13.2")))

    def test_primera_salida_sin_promedio_usa_el_costo_del_catalogo(self):
        with override_settings(DJANGOM={"INVENTARIO_PERMITIR_NEGATIVO": True}):
            mov = servicios.salida(self.tornillo, self.central, 3)
        self.assertEqual(mov.costo_unitario, D("7"))
        self.assertEqual(self.saldo(), (D("-3"), D("0")))
        servicios.entrada(self.tornillo, self.central, 5, D("10"))
        self.assertEqual(self.saldo(), (D("2"), D("10")))
        self.sin_diferencias()


class SinNegativosTests(Base):
    def test_no_sale_mas_de_lo_que_hay_y_no_gasta_folio(self):
        servicios.entrada(self.tornillo, self.central, 2, D("5"))
        with self.assertRaisesMessage(SinExistencia, "hay 2 disponibles en Central y se piden 3"):
            servicios.salida(self.tornillo, self.central, 3)
        self.assertEqual(Movimiento.objects.count(), 1)
        siguiente = servicios.salida(self.tornillo, self.central, 2)
        self.assertEqual(siguiente.folio, "INV-000002")
        self.assertEqual(self.saldo(), (D("0"), D("5")))

    def test_ajuste_y_traspaso_tampoco_dejan_negativo(self):
        servicios.entrada(self.tornillo, self.central, 1, D("5"))
        with self.assertRaises(SinExistencia):
            servicios.ajuste(self.tornillo, self.central, -2)
        with self.assertRaises(SinExistencia):
            servicios.traspaso(self.tornillo, self.central, self.tienda, 2)
        self.assertEqual(Movimiento.objects.count(), 1)

    def test_permitir_negativo(self):
        with override_settings(DJANGOM={"INVENTARIO_PERMITIR_NEGATIVO": True}):
            servicios.salida(self.tornillo, None, 4)
        self.assertEqual(self.saldo(), (D("-4"), D("0")))

    def test_cantidades_invalidas(self):
        casos = [(0, "mayor que cero"), ("-1", "mayor que cero"), ("1.00001", "4 decimales"), ("abc", "no es un número"),
                 ("NaN", "no es un número"), ("1e12", "demasiado grande")]  # fmt: skip
        for valor, mensaje in casos:
            with self.subTest(valor=valor), self.assertRaisesMessage(ValidationError, mensaje):
                servicios.entrada(self.tornillo, self.central, valor, 1)
        with self.assertRaisesMessage(ValidationError, "no puede ser negativo"):
            servicios.entrada(self.tornillo, self.central, 1, "-1")
        enormes = [("1e30", "demasiado grande"), ("1" + "0" * 30, "demasiado grande"), ("1e40", "demasiado grande"),
                   ("Infinity", "no es un número"), ("-0", "mayor que cero")]  # fmt: skip
        for valor, mensaje in enormes:
            with self.subTest(valor=valor), self.assertRaisesMessage(ValidationError, mensaje):
                servicios.entrada(self.tornillo, self.central, valor, 1)
        with self.assertRaisesMessage(ValidationError, "demasiado grande"):
            servicios.entrada(self.tornillo, self.central, 1, "1e30")
        with self.assertRaisesMessage(ValidationError, "de cero"):
            servicios.ajuste(self.tornillo, self.central, 0)

    def test_producto_no_inventariable_y_almacen_inactivo(self):
        servicio = producto("SRV", tipo="servicio", inventariable=False)
        with self.assertRaisesMessage(ValidationError, "no es inventariable"):
            servicios.entrada(servicio, self.central, 1, 1)
        cerrado = Almacen.objects.create(nombre="Viejo", clave="V", activo=False)
        with self.assertRaisesMessage(ValidationError, "inactivo"):
            servicios.entrada(self.tornillo, cerrado, 1, 1)

    def test_traspaso_al_mismo_almacen(self):
        with self.assertRaisesMessage(ValidationError, "otro distinto"):
            servicios.traspaso(self.tornillo, self.central, self.central, 1)


class LibroTests(Base):
    def test_un_movimiento_no_se_edita_ni_se_borra(self):
        mov = servicios.entrada(self.tornillo, self.central, 1, 1)
        mov.motivo = "otro"
        with self.assertRaises(TypeError):
            mov.save()
        with self.assertRaises(TypeError):
            mov.delete()
        with self.assertRaises(TypeError):
            Movimiento.objects.filter(pk=mov.pk).update(motivo="x")
        with self.assertRaises(TypeError):
            Movimiento.objects.all().delete()

    def test_folio_auditoria_y_referencia(self):
        conteo_falso = Categoria.objects.create(nombre="Compra 15")  # cualquier modelo sirve de documento
        mov = servicios.entrada(self.tornillo, None, 3, D("2.5"), referencia=conteo_falso, usuario=self.usuario,
                                motivo="Compra")  # fmt: skip
        self.assertEqual(mov.folio, "INV-000001")
        self.assertEqual((mov.destino, mov.usuario, mov.referencia), (self.central, self.usuario, conteo_falso))
        self.assertEqual(mov.referencia_texto, "Compra 15")
        registro = historial(mov).get()
        self.assertEqual(
            (registro.evento, registro.nota, registro.datos["producto"]), (Evento.CREADO, "Compra", self.tornillo.pk)
        )

    def test_serie_configurada_por_el_proyecto(self):
        series = {"almacen": {"prefijo": "K", "formato": "{prefijo}{anio}-{numero}", "relleno": 3, "reinicio": "anual"}}
        with override_settings(DJANGOM={"FOLIOS_SERIES": series, "INVENTARIO_SERIE_MOVIMIENTOS": "almacen"}):
            mov = servicios.entrada(self.tornillo, self.central, 1, 1)
        self.assertRegex(mov.folio, r"^K\d{4}-001$")

    def test_reverso_deja_el_kardex_cuadrado(self):
        servicios.entrada(self.tornillo, self.central, 10, D("4"))
        salida = servicios.salida(self.tornillo, self.central, 3)
        reverso = servicios.revertir(salida, self.usuario, "Devolución")
        self.assertEqual(
            (reverso.tipo, reverso.origen, reverso.destino, reverso.revierte), (Tipo.SALIDA, None, self.central, salida)
        )
        inicial, renglones = servicios.kardex(self.tornillo, self.central)
        self.assertEqual(inicial, 0)
        self.assertEqual([(m.entra, m.sale, m.saldo) for m in renglones], [(10, 0, 10), (0, 3, 7), (3, 0, 10)])
        self.assertEqual([m.revertido for m in renglones], [False, True, False])
        self.assertEqual(renglones[-1].saldo, servicios.existencia(self.tornillo, self.central))
        self.assertIn("Revertido con", historial(salida).first().nota)
        self.sin_diferencias()

    def test_no_se_revierte_dos_veces_ni_un_reverso(self):
        entrada = servicios.entrada(self.tornillo, self.central, 5, 1)
        with self.assertRaisesMessage(ValidationError, "por qué"):
            servicios.revertir(entrada, self.usuario, "  ")
        reverso = servicios.revertir(entrada, self.usuario, "Error")
        with self.assertRaisesMessage(ValidationError, f"ya se revirtió con {reverso.folio}"):
            servicios.revertir(entrada, self.usuario, "Otra vez")
        with self.assertRaisesMessage(ValidationError, "ya es un reverso"):
            servicios.revertir(reverso, self.usuario, "Deshacer")

    def test_revertir_una_entrada_ya_vendida_no_cabe(self):
        entrada = servicios.entrada(self.tornillo, self.central, 5, 1)
        servicios.salida(self.tornillo, self.central, 4)
        with self.assertRaisesMessage(SinExistencia, "hay 1 en Central y se quieren sacar 5"):
            servicios.revertir(entrada, self.usuario, "Error")

    def test_reverso_de_traspaso(self):
        servicios.entrada(self.tornillo, self.central, 10, D("10"))
        mov = servicios.traspaso(self.tornillo, self.central, self.tienda, 4)
        servicios.revertir(mov, self.usuario, "Se quedó en Central")
        self.assertEqual(self.saldo(), (D("10"), D("10")))
        self.assertEqual(self.saldo(almacen=self.tienda)[0], D("0"))
        _, global_ = servicios.kardex(self.tornillo)
        self.assertEqual([m.saldo for m in global_], [10, 10, 10])

    def test_kardex_por_periodo_trae_el_saldo_inicial(self):
        from datetime import timedelta

        from django.utils import timezone

        servicios.entrada(self.tornillo, self.central, 10, 1)
        servicios.salida(self.tornillo, self.central, 2)
        manana = timezone.localdate() + timedelta(days=1)
        inicial, renglones = servicios.kardex(self.tornillo, self.central, desde=manana)
        self.assertEqual((inicial, renglones), (D("8"), []))
        inicial, renglones = servicios.kardex(self.tornillo, self.central, hasta=timezone.localdate())
        self.assertEqual(len(renglones), 2)


class RecalcularTests(Base):
    def test_detecta_y_corrige(self):
        servicios.entrada(self.tornillo, self.central, 10, D("3"))
        servicios.reservar(self.tornillo, self.central, 2, referencia=self.central)
        self.sin_diferencias()
        Existencia.objects.filter(pk=self.ex().pk).update(cantidad=D("99"), reservado=D("0"))
        diferencias = servicios.recalcular_existencias()
        self.assertEqual(
            {(d.campo, d.guardado, d.esperado) for d in diferencias}, {("cantidad", 99, 10), ("reservado", 0, 2)}
        )
        servicios.recalcular_existencias(corregir=True, usuario=self.usuario)
        self.assertEqual((self.ex().cantidad, self.ex().reservado), (D("10"), D("2")))
        self.assertEqual(historial(self.ex()).first().origen, "recalculo")
        self.sin_diferencias()

    def test_comando(self):
        from io import StringIO

        servicios.entrada(self.tornillo, self.central, 1, 1)
        salida = StringIO()
        call_command("recalcular_existencias", stdout=salida)
        self.assertIn("cuadra", salida.getvalue())
        Existencia.objects.filter(pk=self.ex().pk).update(cantidad=D("5"))
        salida = StringIO()
        with self.assertRaises(CommandError):
            call_command("recalcular_existencias", stdout=salida)
        self.assertIn("TOR-1 en CEN: cantidad guardado 5, el libro da 1", salida.getvalue())
        call_command("recalcular_existencias", "--corregir", stdout=StringIO())
        self.sin_diferencias()


class ReservasTests(Base):
    def setUp(self):
        servicios.entrada(self.tornillo, self.central, 10, D("5"))
        self.pedido = Categoria.objects.create(nombre="Pedido 1")
        self.otro = Categoria.objects.create(nombre="Pedido 2")

    def test_reservar_baja_lo_disponible(self):
        servicios.reservar(self.tornillo, None, 3, referencia=self.pedido, usuario=self.usuario)
        self.assertEqual(servicios.existencia(self.tornillo), D("10"))
        self.assertEqual(servicios.disponible(self.tornillo), D("7"))
        with self.assertRaisesMessage(SinExistencia, "hay 7 disponibles"):
            servicios.reservar(self.tornillo, None, 8, referencia=self.otro)

    def test_salida_ajena_no_toma_lo_apartado(self):
        servicios.reservar(self.tornillo, None, 3, referencia=self.pedido)
        with self.assertRaisesMessage(SinExistencia, "3 apartadas para otros documentos"):
            servicios.salida(self.tornillo, None, 8, referencia=self.otro)
        servicios.salida(self.tornillo, None, 7)
        self.assertEqual(servicios.disponible(self.tornillo), D("0"))

    def test_salida_del_documento_consume_su_reserva(self):
        reserva = servicios.reservar(self.tornillo, None, 3, referencia=self.pedido)
        servicios.salida(self.tornillo, None, 2, referencia=self.pedido)
        reserva.refresh_from_db()
        self.assertEqual((reserva.cantidad, reserva.activa, self.ex().reservado), (D("1"), True, D("1")))
        servicios.salida(self.tornillo, None, 5, referencia=self.pedido)  # 1 suyo + 4 libres
        reserva.refresh_from_db()
        self.assertEqual((reserva.cantidad, reserva.activa, self.ex().reservado), (D("0"), False, D("0")))
        self.assertEqual(self.ex().cantidad, D("3"))
        self.sin_diferencias()

    def test_liberar(self):
        servicios.reservar(self.tornillo, self.central, 2, referencia=self.pedido)
        servicios.reservar(self.tornillo, self.central, 1, referencia=self.pedido)
        self.assertEqual(servicios.liberar(self.pedido, usuario=self.usuario), D("3"))
        self.assertFalse(Reserva.objects.filter(activa=True).exists())
        self.assertEqual(servicios.disponible(self.tornillo), D("10"))
        self.assertEqual(servicios.liberar(self.pedido), D("0"))
        self.sin_diferencias()

    def test_reserva_exige_documento(self):
        with self.assertRaises(ValueError):
            servicios.reservar(self.tornillo, None, 1, referencia=None)


class ConteoTests(Base):
    def setUp(self):
        self.tuerca = producto("TUE-1")
        self.archivado = producto("ARC-1", activo=False)
        producto("SRV-1", tipo="servicio", inventariable=False)
        servicios.entrada(self.tornillo, self.central, 10, D("4"))
        servicios.entrada(self.tuerca, self.central, 5, D("2"))
        servicios.entrada(self.archivado, self.central, 1, D("1"))

    def test_conteo_genera_ajustes(self):
        conteo = servicios.crear_conteo(self.central, usuario=self.usuario)
        self.assertEqual(conteo.folio, "CF-0001")
        partidas = {p.producto.codigo: p for p in conteo.partidas.select_related("producto")}
        self.assertEqual(sorted(partidas), ["ARC-1", "TOR-1", "TUE-1"])
        self.assertEqual(partidas["TOR-1"].sistema, D("10"))
        servicios.capturar_conteo(conteo, {partidas["TOR-1"].pk: "8", partidas["TUE-1"].pk: "6.5"}, self.usuario)
        servicios.salida(self.tornillo, self.central, 1)  # se vende mientras se cuenta
        self.assertEqual(servicios.movidos_desde(conteo), {self.tornillo.pk})
        movimientos = servicios.aplicar_conteo(conteo, self.usuario)
        self.assertEqual([(m.producto, m.origen, m.destino, m.cantidad) for m in movimientos],
                         [(self.tornillo, self.central, None, D("2")), (self.tuerca, None, self.central, D("1.5"))])  # fmt: skip
        self.assertEqual(movimientos[0].referencia, conteo)
        self.assertEqual(self.saldo(), (D("7"), D("4")))
        self.assertEqual(self.saldo(self.tuerca), (D("6.5"), D("2")))
        self.assertEqual(self.saldo(self.archivado)[0], D("1"))  # sin contar: no se toca
        conteo.refresh_from_db()
        self.assertEqual(conteo.estado, EstadoConteo.APLICADO)
        with self.assertRaisesMessage(ValidationError, "ya está aplicado"):
            servicios.aplicar_conteo(conteo)
        self.sin_diferencias()

    def test_conteo_que_no_cabe_no_aplica_nada(self):
        conteo = servicios.crear_conteo(self.central)
        partidas = {p.producto.codigo: p for p in conteo.partidas.select_related("producto")}
        servicios.capturar_conteo(conteo, {partidas["TOR-1"].pk: "0", partidas["TUE-1"].pk: "9"})
        servicios.salida(self.tornillo, self.central, 10)
        with self.assertRaises(SinExistencia):
            servicios.aplicar_conteo(conteo)
        self.assertEqual(self.saldo(self.tuerca)[0], D("5"))
        self.assertTrue(Conteo.objects.get(pk=conteo.pk).abierto)

    def test_captura_invalida_y_cancelar(self):
        conteo = servicios.crear_conteo(self.central, categoria=None)
        partida = conteo.partidas.first()
        with self.assertRaisesMessage(ValidationError, "no puede ser negativo"):
            servicios.capturar_conteo(conteo, {partida.pk: "-1"})
        with self.assertRaisesMessage(ValidationError, "no es de este conteo"):
            servicios.capturar_conteo(conteo, {999999: "1"})
        self.assertEqual(servicios.capturar_conteo(conteo, {partida.pk: ""}), 0)
        servicios.cancelar_conteo(conteo, self.usuario, "Se repite el lunes")
        with self.assertRaisesMessage(ValidationError, "ya está cancelado"):
            servicios.capturar_conteo(conteo, {partida.pk: "1"})

    def test_conteo_por_categoria(self):
        ferreteria = Categoria.objects.create(nombre="Ferretería")
        sub = Categoria.objects.create(nombre="Tornillería", padre=ferreteria)
        Producto.objects.filter(pk=self.tornillo.pk).update(categoria=sub)
        conteo = servicios.crear_conteo(self.central, categoria=ferreteria)
        self.assertEqual(list(conteo.partidas.values_list("producto__codigo", flat=True)), ["TOR-1"])
        with self.assertRaisesMessage(ValidationError, "No hay productos"):
            servicios.crear_conteo(self.central, categoria=Categoria.objects.create(nombre="Vacía"))


@contextmanager
def candados():
    """Los SELECT … FOR UPDATE en el orden en que se piden: [(modelo, {columna: valor del filtro})]. SQLite no
    escribe el FOR UPDATE, pero la consulta lo lleva marcado; así se prueba el orden de candados sin Postgres."""
    pedidos = []
    original = SQLCompiler.execute_sql

    def espia(compilador, *args, **kwargs):
        if compilador.query.select_for_update:
            filtro = {
                hijo.lhs.target.attname: hijo.rhs
                for hijo in compilador.query.where.children
                if hasattr(hijo, "lhs") and hasattr(hijo.lhs, "target")
            }
            pedidos.append((compilador.query.model._meta.model_name, filtro))
        return original(compilador, *args, **kwargs)

    with mock.patch.object(SQLCompiler, "execute_sql", espia):
        yield pedidos


def existencias_antes_del_folio(pedidos) -> set[tuple]:
    """Las (producto_id, almacen_id) bloqueadas antes del primer consecutivo que sigue a la primera existencia: con el
    orden de candados del módulo, todas las del documento."""
    modelos = [modelo for modelo, _ in pedidos]
    folio = modelos.index("consecutivo", modelos.index("existencia"))
    return {(f["producto_id"], f["almacen_id"]) for modelo, f in pedidos[:folio] if modelo == "existencia"}


class OrdenDeCandadosTests(Base):
    """Consejo sobre la pieza: liberar bloqueaba Reserva → Existencia y _mover Existencia → Reserva, y aplicar_conteo
    recorría por código y no por producto_id. En Postgres, cada cruce es un deadlock; el orden está en el docstring."""

    def setUp(self):
        self.arandela = producto("ARA-1")  # código menor que TOR-1, pk mayor
        for prod in (self.tornillo, self.arandela):
            servicios.entrada(prod, self.central, 10, D("1"))
            servicios.entrada(prod, self.tienda, 10, D("1"))
        self.pedido = Categoria.objects.create(nombre="Pedido")

    def existencias(self, pedidos) -> list[tuple]:
        return [(f["producto_id"], f["almacen_id"]) for modelo, f in pedidos if modelo == "existencia"]

    def test_liberar_bloquea_existencias_antes_que_reservas_y_en_orden(self):
        for prod, almacen in (
            (self.arandela, self.tienda),
            (self.tornillo, self.tienda),
            (self.arandela, self.central),
        ):
            servicios.reservar(prod, almacen, 1, referencia=self.pedido)
        with candados() as pedidos:
            self.assertEqual(servicios.liberar(self.pedido), D("3"))
        modelos = [modelo for modelo, _ in pedidos]
        self.assertIn("reserva", modelos)
        self.assertNotIn("existencia", modelos[modelos.index("reserva") :], modelos)
        esperado = sorted([(self.arandela.pk, self.tienda.pk), (self.tornillo.pk, self.tienda.pk),
                           (self.arandela.pk, self.central.pk)])  # fmt: skip
        self.assertEqual(self.existencias(pedidos), esperado)
        self.assertEqual(servicios.disponible(self.arandela), D("20"))
        self.sin_diferencias()

    def test_salida_bloquea_existencia_antes_que_reserva(self):
        servicios.reservar(self.tornillo, self.central, 2, referencia=self.pedido)
        with candados() as pedidos:
            servicios.salida(self.tornillo, self.central, 1, referencia=self.pedido)
        modelos = [modelo for modelo, _ in pedidos]
        self.assertLess(modelos.index("existencia"), modelos.index("reserva"))

    def test_aplicar_conteo_bloquea_por_producto_id(self):
        conteo = servicios.crear_conteo(self.central)
        partidas = {p.producto_id: p.pk for p in conteo.partidas.all()}
        servicios.capturar_conteo(conteo, {partidas[self.tornillo.pk]: "8", partidas[self.arandela.pk]: "9"})
        with candados() as pedidos:
            movimientos = servicios.aplicar_conteo(conteo)
        self.assertEqual([m.producto for m in movimientos], [self.tornillo, self.arandela])
        self.assertEqual(
            self.existencias(pedidos)[:2], [(self.tornillo.pk, self.central.pk), (self.arandela.pk, self.central.pk)]
        )

    def test_aplicar_conteo_bloquea_todas_las_existencias_antes_que_el_folio(self):
        """Consejo final 2026-10-16, bloqueo 6: cada ajuste bloqueaba su existencia y luego el consecutivo de la serie
        «inventario», así que el conteo tenía el consecutivo mientras esperaba la existencia del siguiente producto, y
        un movimiento de ese producto (su existencia, luego el consecutivo) cerraba el ciclo: deadlock en Postgres."""
        conteo = servicios.crear_conteo(self.central)
        partidas = {p.producto_id: p.pk for p in conteo.partidas.all()}
        servicios.capturar_conteo(conteo, {partidas[self.tornillo.pk]: "8", partidas[self.arandela.pk]: "9"})
        with candados() as pedidos:
            servicios.aplicar_conteo(conteo)
        modelos = [modelo for modelo, _ in pedidos]
        antes_del_folio = self.existencias(pedidos[: modelos.index("consecutivo")])
        self.assertEqual(
            set(antes_del_folio), {(self.tornillo.pk, self.central.pk), (self.arandela.pk, self.central.pk)}
        )


class AlmacenesTests(Base):
    def test_por_defecto_unico(self):
        bodega = servicios.guardar_almacen(
            {"nombre": " Bodega  norte ", "clave": "bn 1", "por_defecto": True}, self.usuario
        )
        self.assertEqual((bodega.nombre, bodega.clave), ("Bodega norte", "BN1"))
        self.assertEqual(servicios.almacen_por_defecto(), bodega)
        self.central.refresh_from_db()
        self.assertFalse(self.central.por_defecto)
        self.assertEqual(historial(bodega).get().evento, Evento.CREADO)

    def test_no_se_desactiva_con_existencias_ni_el_por_defecto(self):
        servicios.entrada(self.tornillo, self.tienda, 1, 1)
        with self.assertRaisesMessage(ValidationError, "Tiene existencias"):
            servicios.guardar_almacen({"activo": False}, almacen=self.tienda)
        with self.assertRaisesMessage(ValidationError, "por defecto no se desactiva"):
            servicios.guardar_almacen({"activo": False}, almacen=self.central)

    def test_sin_por_defecto(self):
        Almacen.objects.filter(pk=self.central.pk).update(por_defecto=False)
        with self.assertRaisesMessage(ValidationError, "No hay almacén por defecto"):
            servicios.almacen_por_defecto()
        Almacen.objects.filter(pk=self.tienda.pk).update(activo=False)
        self.assertEqual(servicios.almacen_por_defecto(), self.central)
