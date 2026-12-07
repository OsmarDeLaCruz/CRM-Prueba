"""djangom.contactos: reglas fiscales, normalización, servicios auditados y posibles duplicados.

Portadas: de cimejal, la regla de RFC y tipo de persona en la ficha y en el importador (`error_rfc_tipo`), el RFC
repetido como error salvo los genéricos, y los posibles duplicados por nombre sin sufijo societario (hallazgo E2E3 20:
«Sociedad Anónima de Capital Variable» es «S.A. de C.V.»), nombre parecido, teléfono y correo. De Creativo, que solo
el teléfono no basta entre personas (el del hospital lo comparten decenas de médicos), que también avisan los
archivados y que los de otro responsable no se mencionan. De gardenia, el teléfono guardado con 52 y sin el 1 de
WhatsApp. Nuevas: régimen del tipo de persona, uso del CFDI del régimen, CP de 5 dígitos, RFC genérico sin régimen,
direcciones y personas con una sola principal, y la bitácora de cada cambio.
"""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, override_settings

from djangom.auditoria import Evento, historial
from djangom.contactos import servicios
from djangom.contactos.duplicados import nombre_base
from djangom.contactos.models import Contacto, Etiqueta, PersonaDeContacto, revisar_fiscales
from tests.contactos_base import RFC_FISICA, RFC_MORAL, Base, persona


class RevisarFiscalesTest(SimpleTestCase):
    def test_sin_datos_fiscales_esta_bien(self):
        self.assertEqual(revisar_fiscales("empresa", ""), {})
        self.assertEqual(revisar_fiscales("persona", "", "", "", ""), {})

    def test_persona_moral_y_persona_fisica_completas(self):
        self.assertEqual(revisar_fiscales("empresa", RFC_MORAL, "601", "44100", "G03"), {})
        self.assertEqual(revisar_fiscales("persona", RFC_FISICA, "612", "06600", "D01"), {})
        self.assertEqual(revisar_fiscales("persona", RFC_FISICA, "626", "06600", "G03"), {})  # RESICO: de los dos
        self.assertEqual(revisar_fiscales("empresa", RFC_MORAL, "626", "06600"), {})

    def test_rfc_del_largo_de_su_tipo(self):
        """cimejal: una persona moral lleva 12 y una física 13, en la ficha y en el importador."""
        error = revisar_fiscales("empresa", RFC_FISICA, "612", "44100")["rfc"][0]
        self.assertEqual(error, "Empresa (persona moral) lleva RFC de 12 caracteres; este tiene 13.")
        error = revisar_fiscales("persona", RFC_MORAL, "601", "44100")["rfc"][0]
        self.assertEqual(error, "Persona (persona física) lleva RFC de 13 caracteres; este tiene 12.")

    def test_rfc_con_forma_invalida_o_fecha_que_no_existe(self):
        self.assertIn("forma del SAT", revisar_fiscales("empresa", "EJ0101011AB1")["rfc"][0])
        self.assertIn("no existe", revisar_fiscales("empresa", "EJE011301AB1")["rfc"][0])  # mes 13
        self.assertIn("12 caracteres", revisar_fiscales("empresa", "EJE0101")["rfc"][0])

    def test_rfc_se_normaliza_antes_de_revisar(self):
        self.assertEqual(revisar_fiscales("empresa", " eje-010101 ab1 ", "601", "44100"), {})

    def test_regimen_y_cp_obligatorios_con_rfc(self):
        errores = revisar_fiscales("empresa", RFC_MORAL)
        self.assertIn("régimen fiscal", errores["regimen_fiscal"][0])
        self.assertIn("código postal", errores["cp_fiscal"][0])

    def test_regimen_de_otro_tipo_de_persona(self):
        error = revisar_fiscales("empresa", RFC_MORAL, "612", "44100")["regimen_fiscal"][0]
        self.assertIn("no es de persona moral", error)
        self.assertIn(
            "no es de persona física", revisar_fiscales("persona", RFC_FISICA, "601", "44100")["regimen_fiscal"][0]
        )

    def test_uso_que_no_aplica_al_regimen(self):
        """D01 (honorarios médicos) es deducción personal: no la usa una persona moral."""
        error = revisar_fiscales("empresa", RFC_MORAL, "601", "44100", "D01")["uso_cfdi"][0]
        self.assertTrue(error.startswith("El uso D01"))
        self.assertIn("601", error)

    def test_cp_de_cinco_digitos(self):
        self.assertEqual(
            revisar_fiscales("empresa", RFC_MORAL, "601", "4410")["cp_fiscal"], ["El código postal lleva 5 dígitos."]
        )
        self.assertIn("cp_fiscal", revisar_fiscales("empresa", RFC_MORAL, "601", "44I00"))

    def test_rfc_generico_sin_regimen(self):
        """Público en general (XAXX010101000) y extranjero: sin régimen ni CP; si llevan régimen, es el 616."""
        self.assertEqual(revisar_fiscales("empresa", "XAXX010101000"), {})
        self.assertEqual(revisar_fiscales("persona", "XEXX010101000"), {})
        self.assertEqual(revisar_fiscales("empresa", "XAXX010101000", "616", "", "S01"), {})
        self.assertIn("616", revisar_fiscales("empresa", "XAXX010101000", "601")["regimen_fiscal"][0])
        self.assertIn("uso_cfdi", revisar_fiscales("empresa", "XAXX010101000", "", "", "G03"))

    def test_datos_fiscales_sin_rfc(self):
        self.assertIn("Escribe el RFC", revisar_fiscales("empresa", "", "601")["rfc"][0])
        self.assertIn("rfc", revisar_fiscales("empresa", "", "", "44100"))


