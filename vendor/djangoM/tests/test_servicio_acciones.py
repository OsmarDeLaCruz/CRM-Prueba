"""djangom.servicio por acciones: paridad, contrato, eventos, alcance 404 y la lectura de la vía externa."""

from pathlib import Path

from django.test import SimpleTestCase, override_settings

from djangom import acciones, contexto
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.servicio import acciones as acciones_servicio
from djangom.servicio import servicios, tablero, vistas
from djangom.servicio.models import Categoria, PoliticaTiempo, Ticket
from tests.servicio_base import AJUSTES, Base

CONTRATO = {
    "servicio.asignables": ("lee", "servicio.editar"),
    "servicio.asignar": ("escribe", "servicio.editar"),
    "servicio.cambiar_estado": ("escribe", "servicio.editar"),
    "servicio.cambiar_prioridad": ("escribe", "servicio.editar"),
    "servicio.categorias": ("lee", "servicio.ver"),
    "servicio.cola": ("lee", "servicio.ver"),
    "servicio.comentar": ("escribe", "servicio.editar"),
    "servicio.conversacion": ("lee", "servicio.ver"),
    "servicio.crear": ("escribe", "servicio.editar"),
    "servicio.detalle": ("lee", "servicio.ver"),
    "servicio.editar": ("escribe", "servicio.editar"),
    "servicio.estados": ("lee", "servicio.ver"),
    "servicio.fijar_politica": ("configuracion", "servicio.administrar"),
    "servicio.guardar_categoria": ("configuracion", "servicio.administrar"),
    "servicio.guardar_estado": ("configuracion", "servicio.administrar"),
    "servicio.indicadores": ("lee", "servicio.ver"),
    "servicio.listado": ("lee", "servicio.ver"),
    "servicio.politicas": ("lee", "servicio.ver"),
    "servicio.publicar_vencidos": ("escribe", "servicio.administrar"),
    "servicio.reabrir": ("escribe", "servicio.editar"),
    "servicio.tomar": ("escribe", "servicio.editar"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_servicio.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        for archivo in (vistas.__file__, tablero.__file__):
            self.assertEqual(paridad.escrituras_directas(Path(archivo), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("servicio.")}
        self.assertEqual(propias, CONTRATO)


class EscrituraTests(Base):
    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)
        return ejecucion

    def crear(self, usuario=None, **campos):
        return self.correr(
            "servicio.crear", usuario or self.jefa, {"contacto": self.cliente.pk, "asunto": "X", **campos}
        )

    def test_crear_publica_y_marca_por_la_via(self):
        hecho = self.crear(descripcion="Texto del cliente")
        t = hecho.valor
        self.assertEqual(self.bitacora(hecho, "servicio.creado").object_id, str(t.pk))
        self.assertTrue(t.contaminado)
        self.assertEqual(hecho.salida["texto"], t.folio)
        self.assertFalse(Evento.objects.filter(nombre="servicio.asignado").exists())

    def test_una_persona_marca_solo_lo_externo(self):
        datos = {"contacto": self.cliente.pk, "asunto": "X"}
        self.assertFalse(acciones.ejecutar("servicio.crear", self.jefa, datos).valor.contaminado)
        self.assertTrue(acciones.ejecutar("servicio.crear", self.jefa, {**datos, "externo": True}).valor.contaminado)

    def test_nacer_asignado_publica_asignado_con_su_via(self):
        with contexto.usar(via="automatizacion", token_id="regla:1:2"):
            hecho = acciones.ejecutar(
                "servicio.crear", self.jefa, {"contacto": self.cliente.pk, "asunto": "X", "asignado": self.beto.pk}
            )
        evento = Evento.objects.get(nombre="servicio.asignado")
        self.assertEqual(evento.object_id, str(hecho.valor.pk))
        self.assertEqual(evento.datos["salida"]["asignado"], self.beto.pk)
        self.assertEqual((evento.ejecucion.via, evento.ejecucion.token_id), ("automatizacion", "regla:1:2"))

    def test_los_eventos_no_llevan_texto(self):
        hecho = self.crear(asunto="SECRETO", descripcion="SECRETO", asignado=self.beto.pk)
        t = hecho.valor
        self.correr("servicio.comentar", self.jefa, {"id": t.pk, "texto": "SECRETO"})
        self.correr("servicio.editar", self.jefa, {"id": t.pk, "asunto": "SECRETO 2"})
        self.correr("servicio.cambiar_estado", self.jefa, {"id": t.pk, "estado": self.e["resuelto"].pk})
        self.assertGreaterEqual(Evento.objects.filter(nombre__startswith="servicio.").count(), 5)
        for evento in Evento.objects.filter(nombre__startswith="servicio."):
            self.assertNotIn("SECRETO", str(evento.datos), evento.nombre)

    def test_reglas_de_alta(self):
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("servicio.crear", self.jefa, {"contacto": 99999, "asunto": "X"})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no puede atender"):
            self.crear(asignado=self.sin_rol.pk)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "categoría"):
            self.crear(categoria=99999)
        with self.assertRaises(acciones.EntradaInvalida):
            self.crear(prioridad="altisima")
        with self.assertRaises(acciones.EntradaInvalida):
            self.crear(folio="TKT-1")
        with self.assertRaises(acciones.SinPermiso):
            self.crear(usuario=self.lector)
        self.assertFalse(Ticket.objects.exists())

    def test_editar_solo_lo_que_viene(self):
        categoria = Categoria.objects.create(nombre="Garantía")
        t = self.ticket(descripcion="Original", categoria=categoria)
        hecho = self.correr("servicio.editar", self.jefa, {"id": t.pk, "asunto": "Otro"})
        t.refresh_from_db()
        self.assertEqual((t.asunto, t.descripcion, t.categoria), ("Otro", "Original", categoria))
        self.bitacora(hecho, "servicio.editado")
        self.correr("servicio.editar", self.jefa, {"id": t.pk, "categoria": None})
        t.refresh_from_db()
        self.assertIsNone(t.categoria)

    def test_asignar_y_repetido_sin_evento(self):
        t = self.ticket()
        hecho = self.correr("servicio.asignar", self.jefa, {"id": t.pk, "asignado": self.beto.pk})
        self.bitacora(hecho, "servicio.asignado")
        self.assertEqual(hecho.salida["asignado"], self.beto.pk)
        repetido = self.correr("servicio.asignar", self.jefa, {"id": t.pk, "asignado": self.beto.pk})
        self.assertTrue(repetido.repetida)
        self.assertEqual(Evento.objects.filter(nombre="servicio.asignado").count(), 1)
        self.correr("servicio.asignar", self.jefa, {"id": t.pk, "asignado": None})
        t.refresh_from_db()
        self.assertIsNone(t.asignado)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no puede atender"):
            self.correr("servicio.asignar", self.jefa, {"id": t.pk, "asignado": self.sin_rol.pk})

    def test_cambiar_estado_publica_resuelto_una_vez(self):
        t = self.ticket()
        hecho = self.correr("servicio.cambiar_estado", self.jefa, {"id": t.pk, "estado": self.e["proceso"].pk})
        self.bitacora(hecho, "servicio.estado_cambiado")
        self.assertFalse(Evento.objects.filter(nombre="servicio.resuelto").exists())
        self.correr("servicio.cambiar_estado", self.jefa, {"id": t.pk, "estado": self.e["resuelto"].pk})
        evento = Evento.objects.get(nombre="servicio.resuelto")
        self.assertEqual(evento.object_id, str(t.pk))
        self.assertEqual(evento.datos["salida"]["estado"]["grupo"], "resuelto")
        repetido = self.correr("servicio.cambiar_estado", self.jefa, {"id": t.pk, "estado": self.e["resuelto"].pk})
        self.assertTrue(repetido.repetida)
        self.assertEqual(Evento.objects.filter(nombre="servicio.resuelto").count(), 1)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "primero se reabre"):
            self.correr("servicio.cambiar_estado", self.jefa, {"id": t.pk, "estado": self.e["abierto"].pk})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no existe"):
            self.correr("servicio.cambiar_estado", self.jefa, {"id": t.pk, "estado": 99999})

    def test_simular_no_deja_nada(self):
        t = self.ticket()
        self.correr("servicio.cambiar_estado", self.jefa, {"id": t.pk, "estado": self.e["resuelto"].pk}, simular=True)
        t.refresh_from_db()
        self.assertEqual(t.estado, self.e["abierto"])
        self.assertFalse(Evento.objects.filter(nombre="servicio.resuelto").exists())

    def test_reabrir_y_prioridad(self):
        t = servicios.cambiar_estado(self.ticket(), self.e["resuelto"], self.jefa)
        hecho = self.correr(
            "servicio.reabrir", self.jefa, {"id": t.pk, "estado": self.e["proceso"].pk, "motivo": "Falló"}
        )
        self.bitacora(hecho, "servicio.reabierto")
        self.assertEqual(hecho.salida["estado"]["grupo"], "proceso")
        hecho = self.correr("servicio.cambiar_prioridad", self.jefa, {"id": t.pk, "prioridad": "urgente"})
        self.bitacora(hecho, "servicio.prioridad_cambiada")
        self.assertEqual(hecho.salida["prioridad"], "urgente")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Solo se reabre"):
            self.correr("servicio.reabrir", self.jefa, {"id": t.pk})

    def test_comentar(self):
        t = self.ticket()
        hecho = self.correr("servicio.comentar", self.jefa, {"id": t.pk, "texto": "Hola", "publico": True})
        self.bitacora(hecho, "servicio.comentado")
        t.refresh_from_db()
        self.assertIsNotNone(t.primera_respuesta)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "es público"):
            self.correr("servicio.comentar", self.jefa, {"id": t.pk, "texto": "Yo", "externo": True})

    def test_publicar_vencidos_es_idempotente_y_de_quien_administra(self):
        t = self.ticket()
        Ticket.objects.filter(pk=t.pk).update(vence_resolucion=self.hace_horas(1))
        self.assertEqual(self.correr("servicio.publicar_vencidos", self.jefa).salida["publicados"], 1)
        self.assertEqual(self.correr("servicio.publicar_vencidos", self.jefa).salida["publicados"], 0)
        self.assertEqual(Evento.objects.filter(nombre="servicio.vencido").count(), 1)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("servicio.publicar_vencidos", self.beto)

    def test_configuracion(self):
        hecho = self.correr(
            "servicio.guardar_estado", self.jefa, {"nombre": "Escalado", "grupo": "proceso", "orden": 25}
        )
        estado = hecho.valor
        self.assertEqual((estado.grupo, estado.activo), ("proceso", True))
        self.correr("servicio.guardar_estado", self.jefa, {"id": estado.pk, "activo": False})
        estado.refresh_from_db()
        self.assertEqual((estado.nombre, estado.grupo, estado.activo), ("Escalado", "proceso", False))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Ya hay un estado"):
            self.correr("servicio.guardar_estado", self.jefa, {"nombre": "escalado"})
        categoria = self.correr("servicio.guardar_categoria", self.jefa, {"nombre": "Garantía"}).valor
        self.correr("servicio.guardar_categoria", self.jefa, {"id": categoria.pk, "activa": False})
        self.assertFalse(Categoria.objects.get(pk=categoria.pk).activa)
        self.correr(
            "servicio.fijar_politica", self.jefa, {"prioridad": "alta", "horas_respuesta": 2, "horas_resolucion": 9}
        )
        self.assertEqual(PoliticaTiempo.objects.get(prioridad="alta").horas_resolucion, 9)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("servicio.guardar_estado", self.beto, {"nombre": "No"})


