"""djangom.campos por acciones: lo que define un administrador y lo que escribe quien edita un registro.

Regla central: escribir un valor pide el permiso del registro destino, sin ningún nivel en el módulo «campos», y lo
ajeno da no encontrado. Sin proyecto de origen (en incubación).
"""

from django.test import SimpleTestCase

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.campos import acciones as acciones_campos
from djangom.campos import registro as registro_campos
from djangom.campos import servicios
from djangom.campos.models import CampoPersonalizado, Tipo
from tests.app_prueba.models import Expediente
from tests.test_campos import DESTINO, Base

VALORES = f"campos.valores.{DESTINO}"
ESCRIBIR = f"campos.escribir.{DESTINO}"
CONTRATO = {
    "campos.activar": ("configuracion", "campos.administrar"),
    "campos.definir": ("configuracion", "campos.administrar"),
    "campos.desactivar": ("configuracion", "campos.administrar"),
    "campos.detalle": ("lee", "campos.ver"),
    "campos.editar": ("configuracion", "campos.administrar"),
    "campos.listar": ("lee", "campos.ver"),
    "campos.modelos": ("lee", "campos.ver"),
    ESCRIBIR: ("escribe", "registros.editar"),
    VALORES: ("lee", "registros.ver"),
}


def correr(nombre, usuario, datos=None):
    return acciones.ejecutar(nombre, usuario, datos, via="mcp")


class ParidadTests(Base):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_campos.SIN_ACCION), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("campos.")}
        self.assertEqual(propias, CONTRATO)


class SinRegistrarTests(SimpleTestCase):
    def test_lo_no_registrado_no_tiene_acciones_de_valores(self):
        registro_campos.olvidar(Expediente)
        self.assertNotIn(ESCRIBIR, registro.todas_por_nombre())


