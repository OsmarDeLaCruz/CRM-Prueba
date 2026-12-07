"""djangom.campos: definiciones, conversión por tipo, valores en `extra`, filtro, formulario, exportar e importar.

Sin proyecto de origen (en incubación). Las reglas que se fijan aquí: un valor JSON estable por tipo, desactivar y
retirar una opción nunca borran valores, la clave no cambia, y solo lo registrado con `extra` admite campos.
"""

from datetime import date
from decimal import Decimal
from io import BytesIO

import openpyxl
from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.test import SimpleTestCase, TestCase

from djangom import campos, permisos
from djangom.acciones import NoEncontrado, SinPermiso
from djangom.acciones.models import Ejecucion, Resultado
from djangom.auditoria.bitacora import Evento, historial
from djangom.campos import registro as registro_campos
from djangom.campos import servicios, tipos
from djangom.campos.exportacion import columnas_exportar, lector_exportar
from djangom.campos.importacion import ConCamposImportados, valores_de_fila
from djangom.campos.models import CampoPersonalizado, Tipo
from djangom.exportar import Columna, Tabla, generar_excel
from djangom.importar import Importacion
from djangom.importar import columnas as col
from djangom.permisos import registro as registro_permisos
from tests.app_prueba.models import Expediente, Nota, Persona

User = get_user_model()
DESTINO = "app_prueba.expediente"