class AlcanceTests(Base):
    def test_lo_ajeno_no_se_encuentra(self):
        ajeno = self.ticket(asignado=self.carla)
        for nombre, datos in (
            ("servicio.detalle", {}), ("servicio.conversacion", {}), ("servicio.comentar", {"texto": "x"}),
            ("servicio.asignar", {"asignado": self.beto.pk}), ("servicio.cambiar_prioridad", {"prioridad": "alta"}),
            ("servicio.cambiar_estado", {"estado": self.e["proceso"].pk}), ("servicio.reabrir", {}),
            ("servicio.editar", {"asunto": "x"}),
        ):  # fmt: skip
            with self.subTest(nombre), self.assertRaises(acciones.NoEncontrado):
                self.correr(nombre, self.beto, {"id": ajeno.pk, **datos})
        self.assertEqual(self.correr("servicio.listado", self.beto).salida["total"], 0)

    def test_lo_suyo_si_y_el_jefe_todo(self):
        suyo = self.ticket(asignado=self.beto)
        self.ticket(asignado=self.carla)
        filas = self.correr("servicio.listado", self.beto).salida["tickets"]
        self.assertEqual([f["id"] for f in filas], [suyo.pk])
        self.assertEqual(self.correr("servicio.listado", self.jefa).salida["total"], 2)

    @override_settings(DJANGOM={**AJUSTES, "SERVICIO_ALCANCE_POR_ASIGNADO": False})
    def test_el_ajuste_lo_apaga(self):
        self.ticket(asignado=self.carla)
        self.assertEqual(self.correr("servicio.listado", self.beto).salida["total"], 1)

    def test_pasarlo_a_otro_lo_deja_de_ver(self):
        t = self.ticket(asignado=self.beto)
        self.correr("servicio.asignar", self.beto, {"id": t.pk, "asignado": self.carla.pk})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("servicio.detalle", self.beto, {"id": t.pk})

    def test_indicadores_solo_de_lo_visible(self):
        self.ticket(asignado=self.beto)
        self.ticket(asignado=self.carla)
        self.assertEqual(self.correr("servicio.indicadores", self.beto, {"atajo": "este_mes"}).salida["creados"], 1)
        self.assertEqual(self.correr("servicio.indicadores", self.jefa).salida["creados"], 2)