class DefinirTests(Base):
    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)

    def definir(self, usuario=None, **datos):
        base = {"modelo": DESTINO, "clave": "ramo", "etiqueta": "Ramo", "tipo": "opcion", "opciones": ["Autos", "Vida"]}
        return correr("campos.definir", usuario or self.config, {**base, **datos})

    def test_definir_editar_desactivar_y_activar(self):
        hecho = self.definir(ayuda="Del contrato", requerido=True)
        self.bitacora(hecho, "campos.definido")
        campo = hecho.valor
        self.assertEqual((campo.modelo, campo.clave, campo.requerido, campo.ayuda),
                         (DESTINO, "ramo", True, "Del contrato"))  # fmt: skip
        hecho = correr("campos.editar", self.config, {"id": campo.pk, "etiqueta": "Rama", "requerido": False})
        self.bitacora(hecho, "campos.editado")
        self.assertEqual((hecho.valor.etiqueta, hecho.valor.requerido), ("Rama", False))
        self.bitacora(correr("campos.desactivar", self.config, {"id": campo.pk}), "campos.desactivado")
        self.assertFalse(CampoPersonalizado.objects.get(pk=campo.pk).activo)
        self.bitacora(correr("campos.activar", self.config, {"id": campo.pk}), "campos.activado")
        self.assertTrue(CampoPersonalizado.objects.get(pk=campo.pk).activo)

    def test_editar_solo_cambia_lo_que_viene(self):
        campo = self.definir(ayuda="Del contrato", requerido=True).valor
        correr("campos.editar", self.config, {"id": campo.pk, "orden": 9})
        campo.refresh_from_db()
        self.assertEqual((campo.orden, campo.ayuda, campo.requerido, campo.etiqueta), (9, "Del contrato", True, "Ramo"))
        self.assertEqual(len(campo.opciones), 2)

    def test_editar_retira_la_opcion_que_ya_no_viene(self):
        campo = self.definir().valor
        hecho = correr("campos.editar", self.config, {"id": campo.pk, "opciones": ["Vida", {"etiqueta": "Casa"}]})
        self.assertEqual({o["valor"]: o["activa"] for o in hecho.valor.opciones},
                         {"vida": True, "casa": True, "autos": False})  # fmt: skip

    def test_clave_inmutable_por_esquema(self):
        campo = self.definir().valor
        for cambio in ({"clave": "otra"}, {"tipo": "texto"}, {"modelo": "app_prueba.nota"}):
            with self.subTest(cambio), self.assertRaises(acciones.EntradaInvalida):
                correr("campos.editar", self.config, {"id": campo.pk, **cambio})

    def test_modelo_no_registrado_rechazado(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no admite campos"):
            self.definir(modelo="app_prueba.persona")
        self.assertFalse(CampoPersonalizado.objects.exists())

    def test_clave_invalida_por_esquema_y_tipo_desconocido(self):
        with self.assertRaises(acciones.EntradaInvalida):
            self.definir(clave="Con Espacio")
        with self.assertRaises(acciones.EntradaInvalida):
            self.definir(tipo="formula")

    def test_definir_pide_administrar_campos(self):
        for usuario in (self.ana, self.lectora):
            with self.subTest(usuario=usuario.username), self.assertRaises(acciones.SinPermiso):
                self.definir(usuario)
        campo = self.definir().valor
        with self.assertRaises(acciones.SinPermiso):
            correr("campos.desactivar", self.ana, {"id": campo.pk})

    def test_simular_no_deja_nada(self):
        datos = {"modelo": DESTINO, "clave": "t", "etiqueta": "T", "tipo": "texto"}
        hecho = acciones.ejecutar("campos.definir", self.config, datos, simular=True)
        self.assertTrue(hecho.simulada)
        self.assertFalse(CampoPersonalizado.objects.exists())

    def test_lecturas(self):
        campo = self.definir().valor
        otro = self.definir(clave="viejo", etiqueta="Viejo", tipo="texto", opciones=[]).valor
        correr("campos.desactivar", self.config, {"id": otro.pk})
        modelos = correr("campos.modelos", self.config).salida["modelos"]
        self.assertEqual(modelos[0]["escribir"], ESCRIBIR)
        self.assertEqual(modelos[0]["permiso_editar"], "registros.editar")
        lista = correr("campos.listar", self.config, {"modelo": DESTINO}).salida
        self.assertEqual([c["clave"] for c in lista["campos"]], ["ramo"])
        todos = correr("campos.listar", self.config, {"inactivos": True, "limite": 1}).salida
        self.assertEqual((todos["total"], todos["ocultas"], len(todos["campos"])), (2, 1, 1))
        detalle = correr("campos.detalle", self.config, {"id": campo.pk}).salida
        self.assertEqual(detalle["opciones"][0]["valor"], "autos")
        with self.assertRaises(acciones.SinPermiso):
            correr("campos.listar", self.ana)


class ValoresTests(Base):
    def setUp(self):
        self.poliza = self.campo("poliza", Tipo.TEXTO, etiqueta="Póliza", requerido=True)
        self.monto = self.campo("monto", Tipo.DECIMAL, etiqueta="Monto")

    def test_escribir_con_el_permiso_del_registro_y_ninguno_de_campos(self):
        hecho = correr(ESCRIBIR, self.ana, {"id": self.exp.pk, "valores": {"poliza": "A-1", "monto": "12.50"}})
        self.assertEqual(hecho.salida["cambios"], {"poliza": [None, "A-1"], "monto": [None, "12.5"]})
        self.assertEqual(self.fresco().extra, {"campo_poliza": "A-1", "campo_monto": "12.5"})
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, "campos.valores_escritos")

    def test_leer_con_ver_y_no_escribir(self):
        permiso = registro.obtener(VALORES).permiso
        self.assertEqual(permiso, "registros.ver")
        with self.assertRaises(acciones.SinPermiso):
            correr(ESCRIBIR, self.lectora, {"id": self.exp.pk, "valores": {"poliza": "X"}})
        with self.assertRaises(acciones.SinPermiso):
            correr(VALORES, self.config, {"id": self.exp.pk})
        self.assertEqual(self.fresco().extra, {})

    def test_registro_ajeno_no_encontrado(self):
        with self.assertRaises(acciones.NoEncontrado):
            correr(ESCRIBIR, self.ana, {"id": self.ajeno.pk, "valores": {"poliza": "X"}})
        with self.assertRaises(acciones.NoEncontrado):
            correr(VALORES, self.ana, {"id": self.ajeno.pk})
        self.assertEqual(self.fresco(self.ajeno).extra, {})
        self.assertEqual(Ejecucion.objects.filter(accion=ESCRIBIR).first().resultado, Resultado.NO_ENCONTRADO)

    def test_id_inexistente_o_de_otro_tipo_no_encontrado(self):
        for pk in (99999, "abc"):
            with self.subTest(pk=pk), self.assertRaises(acciones.NoEncontrado):
                correr(VALORES, self.admin, {"id": pk})

    def test_leer(self):
        correr(ESCRIBIR, self.ana, {"id": self.exp.pk, "valores": {"monto": "12.50"}})
        servicios.desactivar(self.campo("vieja", Tipo.TEXTO), self.admin)
        salida = correr(VALORES, self.ana, {"id": str(self.exp.pk)}).salida
        self.assertEqual((salida["id"], salida["texto"]), (self.exp.pk, "De Ana"))
        self.assertEqual(salida["faltan"], ["poliza"])
        por_clave = {c["clave"]: c for c in salida["campos"]}
        self.assertEqual(set(por_clave), {"poliza", "monto"})
        self.assertEqual((por_clave["monto"]["valor"], por_clave["monto"]["texto"]), ("12.5", "12.5"))
        todos = correr(VALORES, self.ana, {"id": self.exp.pk, "inactivos": True}).salida
        self.assertIn("vieja", {c["clave"] for c in todos["campos"]})

    def test_invalido_por_campo_con_sus_errores(self):
        with self.assertRaises(acciones.ReglaDeNegocio) as ctx:
            correr(ESCRIBIR, self.ana, {"id": self.exp.pk, "valores": {"monto": "x", "poliza": "", "nada": 1}})
        self.assertEqual({e["campo"] for e in ctx.exception.errores}, {"monto", "poliza", "nada"})
        self.assertEqual(self.fresco().extra, {})

    def test_sin_cambios_no_dispara_evento(self):
        correr(ESCRIBIR, self.ana, {"id": self.exp.pk, "valores": {"monto": "12.50"}})
        hecho = correr(ESCRIBIR, self.ana, {"id": self.exp.pk, "valores": {"monto": "12.5"}})
        self.assertEqual(hecho.salida["cambios"], {})
        self.assertFalse(Evento.objects.filter(ejecucion_id=hecho.ejecucion).exists())

    def test_desactivar_y_opcion_retirada_por_acciones(self):
        ramo = self.campo("ramo", Tipo.OPCION, opciones=["Autos", "Vida"])
        correr(ESCRIBIR, self.ana, {"id": self.exp.pk, "valores": {"ramo": "autos", "monto": "1"}})
        correr("campos.editar", self.config, {"id": ramo.pk, "opciones": ["Vida"]})
        correr(ESCRIBIR, self.ana, {"id": self.exp.pk, "valores": {"ramo": "autos", "monto": "2"}})
        self.assertEqual(self.fresco().extra["campo_ramo"], "autos")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no es una opción vigente"):
            correr(ESCRIBIR, self.beto, {"id": self.ajeno.pk, "valores": {"ramo": "autos"}})
        correr("campos.desactivar", self.config, {"id": self.monto.pk})
        self.assertEqual(self.fresco().extra["campo_monto"], "2")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "desactivado"):
            correr(ESCRIBIR, self.ana, {"id": self.exp.pk, "valores": {"monto": "3"}})