class NombreBaseTest(SimpleTestCase):
    def test_sin_sufijo_societario_acentos_ni_signos(self):
        """cimejal E2E3 20: la forma legal escrita completa es la misma razón social que su abreviatura."""
        base = "fabrica del norte"
        for nombre in (
            "Fábrica del Norte, S.A. de C.V.",
            "FABRICA DEL NORTE S. A. DE C. V.",
            "fabrica del norte",
            "Fábrica del Norte, Sociedad Anónima de Capital Variable",
            "Fábrica del Norte S. de R.L. de C.V.",
        ):
            self.assertEqual(nombre_base(nombre), base, nombre)

    def test_iniciales_no_se_pegan_al_sufijo(self):
        self.assertEqual(nombre_base("Talleres J y M, S.A."), "talleres j y m")
        self.assertEqual(nombre_base("S.A."), "s a")  # solo el sufijo: queda como nombre


class ModeloTest(Base):
    def test_normaliza_rfc_telefono_y_espacios(self):
        c = self.crear(nombre="  Ejemplo   Industrial ", rfc="eje 010101-ab1", telefono="+52 1 (33) 1234-5678")
        self.assertEqual((c.nombre, c.rfc, c.telefono), ("Ejemplo Industrial", RFC_MORAL, "523312345678"))
        self.assertEqual(c.telefono_legible, "+52 33 1234 5678")
        self.assertEqual(c.whatsapp, "https://wa.me/523312345678")

    def test_telefono_invalido(self):
        with self.assertRaises(ValidationError) as error:
            self.crear(telefono="12345")
        self.assertIn("telefono", error.exception.message_dict)

    def test_rfc_repetido_es_error_salvo_el_generico(self):
        self.crear()
        with self.assertRaises(ValidationError) as error:
            self.crear(nombre="Otro nombre")
        self.assertEqual(error.exception.error_dict["rfc"][0].code, "rfc_duplicado")
        for nombre in ("Mostrador 1", "Mostrador 2"):
            self.crear(persona(nombre=nombre, rfc="XAXX010101000"))
        self.assertEqual(Contacto.objects.filter(rfc="XAXX010101000").count(), 2)

    def test_la_base_tambien_impide_el_rfc_repetido(self):
        self.crear()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Contacto.objects.create(nombre="Directo a la base", rfc=RFC_MORAL)
        Contacto.objects.create(nombre="Sin RFC 1")
        Contacto.objects.create(nombre="Sin RFC 2")

    def test_persona_de_contacto_solo_en_empresa(self):
        p = self.crear(persona())
        with self.assertRaises(ValidationError) as error:
            servicios.agregar_persona(p, self.jefe, {"nombre": "Alguien"})
        self.assertIn("son de una empresa", str(error.exception))

    def test_empresa_con_personas_no_cambia_a_persona(self):
        c = self.crear(rfc="", regimen_fiscal="", cp_fiscal="")
        servicios.agregar_persona(c, self.jefe, {"nombre": "Laura Méndez", "puesto": "Compras"})
        with self.assertRaises(ValidationError) as error:
            servicios.actualizar(c, self.jefe, {"tipo": "persona", "regimen_fiscal": ""})
        self.assertIn("tipo", error.exception.message_dict)

    def test_direccion_en_mexico_pide_estado_y_cp(self):
        c = self.crear()
        with self.assertRaises(ValidationError) as error:
            servicios.agregar_direccion(c, self.jefe, {"calle": "Av. Juárez", "cp": "441"})
        self.assertEqual(set(error.exception.message_dict), {"estado", "cp"})
        d = servicios.agregar_direccion(
            c, self.jefe, {"calle": "Av. Juárez", "numero_exterior": "123", "numero_interior": "4", "colonia": "Centro",
                           "municipio": "Guadalajara", "estado": "JAL", "cp": "44100"},
        )  # fmt: skip
        self.assertEqual(d.texto, "Av. Juárez 123 int. 4, Centro, 44100 Guadalajara, Jalisco")
        fuera = servicios.agregar_direccion(c, self.jefe, {"calle": "Main St 5", "cp": "75001", "pais": "usa"})
        self.assertEqual((fuera.pais, fuera.texto), ("USA", "Main St 5, 75001, USA"))

    def test_datos_fiscales_completos(self):
        self.assertTrue(self.crear().datos_fiscales_completos)
        self.assertTrue(self.crear(persona(rfc="XAXX010101000")).datos_fiscales_completos)
        self.assertFalse(self.crear(persona(nombre="Sin RFC")).datos_fiscales_completos)