class Base(TestCase):
    """Módulo «registros», roles sin nivel en «campos» y Expediente registrado, con «solo lo mío» por responsable."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        cls.addClassCleanup(registro_campos.olvidar, Expediente)
        permisos.registrar_modulo("registros", "Registros")
        permisos.registrar_rol("capturista", "Capturista", {"registros": "editar"})
        permisos.registrar_rol("lector", "Lector", {"registros": "ver"})
        permisos.registrar_rol("configura", "Configura", {"campos": "administrar"})
        permisos.registrar_rol("todo_de_prueba", "Todo", todo=True)
        permisos.registrar_alcance(
            Expediente, lambda usuario, qs: qs if permisos.es_admin(usuario) else qs.filter(responsable=usuario)
        )
        registro_campos.registrar(Expediente, modulo="registros")
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.admin = User.objects.create_superuser("admin", password="x")
        cls.ana = User.objects.create_user("ana", password="x", first_name="Ana", last_name="Ruiz")
        cls.beto = User.objects.create_user("beto", password="x")
        cls.lectora = User.objects.create_user("lectora", password="x")
        cls.config = User.objects.create_user("config", password="x")
        permisos.asignar_rol(cls.ana, "capturista")
        permisos.asignar_rol(cls.beto, "capturista")
        permisos.asignar_rol(cls.lectora, "lector")
        permisos.asignar_rol(cls.config, "configura")
        cls.exp = Expediente.objects.create(titulo="De Ana", responsable=cls.ana)
        cls.ajeno = Expediente.objects.create(titulo="De Beto", responsable=cls.beto)

    def campo(self, clave, tipo, **datos):
        datos.setdefault("etiqueta", clave.capitalize())
        return servicios.definir(self.admin, modelo=DESTINO, clave=clave, tipo=tipo, **datos)

    def fresco(self, objeto=None):
        return Expediente.objects.get(pk=(objeto or self.exp).pk)

    def errores_de(self, contexto):
        return contexto.exception.message_dict


class ConversionPorTipoTests(Base):
    def casos(self, campo, buenos, malos):
        for entrada, salida in buenos:
            with self.subTest(entrada=entrada):
                self.assertEqual(tipos.convertir(campo, entrada), salida)
        for entrada in malos:
            with self.subTest(entrada=entrada), self.assertRaises(ValidationError):
                tipos.convertir(campo, entrada)

    def test_texto(self):
        c = self.campo("nota", Tipo.TEXTO)
        self.casos(c, [("  hola ", "hola"), (5, "5")], [True, {"a": 1}, ["a"], "x" * (tipos.TEXTO_MAX + 1)])

    def test_numero_es_entero_exacto(self):
        c = self.campo("piezas", Tipo.NUMERO)
        self.casos(c, [(5, 5), ("-5", -5), (5.0, 5), (Decimal("7"), 7), (0, 0)],
                   [5.5, "5.5", "abc", True, [1], float("inf"), float("nan"), 2**53, str(2**53)])  # fmt: skip

    def test_decimal_es_texto_canonico(self):
        c = self.campo("monto", Tipo.DECIMAL)
        self.casos(
            c,
            [("12.50", "12.5"), (Decimal("12.5"), "12.5"), (100, "100"), ("1E+2", "100"), (0.1, "0.1"), ("-0.00", "0")],
            ["abc", True, "NaN", "Infinity", "1E+999999", "1E-999999", "1" * 29, [1]],
        )

    def test_fecha_es_iso(self):
        c = self.campo("vence", Tipo.FECHA)
        self.casos(c, [("2026-03-05", "2026-03-05"), (date(2026, 3, 5), "2026-03-05")],
                   ["05/03/2026", "2026-13-01", 20260305, True])  # fmt: skip

    def test_booleano_conserva_false(self):
        c = self.campo("urgente", Tipo.BOOLEANO, requerido=True)
        self.casos(c, [(True, True), (False, False), ("sí", True), ("no", False), (1, True), (0, False)],
                   ["quizá", 2, [True]])  # fmt: skip

    def test_opcion(self):
        c = self.campo("ramo", Tipo.OPCION, opciones=["Autos", "Vida"])
        self.casos(c, [("autos", "autos"), (" vida ", "vida")], ["casa", 1, ["autos"]])

    def test_opcion_multiple_sale_en_el_orden_de_la_definicion(self):
        c = self.campo("zonas", Tipo.OPCION_MULTIPLE, opciones=["Norte", "Sur", "Este"])
        self.casos(c, [(["este", "norte"], ["norte", "este"]), ("sur", ["sur"]), (["sur", "sur"], ["sur"])],
                   [["oeste"], [1], 5])  # fmt: skip

    def test_usuario_por_pk_y_activo(self):
        c = self.campo("gestor", Tipo.USUARIO)
        baja = User.objects.create_user("baja", password="x", is_active=False)
        self.casos(c, [(self.ana.pk, self.ana.pk), (self.ana, self.ana.pk), (str(self.ana.pk), self.ana.pk)],
                   [99999, "abc", True, baja, [1]])  # fmt: skip
        self.assertEqual(tipos.convertir(c, baja, anterior=baja.pk), baja.pk)

    def test_vacio_es_none_y_requerido_lo_rechaza(self):
        libre = self.campo("libre", Tipo.TEXTO)
        for vacio in (None, "", "  ", []):
            self.assertIsNone(tipos.convertir(libre, vacio))
        requerido = self.campo("pide", Tipo.TEXTO, requerido=True)
        with self.assertRaisesMessage(ValidationError, "obligatorio"):
            tipos.convertir(requerido, "")

    def test_a_python_y_texto(self):
        monto, vence = self.campo("monto", Tipo.DECIMAL), self.campo("vence", Tipo.FECHA)
        self.assertEqual(tipos.a_python(monto, "12.5"), Decimal("12.5"))
        self.assertEqual(tipos.a_python(vence, "2026-03-05"), date(2026, 3, 5))
        self.assertEqual(tipos.a_python(vence, "basura"), "basura")
        self.assertEqual(tipos.texto(self.campo("si", Tipo.BOOLEANO), False), "No")
        self.assertEqual(tipos.texto(vence, "2026-03-05"), "5 mar 2026")
        self.assertEqual(tipos.texto(self.campo("gestor", Tipo.USUARIO), self.ana.pk), "Ana Ruiz")


class DefinicionTests(Base):
    def test_clave_inmutable_en_el_servicio_y_en_el_modelo(self):
        c = self.campo("poliza", Tipo.TEXTO)
        with self.assertRaises(ValidationError) as ctx:
            servicios.editar(c, self.admin, clave="otra")
        self.assertIn("clave", self.errores_de(ctx))
        c.clave = "otra"
        with self.assertRaisesMessage(ValidationError, "no cambian"):
            c.save()
        self.assertTrue(CampoPersonalizado.objects.filter(clave="poliza").exists())

    def test_tipo_y_modelo_tampoco_cambian(self):
        c = self.campo("poliza", Tipo.TEXTO)
        for cambio in ({"tipo": Tipo.NUMERO}, {"modelo": "app_prueba.nota"}):
            with self.subTest(cambio), self.assertRaises(ValidationError):
                servicios.editar(c, self.admin, **cambio)
        c.tipo = Tipo.NUMERO
        with self.assertRaises(ValidationError):
            c.save()

    def test_modelo_no_registrado_rechazado(self):
        for destino in ("app_prueba.persona", "app_prueba.noexiste", "basura"):
            with self.subTest(destino), self.assertRaises(ValidationError) as ctx:
                servicios.definir(self.admin, modelo=destino, clave="x", etiqueta="X", tipo=Tipo.TEXTO)
            self.assertIn("modelo", self.errores_de(ctx))
        persona = Persona.objects.create(nombre="P")
        with self.assertRaises(ValidationError):
            servicios.escribir_valores(persona, self.admin, {"x": 1})
        with self.assertRaises(ValidationError):
            servicios.valores_de(persona)
        with self.assertRaises(ValidationError):
            servicios.filtrar(Persona.objects.all(), "x", 1)
        self.assertFalse(campos.admite(Persona))

    def test_clave_invalida_repetida_y_etiqueta_repetida(self):
        self.campo("poliza", Tipo.TEXTO)
        with self.assertRaises(ValidationError):
            self.campo("poliza", Tipo.NUMERO, etiqueta="Otra")
        with self.assertRaises(ValidationError) as ctx:
            self.campo("Con Espacio", Tipo.TEXTO)
        self.assertIn("clave", self.errores_de(ctx))
        with self.assertRaises(ValidationError) as ctx:
            self.campo("segunda", Tipo.TEXTO, etiqueta="Poliza")
        self.assertIn("etiqueta", self.errores_de(ctx))

    def test_opciones_solo_donde_van(self):
        with self.assertRaises(ValidationError):
            self.campo("a", Tipo.TEXTO, opciones=["X"])
        with self.assertRaises(ValidationError):
            self.campo("b", Tipo.OPCION)
        with self.assertRaises(ValidationError):
            self.campo("c", Tipo.OPCION, opciones=["Uno", "uno"])
        with self.assertRaises(ValidationError):
            self.campo("d", Tipo.OPCION, opciones=[{"valor": "con espacio", "etiqueta": "X"}])

    def test_orden_al_final_y_listado_ordenado(self):
        a, b = self.campo("a", Tipo.TEXTO), self.campo("b", Tipo.TEXTO)
        self.assertEqual((a.orden, b.orden), (0, 1))
        servicios.editar(a, self.admin, orden=5)
        self.assertEqual([c.clave for c in servicios.definiciones(Expediente)], ["b", "a"])

    def test_editar_y_desactivar_quedan_en_la_bitacora(self):
        c = self.campo("poliza", Tipo.TEXTO)
        servicios.editar(c, self.ana, etiqueta="Póliza")
        servicios.desactivar(c, self.ana)
        eventos = list(historial(c))
        self.assertEqual({r.evento for r in eventos}, {Evento.CREADO, Evento.CAMPO})
        self.assertTrue(any("activo" in r.cambios for r in eventos))
        self.assertTrue(any(r.cambios.get("etiqueta") == ["Poliza", "Póliza"] for r in eventos))


class ValoresTests(Base):
    def test_cada_tipo_queda_como_json_estable(self):
        self.campo("t", Tipo.TEXTO, etiqueta="T")
        self.campo("n", Tipo.NUMERO, etiqueta="N")
        self.campo("d", Tipo.DECIMAL, etiqueta="D")
        self.campo("f", Tipo.FECHA, etiqueta="F")
        self.campo("b", Tipo.BOOLEANO, etiqueta="B")
        self.campo("o", Tipo.OPCION, etiqueta="O", opciones=["Uno", "Dos"])
        self.campo("m", Tipo.OPCION_MULTIPLE, etiqueta="M", opciones=["Uno", "Dos"])
        self.campo("u", Tipo.USUARIO, etiqueta="U")
        valores = {
            "t": "hola", "n": "7", "d": Decimal("12.50"), "f": date(2026, 3, 5), "b": False, "o": "dos",
            "m": ["dos", "uno"], "u": self.beto,
        }  # fmt: skip
        servicios.escribir_valores(self.exp, self.ana, valores)
        guardado = self.fresco()
        self.assertEqual(
            guardado.extra,
            {
                "campo_t": "hola", "campo_n": 7, "campo_d": "12.5", "campo_f": "2026-03-05", "campo_b": False,
                "campo_o": "dos", "campo_m": ["uno", "dos"], "campo_u": self.beto.pk,
            },
        )  # fmt: skip
        python = servicios.valores_de(guardado)
        self.assertEqual((python["d"], python["f"], python["b"]), (Decimal("12.5"), date(2026, 3, 5), False))
        self.assertEqual(python["m"], ["uno", "dos"])

    def test_valor_invalido_por_campo_y_nada_se_guarda(self):
        self.campo("n", Tipo.NUMERO)
        self.campo("f", Tipo.FECHA)
        self.campo("t", Tipo.TEXTO)
        with self.assertRaises(ValidationError) as ctx:
            servicios.escribir_valores(self.exp, self.ana, {"n": "x", "f": "ayer", "t": "bien", "no_existe": 1})
        self.assertEqual(set(self.errores_de(ctx)), {"n", "f", "no_existe"})
        self.assertEqual(self.fresco().extra, {})

    def test_requerido_vacio_rechazado_y_parcial_no_lo_pide(self):
        self.campo("pide", Tipo.TEXTO, requerido=True)
        self.campo("otro", Tipo.TEXTO)
        servicios.escribir_valores(self.exp, self.ana, {"otro": "x"})
        with self.assertRaises(ValidationError) as ctx:
            servicios.escribir_valores(self.exp, self.ana, {"pide": ""})
        self.assertEqual(set(self.errores_de(ctx)), {"pide"})
        with self.assertRaises(ValidationError) as ctx:
            servicios.escribir_valores(self.exp, self.ana, {"otro": "y"}, completo=True)
        self.assertEqual(set(self.errores_de(ctx)), {"pide"})
        self.assertEqual(servicios.ficha(self.fresco())["faltan"], ["pide"])

    def test_vacio_quita_la_llave(self):
        self.campo("t", Tipo.TEXTO)
        servicios.escribir_valores(self.exp, self.ana, {"t": "x"})
        servicios.escribir_valores(self.exp, self.ana, {"t": ""})
        self.assertEqual(self.fresco().extra, {})

    def test_no_toca_otras_llaves_de_extra(self):
        Expediente.objects.filter(pk=self.exp.pk).update(extra={"inventario_minimo": 3})
        self.campo("t", Tipo.TEXTO)
        servicios.escribir_valores(self.fresco(), self.ana, {"t": "x"})
        self.assertEqual(self.fresco().extra, {"inventario_minimo": 3, "campo_t": "x"})

    def test_una_copia_vieja_no_pisa_lo_que_otro_escribio(self):
        self.campo("a", Tipo.TEXTO)
        self.campo("b", Tipo.TEXTO)
        vieja = self.fresco()
        servicios.escribir_valores(self.fresco(), self.ana, {"a": "1"})
        servicios.escribir_valores(vieja, self.beto, {"b": "2"})
        self.assertEqual(self.fresco().extra, {"campo_a": "1", "campo_b": "2"})

    def test_actualiza_el_auto_now_del_registro(self):
        self.campo("t", Tipo.TEXTO)
        antes = self.fresco().actualizado
        servicios.escribir_valores(self.exp, self.ana, {"t": "x"})
        self.assertGreater(self.fresco().actualizado, antes)

    def test_registro_sin_guardar(self):
        with self.assertRaises(ValueError):
            servicios.escribir_valores(Expediente(titulo="Nuevo"), self.ana, {})

    def test_desactivar_conserva_el_valor_y_rechaza_escribir(self):
        c = self.campo("t", Tipo.TEXTO)
        servicios.escribir_valores(self.exp, self.ana, {"t": "x"})
        servicios.desactivar(c, self.admin)
        guardado = self.fresco()
        self.assertEqual(guardado.extra, {"campo_t": "x"})
        self.assertEqual(servicios.valores_de(guardado), {})
        self.assertEqual(servicios.valores_de(guardado, inactivos=True), {"t": "x"})
        with self.assertRaises(ValidationError) as ctx:
            servicios.escribir_valores(guardado, self.ana, {"t": "y"})
        self.assertIn("desactivado", self.errores_de(ctx)["t"][0])
        self.assertEqual(servicios.escribir_valores(guardado, self.ana, {"t": "x"}), {})
        servicios.activar(c, self.admin)
        self.assertEqual(servicios.valores_de(self.fresco()), {"t": "x"})

    def test_opcion_retirada_con_valor_antiguo(self):
        c = self.campo("ramo", Tipo.OPCION, opciones=["Autos", "Vida"])
        servicios.escribir_valores(self.exp, self.ana, {"ramo": "autos"})
        c = servicios.editar(c, self.admin, opciones=["Vida", "Casa"])
        self.assertEqual(
            [(o["valor"], o["activa"]) for o in c.opciones], [("vida", True), ("casa", True), ("autos", False)]
        )
        guardado = self.fresco()
        self.assertEqual(guardado.extra["campo_ramo"], "autos")
        self.assertEqual(servicios.ficha(guardado)["campos"][0]["texto"], "Autos")
        self.assertEqual(servicios.escribir_valores(guardado, self.ana, {"ramo": "autos"}), {})
        with self.assertRaises(ValidationError):
            servicios.escribir_valores(self.ajeno, self.beto, {"ramo": "autos"})
        servicios.escribir_valores(guardado, self.ana, {"ramo": "vida"})
        with self.assertRaises(ValidationError):
            servicios.escribir_valores(self.fresco(), self.ana, {"ramo": "autos"})

    def test_opcion_multiple_retirada_se_conserva_junto_a_otra_nueva(self):
        c = self.campo("zonas", Tipo.OPCION_MULTIPLE, opciones=["Norte", "Sur"])
        servicios.escribir_valores(self.exp, self.ana, {"zonas": ["norte"]})
        servicios.editar(c, self.admin, opciones=["Sur"])
        servicios.escribir_valores(self.fresco(), self.ana, {"zonas": ["norte", "sur"]})
        self.assertEqual(self.fresco().extra["campo_zonas"], ["sur", "norte"])

    def test_reactivar_una_opcion_y_cambiar_su_etiqueta_sin_cambiar_su_valor(self):
        c = self.campo("ramo", Tipo.OPCION, opciones=["Autos", "Vida"])
        c = servicios.editar(c, self.admin, opciones=["Vida"])
        c = servicios.editar(c, self.admin, opciones=[{"valor": "autos", "etiqueta": "Coches"}, "Vida"])
        self.assertEqual(c.opciones[0], {"valor": "autos", "etiqueta": "Coches", "activa": True})
        self.assertEqual(tipos.convertir(c, "autos"), "autos")

    def test_la_bitacora_registra_solo_lo_que_cambio(self):
        self.campo("poliza", Tipo.TEXTO, etiqueta="Póliza")
        self.campo("monto", Tipo.DECIMAL, etiqueta="Monto")
        self.campo("gestor", Tipo.USUARIO, etiqueta="Gestor")
        servicios.escribir_valores(self.exp, self.ana, {"poliza": "A", "monto": "12.50", "gestor": self.ana.pk})
        cambios = servicios.escribir_valores(self.fresco(), self.beto, {"poliza": "B", "monto": "12.5"})
        self.assertEqual(cambios, {"poliza": ["A", "B"]})
        ultimo, primero = list(historial(self.exp))[:2]
        self.assertEqual((ultimo.evento, ultimo.usuario), (Evento.CAMPO, self.beto))
        self.assertEqual(ultimo.cambios, {"Póliza": ["A", "B"]})
        self.assertEqual(ultimo.datos["campos_personalizados"], {"poliza": {"antes": "A", "despues": "B"}})
        self.assertEqual(primero.cambios["Gestor"], ["", "Ana Ruiz"])
        self.assertEqual(primero.datos["campos_personalizados"]["monto"]["despues"], "12.5")
        self.assertEqual([(x.etiqueta, x.antes, x.despues) for x in ultimo.lineas], [("Póliza", "A", "B")])

    def test_sin_cambios_no_ensucia_la_bitacora(self):
        self.campo("t", Tipo.TEXTO)
        servicios.escribir_valores(self.exp, self.ana, {"t": "x"})
        n = len(historial(self.exp))
        self.assertEqual(servicios.escribir_valores(self.fresco(), self.ana, {"t": " x "}), {})
        self.assertEqual(len(historial(self.exp)), n)


class FiltroTests(Base):
    """Corre también con DJANGOM_PG: es la prueba de que el filtro funciona igual en SQLite y Postgres."""

    def setUp(self):
        self.otro = Expediente.objects.create(titulo="Otro")
        self.vacio = Expediente.objects.create(titulo="Vacío")

    def filtrados(self, clave, valor):
        return set(servicios.filtrar(Expediente.objects.all(), clave, valor).values_list("titulo", flat=True))

    def dos(self, clave, tipo, uno, dos, **definicion):
        self.campo(clave, tipo, **definicion)
        servicios.escribir_valores(self.exp, self.ana, {clave: uno})
        servicios.escribir_valores(self.otro, self.ana, {clave: dos})

    def test_texto_con_acentos_y_comillas(self):
        self.dos("t", Tipo.TEXTO, 'Peña "la" Ñ', "otro")
        self.assertEqual(self.filtrados("t", 'Peña "la" Ñ'), {"De Ana"})
        self.assertEqual(self.filtrados("t", "peña"), set())

    def test_numero(self):
        self.dos("n", Tipo.NUMERO, 5, 50)
        self.assertEqual(self.filtrados("n", "5"), {"De Ana"})
        self.assertEqual(self.filtrados("n", 50), {"Otro"})

    def test_cero_y_false_no_son_vacio(self):
        self.dos("n", Tipo.NUMERO, 0, 1)
        self.assertEqual(self.filtrados("n", 0), {"De Ana"})
        self.assertEqual(self.filtrados("n", None), {"De Beto", "Vacío"})

    def test_decimal_compara_por_valor_y_no_por_escritura(self):
        self.dos("d", Tipo.DECIMAL, "12.50", "125")
        self.assertEqual(self.filtrados("d", "12.5"), {"De Ana"})
        self.assertEqual(self.filtrados("d", Decimal("12.500")), {"De Ana"})

    def test_fecha(self):
        self.dos("f", Tipo.FECHA, date(2026, 3, 5), date(2026, 3, 6))
        self.assertEqual(self.filtrados("f", date(2026, 3, 5)), {"De Ana"})
        self.assertEqual(self.filtrados("f", "2026-03-06"), {"Otro"})

    def test_booleano(self):
        self.dos("b", Tipo.BOOLEANO, True, False)
        self.assertEqual(self.filtrados("b", True), {"De Ana"})
        self.assertEqual(self.filtrados("b", False), {"Otro"})
        self.assertEqual(self.filtrados("b", None), {"De Beto", "Vacío"})

    def test_opcion_incluida_la_retirada(self):
        self.dos("o", Tipo.OPCION, "uno", "dos", opciones=["Uno", "Dos"])
        c = CampoPersonalizado.objects.get(clave="o")
        servicios.editar(c, self.admin, opciones=["Dos"])
        self.assertEqual(self.filtrados("o", "uno"), {"De Ana"})

    def test_opcion_multiple_no_empata_a_medias(self):
        self.dos("m", Tipo.OPCION_MULTIPLE, ["auto", "vida"], ["autos"], opciones=["Auto", "Autos", "Vida"])
        self.assertEqual(self.filtrados("m", "auto"), {"De Ana"})
        self.assertEqual(self.filtrados("m", "autos"), {"Otro"})
        self.assertEqual(self.filtrados("m", ["auto", "vida"]), {"De Ana"})
        self.assertEqual(self.filtrados("m", ["autos", "vida"]), set())
        self.assertEqual(self.filtrados("m", None), {"De Beto", "Vacío"})

    def test_usuario(self):
        self.dos("u", Tipo.USUARIO, self.ana.pk, self.beto.pk)
        self.assertEqual(self.filtrados("u", self.ana), {"De Ana"})
        self.assertEqual(self.filtrados("u", self.beto.pk), {"Otro"})

    def test_filtra_lo_desactivado_y_encadena(self):
        c = self.campo("t", Tipo.TEXTO)
        self.campo("n", Tipo.NUMERO)
        servicios.escribir_valores(self.exp, self.ana, {"t": "x", "n": 1})
        servicios.escribir_valores(self.otro, self.ana, {"t": "x", "n": 2})
        servicios.desactivar(c, self.admin)
        consulta = servicios.filtrar(Expediente.objects.all(), "t", "x")
        self.assertEqual(servicios.filtrar(consulta, "n", 2).get(), self.otro)

    def test_clave_desconocida_y_valor_de_otro_tipo(self):
        self.campo("n", Tipo.NUMERO)
        with self.assertRaises(ValidationError):
            self.filtrados("nada", 1)
        with self.assertRaises(ValidationError):
            self.filtrados("n", "abc")


class ExpedienteForm(campos.CamposEnFormulario, forms.ModelForm):
    class Meta:
        model = Expediente
        fields = ["titulo"]


class FormularioTests(Base):
    def form(self, datos, instancia=None, usuario=None):
        return ExpedienteForm(datos, instance=instancia, usuario=usuario or self.admin)

    def test_agrega_solo_los_activos_y_guarda_con_bitacora(self):
        self.campo("poliza", Tipo.TEXTO, etiqueta="Póliza", ayuda="Del contrato", requerido=True)
        self.campo("monto", Tipo.DECIMAL)
        servicios.desactivar(self.campo("vieja", Tipo.TEXTO), self.admin)
        form = self.form({"titulo": "Nuevo", "campo_poliza": "A-1", "campo_monto": "12.50"})
        self.assertNotIn("campo_vieja", form.fields)
        self.assertEqual(form.fields["campo_poliza"].label, "Póliza")
        self.assertEqual(form.fields["campo_poliza"].help_text, "Del contrato")
        self.assertEqual([b.name for b in form.campos_personalizados], ["campo_poliza", "campo_monto"])
        self.assertTrue(form.is_valid(), form.errors)
        objeto = form.save()
        self.assertEqual(self.fresco(objeto).extra, {"campo_poliza": "A-1", "campo_monto": "12.5"})
        self.assertEqual(historial(objeto)[0].usuario, self.admin)
        ejecucion = Ejecucion.objects.get(accion=f"campos.escribir.{DESTINO}")
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("web", Resultado.OK))

    def test_el_formulario_pide_el_permiso_de_editar_el_registro(self):
        self.campo("t", Tipo.TEXTO)
        form = self.form({"titulo": "De Ana", "campo_t": "x"}, self.fresco(), self.lectora)
        self.assertTrue(form.is_valid(), form.errors)
        with self.assertRaises(SinPermiso):
            form.save()
        self.assertEqual(self.fresco().extra, {})

    def test_alta_que_quien_guarda_no_alcanza_a_ver_revierte_todo(self):
        self.campo("t", Tipo.TEXTO)
        form = self.form({"titulo": "Sin responsable", "campo_t": "x"}, usuario=self.ana)
        self.assertTrue(form.is_valid(), form.errors)
        with self.assertRaises(NoEncontrado):
            form.save()
        self.assertFalse(Expediente.objects.filter(titulo="Sin responsable").exists())

    def test_cada_tipo_por_formulario(self):
        self.campo("n", Tipo.NUMERO)
        self.campo("f", Tipo.FECHA)
        self.campo("b", Tipo.BOOLEANO)
        self.campo("o", Tipo.OPCION, opciones=["Uno"])
        self.campo("m", Tipo.OPCION_MULTIPLE, opciones=["Uno", "Dos"])
        self.campo("u", Tipo.USUARIO)
        datos = {"titulo": "T", "campo_n": "3", "campo_f": "2026-03-05", "campo_b": "false", "campo_o": "uno",
                 "campo_m": ["dos"], "campo_u": str(self.beto.pk)}  # fmt: skip
        form = self.form(datos)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            self.fresco(form.save()).extra,
            {"campo_n": 3, "campo_f": "2026-03-05", "campo_b": False, "campo_o": "uno", "campo_m": ["dos"],
             "campo_u": self.beto.pk},
        )  # fmt: skip

    def test_valor_invalido_y_requerido_marcan_su_campo(self):
        self.campo("n", Tipo.NUMERO)
        self.campo("pide", Tipo.TEXTO, requerido=True)
        self.campo("bandera", Tipo.BOOLEANO, requerido=True)
        form = self.form({"titulo": "T", "campo_n": "x", "campo_pide": "", "campo_bandera": "unknown"})
        self.assertFalse(form.is_valid())
        self.assertEqual(set(form.errors), {"campo_n", "campo_pide", "campo_bandera"})

    def test_booleano_sin_capturar_no_escribe_false(self):
        self.campo("b", Tipo.BOOLEANO)
        form = self.form({"titulo": "T", "campo_b": "unknown"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(self.fresco(form.save()).extra, {})

    def test_editar_muestra_lo_guardado_y_conserva_la_opcion_retirada(self):
        c = self.campo("ramo", Tipo.OPCION, opciones=["Autos", "Vida"])
        self.campo("vence", Tipo.FECHA)
        servicios.escribir_valores(self.exp, self.ana, {"ramo": "autos", "vence": "2026-03-05"})
        servicios.editar(c, self.admin, opciones=["Vida"])
        instancia = self.fresco()
        form = self.form({"titulo": "Cambiado", "campo_ramo": "autos", "campo_vence": "2026-03-05"}, instancia)
        self.assertEqual(form.fields["campo_vence"].initial, date(2026, 3, 5))
        self.assertIn(("autos", "Autos"), form.fields["campo_ramo"].choices)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(self.fresco(form.save()).extra["campo_ramo"], "autos")
        nuevo = self.form({"titulo": "Otro", "campo_ramo": "autos"})
        self.assertNotIn(("autos", "Autos"), nuevo.fields["campo_ramo"].choices)
        self.assertFalse(nuevo.is_valid())

    def test_commit_false_guarda_despues(self):
        self.campo("t", Tipo.TEXTO)
        form = self.form({"titulo": "T", "campo_t": "x"})
        self.assertTrue(form.is_valid())
        objeto = form.save(commit=False)
        objeto.responsable = self.beto
        objeto.save()
        form.guardar_campos()
        self.assertEqual(self.fresco(objeto).extra, {"campo_t": "x"})

    def test_modelo_no_registrado_falla_al_armar_el_formulario(self):
        class NotaForm(campos.CamposEnFormulario, forms.ModelForm):
            class Meta:
                model = Nota
                fields = ["texto"]

        with self.assertRaises(ImproperlyConfigured):
            NotaForm({}, usuario=self.admin)


class ExportarTests(Base):
    def test_columnas_y_celdas_llegan_al_excel(self):
        self.campo("piezas", Tipo.NUMERO, etiqueta="Piezas")
        self.campo("monto", Tipo.DECIMAL, etiqueta="Monto")
        self.campo("vence", Tipo.FECHA, etiqueta="Vence")
        self.campo("urgente", Tipo.BOOLEANO, etiqueta="Urgente")
        self.campo("zonas", Tipo.OPCION_MULTIPLE, etiqueta="Zonas", opciones=["Norte", "Sur"])
        self.campo("gestor", Tipo.USUARIO, etiqueta="Gestor")
        servicios.desactivar(self.campo("vieja", Tipo.TEXTO, etiqueta="Vieja"), self.admin)
        valores = {"piezas": 3, "monto": "12.5", "vence": "2026-03-05", "urgente": True, "zonas": ["norte", "sur"],
                   "gestor": self.ana.pk}  # fmt: skip
        servicios.escribir_valores(self.exp, self.ana, valores)
        columnas = columnas_exportar(Expediente)
        self.assertEqual([c.titulo for c in columnas], ["Piezas", "Monto", "Vence", "Urgente", "Zonas", "Gestor"])
        self.assertEqual([c.tipo for c in columnas][:4], ["entero", "decimal", "fecha", "texto"])
        leer = lector_exportar(Expediente)
        fila = leer(self.fresco())
        self.assertEqual(
            fila,
            {"campo_piezas": 3, "campo_monto": Decimal("12.5"), "campo_vence": date(2026, 3, 5), "campo_urgente": "Sí",
             "campo_zonas": "Norte, Sur", "campo_gestor": "Ana Ruiz"},
        )  # fmt: skip
        self.assertEqual(leer(self.ajeno)["campo_monto"], None)
        tabla = Tabla("Exp", [Columna("titulo", "Título"), *columnas], [{"titulo": "De Ana", **fila}])
        hoja = openpyxl.load_workbook(BytesIO(generar_excel(tabla))).worksheets[0]
        filas = [[c for c in f if c is not None] for f in hoja.iter_rows(values_only=True)]
        renglon = next(f for f in filas if f and f[0] == "De Ana")
        self.assertEqual(renglon[1:3], [3, 12.5])
        self.assertEqual(renglon[-2:], ["Norte, Sur", "Ana Ruiz"])

    def test_un_usuario_repetido_se_consulta_una_vez(self):
        self.campo("gestor", Tipo.USUARIO)
        servicios.escribir_valores(self.exp, self.ana, {"gestor": self.ana.pk})
        servicios.escribir_valores(self.ajeno, self.ana, {"gestor": self.ana.pk})
        objetos = [self.fresco(), self.fresco(self.ajeno)]
        leer = lector_exportar(Expediente)
        with self.assertNumQueries(1):
            nombres = [leer(o)["campo_gestor"] for o in objetos]
        self.assertEqual(nombres, ["Ana Ruiz", "Ana Ruiz"])

    def test_inactivos_a_pedido(self):
        c = self.campo("vieja", Tipo.TEXTO)
        servicios.desactivar(c, self.admin)
        self.assertEqual(columnas_exportar(Expediente), [])
        self.assertEqual([x.clave for x in columnas_exportar(Expediente, inactivos=True)], ["campo_vieja"])


class ImportarExpedientes(ConCamposImportados, Importacion):
    modelo = Expediente
    llave = "titulo"
    columnas = [col.Texto("titulo", "Título", requerida=True)]


def libro(*filas) -> bytes:
    wb = openpyxl.Workbook()
    for fila in filas:
        wb.active.append(fila)
    salida = BytesIO()
    wb.save(salida)
    return salida.getvalue()


class ImportarTests(Base):
    def importar(self, *filas, usuario=None, aplicar=True):
        return ImportarExpedientes(usuario or self.ana).importar(BytesIO(libro(*filas)), aplicar=aplicar)

    def test_alta_y_cambio_con_las_reglas_de_cada_tipo(self):
        self.campo("piezas", Tipo.NUMERO, etiqueta="Piezas")
        self.campo("monto", Tipo.DECIMAL, etiqueta="Monto")
        self.campo("vence", Tipo.FECHA, etiqueta="Vence")
        self.campo("urgente", Tipo.BOOLEANO, etiqueta="Urgente")
        self.campo("ramo", Tipo.OPCION, etiqueta="Ramo", opciones=["Autos", "Vida"])
        self.campo("zonas", Tipo.OPCION_MULTIPLE, etiqueta="Zonas", opciones=["Norte", "Sur"])
        self.campo("gestor", Tipo.USUARIO, etiqueta="Gestor")
        encabezados = ["Título", "Piezas", "Monto", "Vence", "Urgente", "Ramo", "Zonas", "Gestor"]
        fila = ["Nuevo", 3, "$1,234.50", "05/03/2026", "sí", "Vida", "Sur, Norte", "ana"]
        resultado, conteo = self.importar(encabezados, fila, ["De Ana", None, "2", None, None, None, None, None])
        self.assertFalse(resultado.con_error, [f.errores for f in resultado.filas])
        self.assertEqual(conteo, {"nuevos": 1, "actualizados": 1, "sin_cambios": 0})
        self.assertEqual(
            Expediente.objects.get(titulo="Nuevo").extra,
            {"campo_piezas": 3, "campo_monto": "1234.5", "campo_vence": "2026-03-05", "campo_urgente": True,
             "campo_ramo": "vida", "campo_zonas": ["norte", "sur"], "campo_gestor": self.ana.pk},
        )  # fmt: skip
        self.assertEqual(self.fresco().extra, {"campo_monto": "2"})
        self.assertEqual(historial(self.fresco())[0].usuario, self.ana)

    def test_sin_cambios_es_sin_cambios(self):
        self.campo("monto", Tipo.DECIMAL, etiqueta="Monto")
        servicios.escribir_valores(self.exp, self.ana, {"monto": "12.5"})
        _, conteo = self.importar(["Título", "Monto"], ["De Ana", "12.50"])
        self.assertEqual(conteo["sin_cambios"], 1)

    def test_errores_por_celda_y_requerido_en_registros_nuevos(self):
        self.campo("piezas", Tipo.NUMERO, etiqueta="Piezas")
        self.campo("pide", Tipo.TEXTO, etiqueta="Pide", requerido=True)
        resultado, _ = self.importar(["Título", "Piezas"], ["Malo", "abc"], ["Falta", 1], aplicar=False)
        malo, falta = resultado.filas
        self.assertIn("campo_piezas", malo.errores)
        self.assertTrue(any("obligatorio" in " ".join(m) for m in falta.errores.values()), falta.errores)

    def test_requerido_que_falta_no_detiene_la_actualizacion(self):
        self.campo("piezas", Tipo.NUMERO, etiqueta="Piezas")
        self.campo("pide", Tipo.TEXTO, etiqueta="Pide", requerido=True)
        resultado, conteo = self.importar(["Título", "Piezas"], ["De Ana", 1])
        self.assertFalse(resultado.con_error)
        self.assertEqual(conteo["actualizados"], 1)

    def test_opcion_retirada_solo_la_conserva_quien_la_tiene(self):
        c = self.campo("ramo", Tipo.OPCION, etiqueta="Ramo", opciones=["Autos", "Vida"])
        servicios.escribir_valores(self.exp, self.ana, {"ramo": "autos"})
        servicios.editar(c, self.admin, opciones=["Vida"])
        resultado, _ = self.importar(["Título", "Ramo"], ["De Ana", "Autos"], ["De Beto", "Autos"], aplicar=False)
        conserva, nuevo = resultado.filas
        self.assertFalse(conserva.errores)
        self.assertIn("campo_ramo", nuevo.errores)

    def test_una_etiqueta_igual_a_una_columna_del_proyecto_no_tumba_la_importacion(self):
        self.campo("titulo", Tipo.TEXTO, etiqueta="Título")
        resultado, conteo = self.importar(["Título", "Campo titulo"], ["De Ana", "propio"])
        self.assertFalse(resultado.con_error)
        self.assertEqual(self.fresco().extra, {"campo_titulo": "propio"})
        self.assertEqual(conteo["actualizados"], 1)

    def test_valores_de_fila(self):
        self.assertEqual(valores_de_fila({"titulo": "x", "campo_a": 1}), {"a": 1})


class RegistroTests(SimpleTestCase):
    def tearDown(self):
        registro_campos.olvidar(Nota)
        registro_campos.olvidar(Expediente)

    def test_modelo_sin_extra_falla_el_check(self):
        registro_campos.registrar(Nota, modulo="cuentas")
        errores = registro_campos.revisar()
        self.assertEqual([e.id for e in errores], ["djangom_campos.E001"])
        self.assertIs(errores[0].obj, Nota)
        self.assertFalse(campos.admite(Nota))

    def test_modulo_sin_registrar_falla_el_check(self):
        registro_campos.registrar(Expediente, modulo="sin_registrar")
        self.assertEqual([e.id for e in registro_campos.revisar()], ["djangom_campos.E002"])

    def test_el_modulo_por_defecto_sale_de_la_app(self):
        registro_campos.registrar(Expediente)
        self.assertEqual(registro_campos.registrados()[0].modulo, "app_prueba")

    def test_registrar_dos_veces(self):
        registro_campos.registrar(Expediente, modulo="cuentas")
        registro_campos.registrar(Expediente, modulo="cuentas")
        with self.assertRaises(ImproperlyConfigured):
            registro_campos.registrar(Expediente, modulo="encargos")

    def test_el_check_esta_conectado(self):
        from django.core.checks.registry import registry

        self.assertIn(registro_campos.revisar, registry.get_checks())