class LecturaTests(Base):
    def setUp(self):
        self.t = self.ticket(descripcion="Descripción", asignado=self.lector)
        servicios.comentar(self.t, self.jefa, "NOTA-INTERNA")
        servicios.comentar(self.t, self.jefa, "Respuesta pública", publico=True)

    def textos(self, salida):
        return [c["texto"] for c in salida["comentarios"]]

    def test_la_via_externa_nunca_devuelve_lo_interno(self):
        for usuario in (self.lector, self.jefa):
            with self.subTest(usuario.username):
                hecho = self.correr("servicio.conversacion", usuario, {"id": self.t.pk})
                self.assertEqual(self.textos(hecho.salida), ["Respuesta pública"])
                self.assertNotIn("NOTA-INTERNA", str(hecho.salida))
                self.assertEqual(hecho.salida["descripcion"], "Descripción")
                self.assertTrue(Ejecucion.objects.get(pk=hecho.ejecucion).contaminado)

    def test_detalle_segun_el_permiso(self):
        lector = self.correr("servicio.detalle", self.lector, {"id": self.t.pk}).salida
        self.assertEqual(self.textos(lector), ["Respuesta pública"])
        self.assertEqual(
            self.textos(self.correr("servicio.detalle", self.jefa, {"id": self.t.pk}).salida),
            ["NOTA-INTERNA", "Respuesta pública"],
        )

    def test_el_historial_no_filtra_lo_interno(self):
        salida = self.correr(
            "auditoria.historial", self.jefa, {"objeto": "djangom_servicio.ticket", "id": str(self.t.pk)}
        ).salida
        self.assertNotIn("NOTA-INTERNA", str(salida))

    def test_leer_lo_contaminado_marca_y_lo_limpio_no(self):
        limpio = self.ticket(asignado=self.beto)
        ejecucion = self.correr("servicio.detalle", self.beto, {"id": limpio.pk}).ejecucion
        self.assertFalse(Ejecucion.objects.get(pk=ejecucion).contaminado)
        ejecucion = self.correr("servicio.listado", self.beto).ejecucion
        self.assertFalse(Ejecucion.objects.get(pk=ejecucion).contaminado)
        ejecucion = self.correr("servicio.detalle", self.jefa, {"id": self.t.pk}).ejecucion
        self.assertTrue(Ejecucion.objects.get(pk=ejecucion).contaminado)
        externo = servicios.crear(self.jefa, {"contacto": self.cliente, "asunto": "x"}, externo=True)
        ejecucion = self.correr("servicio.listado", self.jefa, {"contacto": externo.contacto_id}).ejecucion
        self.assertTrue(Ejecucion.objects.get(pk=ejecucion).contaminado)

    def test_listado_con_filtros_de_la_vista(self):
        otro = self.ticket(asunto="Pantalla rota", prioridad="urgente", asignado=self.beto)
        Ticket.objects.filter(pk=otro.pk).update(vence_resolucion=self.hace_horas(1))
        filtrado = self.correr("servicio.listado", self.jefa, {"prioridad": "urgente"}).salida
        self.assertEqual([f["id"] for f in filtrado["tickets"]], [otro.pk])
        self.assertTrue(filtrado["tickets"][0]["vencido"])
        self.assertEqual(self.correr("servicio.listado", self.jefa, {"q": "pantalla"}).salida["total"], 1)
        self.assertEqual(self.correr("servicio.listado", self.jefa, {"vencidos": True}).salida["total"], 1)
        self.assertEqual(self.correr("servicio.listado", self.jefa, {"asignado": str(self.beto.pk)}).salida["total"], 1)
        self.assertEqual(self.correr("servicio.listado", self.jefa, {"grupo": "finales"}).salida["total"], 0)
        self.assertEqual(self.correr("servicio.listado", self.jefa, {"atajo": "este_mes"}).salida["total"], 2)
        self.assertEqual(self.correr("servicio.listado", self.jefa, {"q": "NOTA-INTERNA"}).salida["total"], 0)

    def test_catalogos(self):
        grupos = [e["grupo"] for e in self.correr("servicio.estados", self.lector).salida["estados"]]
        self.assertEqual(grupos, ["abierto", "proceso", "espera", "resuelto", "cerrado"])
        self.assertEqual(len(self.correr("servicio.politicas", self.lector).salida["politicas"]), 4)
        Categoria.objects.create(nombre="Garantía")
        self.assertEqual(self.correr("servicio.categorias", self.lector).salida["categorias"][0]["nombre"], "Garantía")
        personas = {p["id"] for p in self.correr("servicio.asignables", self.jefa).salida["personas"]}
        self.assertIn(self.lector.pk, personas)
        self.assertNotIn(self.sin_rol.pk, personas)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("servicio.asignables", self.lector)