class ServiciosTest(Base):
    def test_crear_queda_en_la_bitacora_con_lo_capturado(self):
        c = self.crear(etiquetas=["Mayoreo", "norte"], correo="compras@ejemplo.mx")
        registro = historial(c).get()
        self.assertEqual((registro.evento, registro.usuario), (Evento.CREADO, self.jefe))
        self.assertEqual(registro.cambios["rfc"], [None, RFC_MORAL])
        self.assertEqual(registro.cambios["etiquetas"], [None, "Mayoreo, norte"])
        self.assertNotIn("nombre_comercial", registro.cambios)  # lo vacío no ensucia el alta
        self.assertNotIn("es_proveedor", registro.cambios)

    def test_actualizar_registra_solo_lo_que_cambio_contra_la_base(self):
        c = self.crear()
        c.nombre = "Cambiado en memoria por un ModelForm"  # is_valid escribe en la instancia
        actual = servicios.actualizar(c, self.vendedor, {"correo": "nuevo@ejemplo.mx", "nombre": "Ejemplo Nuevo"})
        registro = historial(actual).first()
        self.assertEqual(registro.cambios["nombre"], ["Ejemplo Industrial, S.A. de C.V.", "Ejemplo Nuevo"])
        self.assertEqual(set(registro.cambios), {"nombre", "correo"})
        servicios.actualizar(actual, self.vendedor, {"correo": "nuevo@ejemplo.mx"})
        self.assertEqual(historial(actual).count(), 2)  # sin cambios no se escribe

    def test_etiquetas_sin_importar_mayusculas_y_su_cambio_auditado(self):
        Etiqueta.objects.create(nombre="Mayoreo")
        c = self.crear(etiquetas=["mayoreo"])
        self.assertEqual(Etiqueta.objects.count(), 1)
        servicios.actualizar(c, self.jefe, {}, etiquetas=["MAYOREO", "Norte"])
        self.assertEqual(historial(c).first().cambios["etiquetas"], ["Mayoreo", "Mayoreo, Norte"])
        servicios.actualizar(c, self.jefe, {}, etiquetas=None)  # None no toca las etiquetas
        self.assertEqual(c.etiquetas.count(), 2)

    def test_campo_desconocido_es_error_de_programacion(self):
        with self.assertRaises(ValueError):
            servicios.crear(self.jefe, {"nombre": "X", "activo": False, "pk": 9})

    def test_archivar_y_reactivar(self):
        c = self.crear()
        servicios.archivar(c, self.jefe, "Cerró el negocio")
        servicios.archivar(c, self.jefe)  # ya estaba: no escribe otra vez
        c.refresh_from_db()
        self.assertFalse(c.activo)
        archivado = historial(c).first()
        self.assertEqual(
            (archivado.evento, archivado.nota, archivado.estado_valor), (Evento.ARCHIVADO, "Cerró el negocio", "False")
        )
        servicios.reactivar(c, self.jefe)
        c.refresh_from_db()
        self.assertTrue(c.activo)
        self.assertEqual(historial(c).count(), 3)

    def test_una_sola_direccion_principal_por_tipo(self):
        c = self.crear()
        base = {"calle": "Calle 1", "estado": "JAL", "cp": "44100"}
        primera = servicios.agregar_direccion(c, self.jefe, base)
        self.assertTrue(primera.principal)  # la primera de su tipo es la que se propone
        segunda = servicios.agregar_direccion(c, self.jefe, {**base, "calle": "Calle 2", "principal": True})
        primera.refresh_from_db()
        self.assertEqual((primera.principal, segunda.principal), (False, True))
        fiscal = servicios.agregar_direccion(c, self.jefe, {**base, "tipo": "fiscal"})
        self.assertTrue(fiscal.principal)  # otro tipo, otra principal
        servicios.quitar_direccion(segunda, self.jefe)
        primera.refresh_from_db()
        self.assertTrue(primera.principal)  # al quitar la principal, la siguiente toma su lugar
        frases = [list(r.cambios) for r in historial(c).filter(evento=Evento.CAMPO)]
        self.assertIn(["Dirección de entrega"], frases)
        self.assertIn(["Dirección fiscal"], frases)

    def test_editar_direccion_queda_en_la_bitacora_con_antes_y_despues(self):
        c = self.crear()
        d = servicios.agregar_direccion(c, self.jefe, {"calle": "Calle 1", "estado": "JAL", "cp": "44100"})
        servicios.actualizar_direccion(d, self.vendedor, {"calle": "Calle 9"})
        cambio = historial(c).first().cambios["Dirección de entrega"]
        self.assertEqual(cambio, ["Calle 1, 44100, Jalisco · principal", "Calle 9, 44100, Jalisco · principal"])

    def test_editar_direccion_bloquea_tambien_el_contacto(self):
        """Revisión de T3-02: `_ordenar_principal` reordena hermanos del mismo contacto; el candado es del contacto."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        if not connection.features.has_select_for_update_of:
            self.skipTest("La base no admite FOR UPDATE OF.")
        c = self.crear()
        d = servicios.agregar_direccion(c, self.jefe, {"calle": "Calle 1", "estado": "JAL", "cp": "44100"})
        with CaptureQueriesContext(connection) as q:
            servicios.actualizar_direccion(d, self.vendedor, {"calle": "Calle 9"})
        candado = next(x["sql"] for x in q.captured_queries if "FOR UPDATE" in x["sql"])
        self.assertIn(Contacto._meta.db_table, candado.split("FOR UPDATE", 1)[1])

    def test_personas_una_principal_y_bitacora(self):
        c = self.crear()
        ana = servicios.agregar_persona(c, self.jefe, {"nombre": "Ana", "telefono": "33 1234 5678"})
        luis = servicios.agregar_persona(c, self.jefe, {"nombre": "Luis", "puesto": "Pagos", "principal": True})
        ana.refresh_from_db()
        self.assertEqual((ana.principal, luis.principal, ana.telefono), (False, True, "523312345678"))
        servicios.quitar_persona(luis, self.jefe)
        ana.refresh_from_db()
        self.assertTrue(ana.principal)
        self.assertEqual(historial(c).first().cambios["Persona de contacto"], ["Luis (Pagos) · principal", None])
        self.assertFalse(PersonaDeContacto.objects.filter(pk=luis.pk).exists())


class DuplicadosTest(Base):
    def setUp(self):
        self.fabrica = self.crear(
            nombre="Fábrica del Norte, S.A. de C.V.", telefono="33 1234 5678", correo="Ventas@Norte.mx"
        )

    def motivos(self, datos, **opciones):
        return {d.contacto.nombre: d.motivos for d in servicios.posibles_duplicados(datos, **opciones)}

    def test_mismo_nombre_sin_acentos_ni_sufijo(self):
        self.assertEqual(
            self.motivos({"nombre": "fabrica del norte sa de cv"}), {self.fabrica.nombre: ["mismo nombre"]}
        )

    def test_nombre_parecido_por_contencion_pero_no_por_palabra_generica(self):
        self.assertEqual(
            self.motivos({"nombre": "Fábrica del Norte Sucursal Centro"})[self.fabrica.nombre], ["nombre parecido"]
        )
        self.assertEqual(self.motivos({"nombre": "Grupo del Norte"}), {})

    def test_telefono_en_otro_formato_y_correo_sin_mayusculas(self):
        datos = {"nombre": "Otra cosa", "telefono": "+52 1 33 1234 5678", "correo": "ventas@norte.MX"}
        self.assertEqual(self.motivos(datos)[self.fabrica.nombre], ["mismo teléfono", "mismo correo"])

    def test_telefono_y_correo_de_sus_personas_de_contacto(self):
        servicios.agregar_persona(
            self.fabrica, self.jefe, {"nombre": "Laura", "telefono": "378 555 0100", "correo": "laura@x.mx"}
        )
        self.assertIn("mismo teléfono", self.motivos({"nombre": "Nada", "telefono": "3785550100"})[self.fabrica.nombre])
        self.assertIn("mismo correo", self.motivos({"nombre": "Nada", "correos": ["LAURA@x.mx"]})[self.fabrica.nombre])

    def test_entre_personas_el_telefono_solo_no_basta(self):
        """Creativo: decenas de médicos comparten el teléfono del hospital; con un apellido en común sí avisa."""
        medico = self.crear(persona(nombre="Rosa Luna Ortiz", telefono="33 3333 4444"))
        self.assertEqual(self.motivos({"tipo": "persona", "nombre": "Pedro Sol", "telefono": "3333334444"}), {})
        motivos = self.motivos({"tipo": "persona", "nombre": "Marta Luna", "telefono": "3333334444"})
        self.assertEqual(motivos[medico.nombre], ["mismo teléfono"])
        self.assertIn(medico.nombre, self.motivos({"tipo": "empresa", "nombre": "Hospital", "telefono": "3333334444"}))

    def test_mismo_rfc_primero_y_el_generico_no_cuenta(self):
        otro = self.crear(nombre="Fábrica del Norte", rfc="FAB010101AB1")
        encontrados = servicios.posibles_duplicados({"nombre": "Fábrica del Norte", "rfc": "FAB010101AB1"})
        self.assertEqual(encontrados[0].contacto, otro)
        self.assertEqual(encontrados[0].motivos[0], "mismo RFC")
        self.crear(persona(nombre="Mostrador", rfc="XAXX010101000"))
        self.assertEqual(self.motivos({"nombre": "Nada", "rfc": "XAXX010101000"}), {})

    def test_avisan_los_archivados_y_no_el_que_se_edita(self):
        servicios.archivar(self.fabrica, self.jefe)
        self.assertIn(self.fabrica.nombre, self.motivos({"nombre": "Fabrica del norte"}))
        self.assertEqual(self.motivos({"nombre": "Fabrica del norte"}, excluir=self.fabrica), {})

    @override_settings(DJANGOM={"CONTACTOS_ALCANCE_POR_RESPONSABLE": True})
    def test_los_de_otro_responsable_no_se_mencionan(self):
        """Creativo: confirmar que existe un registro ajeno rompería la regla del 404."""
        servicios.actualizar(self.fabrica, self.jefe, {"responsable": self.otro_vendedor})
        self.assertEqual(self.motivos({"nombre": "Fabrica del norte"}, usuario=self.vendedor), {})
        self.assertIn(self.fabrica.nombre, self.motivos({"nombre": "Fabrica del norte"}, usuario=self.otro_vendedor))
        self.assertIn(self.fabrica.nombre, self.motivos({"nombre": "Fabrica del norte"}, usuario=self.jefe))

    def test_sin_datos_no_consulta(self):
        with self.assertNumQueries(0):
            self.assertEqual(servicios.posibles_duplicados({"nombre": "", "tipo": "empresa"}), [])


class DuplicadosSinCalculoPorFilaTest(Base):
    """Banco de carga 2026-10-31: cada guardado y cada edición recalculaba nombre, nombre comercial y razón social sin
    acentos en todas las filas y se unía a las personas (JOIN + DISTINCT). Ahora van por la columna generada
    `busqueda_nombres` y por subconsultas; el correo, por Lower(correo) con su índice."""

    def test_una_fila_aunque_empaten_varias_personas_y_sin_distinct(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        fabrica = self.crear(nombre="Fábrica del Norte", correo="Ventas@Norte.mx")
        for nombre in ("Laura", "Luis"):
            servicios.agregar_persona(fabrica, self.jefe, {"nombre": nombre, "telefono": "378 555 0100",
                                                            "correo": "Pagos@Norte.mx"})  # fmt: skip
        datos = {"nombre": "FABRICA del norte", "telefono": "3785550100", "correos": ["pagos@norte.mx"]}
        with CaptureQueriesContext(connection) as consultas:
            encontrados = servicios.posibles_duplicados(datos)
        self.assertEqual([d.contacto for d in encontrados], [fabrica])
        self.assertEqual(encontrados[0].motivos, ["mismo nombre", "mismo teléfono", "mismo correo"])
        sql = consultas[0]["sql"].upper()
        self.assertNotIn("DISTINCT", sql)
        self.assertNotIn("REPLACE(", sql)
        self.assertNotIn("JOIN", sql.split(" IN (SELECT ")[0])

    def test_columna_de_nombres_normalizada(self):
        fabrica = self.crear(nombre="Ébano Ñandú", nombre_comercial="Papelería")
        fabrica.refresh_from_db()
        self.assertEqual(fabrica.busqueda_nombres.split(), ["ebano", "nandu", "papeleria"])
