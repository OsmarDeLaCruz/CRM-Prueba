"""djangom.automatizaciones: nuevo, fase 3 de plataforma, fase A (docs/automatizaciones.md).

Sin proyecto de origen (incubación). Lo que cuidan las pruebas sale del diseño: un evento del outbox dispara la regla
una sola vez aunque se procese dos veces; la regla corre como su cuenta de servicio por la vía «automatizacion», así
que el permiso del rol y el alcance de agentes la frenan igual que a MCP; una cadena de reglas se corta en la
profundidad máxima y una regla no se dispara con lo suyo salvo que se marque.
"""

import io
from datetime import timedelta
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from djangom import acciones, permisos
from djangom.acciones import paridad
from djangom.acciones.models import Ejecucion, Resultado
from djangom.automatizaciones import acciones as acciones_autom
from djangom.automatizaciones import motor, servicios, tareas
from djangom.automatizaciones.condiciones import ErrorDeRegla, cumple, leer, sustituir
from djangom.automatizaciones.models import Avance, EjecucionDeRegla, Estado, PasoEjecutado, Regla
from djangom.conf import ajuste
from djangom.permisos import registro as registro_permisos
from tests.app_prueba.models import Ficha
from tests.paginas import recorrer
from tests.test_acciones import Base

CONTRATO = {
    "automatizaciones.activar": ("configuracion", "automatizaciones.administrar"),
    "automatizaciones.aprobaciones": ("lee", "avisos.ver"),
    "automatizaciones.aprobar": ("escribe", "avisos.ver"),
    "automatizaciones.avisos": ("lee", "avisos.ver"),
    "automatizaciones.cancelar": ("escribe", "automatizaciones.editar"),
    "automatizaciones.catalogo": ("lee", "automatizaciones.administrar"),
    "automatizaciones.consumo_ia": ("lee", "automatizaciones.administrar"),
    "automatizaciones.crear": ("configuracion", "automatizaciones.administrar"),
    "automatizaciones.cuentas": ("lee", "automatizaciones.administrar"),
    "automatizaciones.detalle": ("lee", "automatizaciones.ver"),
    "automatizaciones.editar": ("configuracion", "automatizaciones.administrar"),
    "automatizaciones.ejecucion": ("lee", "automatizaciones.ver"),
    "automatizaciones.ejecuciones": ("lee", "automatizaciones.ver"),
    "automatizaciones.listar": ("lee", "automatizaciones.ver"),
    "automatizaciones.marcar_leido": ("escribe", "avisos.ver"),
    "automatizaciones.pausar": ("configuracion", "automatizaciones.administrar"),
    "automatizaciones.rechazar": ("escribe", "avisos.ver"),
    "automatizaciones.reintentar": ("escribe", "automatizaciones.editar"),
    "automatizaciones.rotar_webhook": ("configuracion", "automatizaciones.administrar"),
    # Fase G: el chatbot (acciones_chatbot.py).
    "automatizaciones.bot": ("lee", "automatizaciones.ver"),
    "automatizaciones.bots": ("lee", "automatizaciones.ver"),
    "automatizaciones.conocimiento": ("lee", "automatizaciones.ver"),
    "automatizaciones.crear_bot": ("configuracion", "automatizaciones.administrar"),
    "automatizaciones.editar_bot": ("configuracion", "automatizaciones.administrar"),
    "automatizaciones.crear_conocimiento": ("configuracion", "automatizaciones.administrar"),
    "automatizaciones.editar_conocimiento": ("configuracion", "automatizaciones.administrar"),
    "automatizaciones.borrar_conocimiento": ("destructiva", "automatizaciones.administrar"),
    "automatizaciones.conversaciones": ("lee", "automatizaciones.editar"),
    "automatizaciones.conversacion": ("lee", "automatizaciones.editar"),
    "automatizaciones.enviar_a_bot": ("escribe", "automatizaciones.editar"),
    "automatizaciones.responder_como_humano": ("escribe", "automatizaciones.editar"),
    "automatizaciones.tomar_conversacion": ("escribe", "automatizaciones.editar"),
    "automatizaciones.devolver_al_bot": ("escribe", "automatizaciones.editar"),
    "automatizaciones.cerrar_conversacion": ("escribe", "automatizaciones.editar"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_autom.SIN_ACCION), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in acciones.catalogo() if a.nombre.startswith("autom")}
        self.assertEqual(propias, CONTRATO)


class CondicionesTests(SimpleTestCase):
    variables = {
        "evento": {"object_id": "7", "salida": {"id": 7, "texto": "Pedido Norte", "total": "1500.00", "tags": ["a"]}},
        "pasos": [{"tipo": "accion", "salida": {"id": 9}}],
    }

    def c(self, campo, op, valor=None):
        return cumple({"todas": [{"campo": campo, "op": op, "valor": valor}]}, self.variables)

    def test_operadores(self):
        casos = [
            ("evento.salida.id", "=", 7, True), ("evento.salida.id", "=", "7", True),
            ("evento.salida.id", "!=", 8, True), ("evento.salida.total", ">", 1000, True),
            ("evento.salida.total", ">=", "1500", True), ("evento.salida.total", "<", 1000, False),
            ("evento.salida.total", "<=", 1500, True), ("evento.salida.texto", "contiene", "norte", True),
            ("evento.salida.tags", "contiene", "a", True), ("evento.salida.id", "en", [1, 7], True),
            ("evento.salida.id", "en", [1, 2], False), ("evento.salida.nada", "existe", None, False),
            ("evento.salida.nada", "existe", False, True), ("pasos.0.salida.id", "existe", True, True),
            ("evento.salida.nada", "=", None, False),
        ]  # fmt: skip
        for campo, op, valor, esperado in casos:
            with self.subTest(campo=campo, op=op, valor=valor):
                self.assertIs(self.c(campo, op, valor), esperado)

    def test_todas_y_alguna_anidadas(self):
        si = {"campo": "evento.salida.id", "op": "=", "valor": 7}
        no = {"campo": "evento.salida.id", "op": "=", "valor": 8}
        self.assertTrue(cumple({"alguna": [no, si]}, self.variables))
        self.assertFalse(cumple({"todas": [si, no]}, self.variables))
        self.assertTrue(cumple({"todas": [si, {"alguna": [no, si]}]}, self.variables))
        self.assertTrue(cumple({}, self.variables))

    def test_comparar_tipos_que_no_se_comparan(self):
        with self.assertRaisesMessage(ErrorDeRegla, "No se puede comparar"):
            self.c("evento.salida.tags", ">", 3)

    def test_variables_por_ruta(self):
        self.assertEqual(sustituir({"id": "{{evento.salida.id}}"}, self.variables), {"id": 7})
        self.assertEqual(sustituir("Ficha {{ evento.object_id }} y {{pasos.0.salida.id}}", self.variables),
                         "Ficha 7 y 9")  # fmt: skip
        self.assertEqual(leer(self.variables, "evento.salida.tags.0"), "a")
        with self.assertRaisesMessage(ErrorDeRegla, "{{evento.salida.nada}} no existe"):
            sustituir(["{{evento.salida.nada}}"], self.variables)
        # Sin eval ni plantillas: lo que no es un marcador de ruta queda como texto.
        self.assertEqual(sustituir("{{ __import__('os') }}", self.variables), "{{ __import__('os') }}")


class Motor(Base):
    """Cuentas de servicio: robot (edita fichas) y mirón (solo las ve). Jefa administra automatizaciones."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        # En Postgres el defecto es encolar en Procrastinate; las pruebas corren en línea en cualquier base, salvo las
        # que piden AUTOMATIZACIONES_EN_LINEA=False.
        en_linea = mock.patch.object(motor, "en_linea", lambda: bool(ajuste("AUTOMATIZACIONES_EN_LINEA", True)))
        en_linea.start()
        cls.addClassCleanup(en_linea.stop)
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.registrar_rol("robot", "Robot", {"fichas": "editar"})
        permisos.registrar_rol("miron", "Mirón", {"fichas": "ver"})
        permisos.registrar_rol("automatiza", "Automatiza", {"automatizaciones": "administrar", "fichas": "editar"})
        permisos.registrar_rol(
            "automatiza_corto", "Automatiza corto", {"automatizaciones": "administrar", "fichas": "ver"}
        )
        permisos.registrar_rol("operador", "Operador", {"automatizaciones": "editar"})
        permisos.registrar_rol("lector_autom", "Lector", {"automatizaciones": "ver"})
        super().setUpTestData()
        cls.robot = acciones.crear_cuenta_de_servicio("robot", "robot")
        cls.miron = acciones.crear_cuenta_de_servicio("miron", "miron")
        cls.jefa = cls.usuario("jefa", "automatiza")
        cls.corta = cls.usuario("corta", "automatiza_corto")
        cls.operador = cls.usuario("operador", "operador")
        cls.lector = cls.usuario("lector", "lector_autom")

    def regla(self, pasos=None, cuenta=None, evento="fichas.creada", **campos):
        pasos = pasos if pasos is not None else [self.paso_crear("Seguimiento de {{evento.salida.texto}}")]
        campos.setdefault("activa", True)
        return Regla.objects.create(
            nombre="Seguimiento", disparador_config={"evento": evento, **campos.pop("config", {})},
            pasos=pasos, cuenta=cuenta or self.robot, **campos,
        )  # fmt: skip

    def paso_crear(self, titulo):
        return {"tipo": "accion", "accion": "fichas.crear", "datos": {"titulo": titulo, "linea_id": self.linea.pk}}


class DisparoTests(Motor):
    def test_un_evento_dispara_la_regla_y_corre_su_accion(self):
        regla = self.regla([self.paso_crear("Seguimiento de {{evento.salida.texto}} #{{evento.object_id}}")])
        ficha = self.crear("Nueva").valor
        resumen = motor.procesar_eventos()
        self.assertEqual(resumen["disparos"], 1)
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual((ejecucion.estado, ejecucion.error, ejecucion.profundidad), (Estado.HECHA, "", 1))
        self.assertEqual(ejecucion.clave_disparo, f"evento:{ejecucion.evento_id}")
        paso = PasoEjecutado.objects.get(ejecucion=ejecucion)
        bitacora = paso.accion_ejecucion
        self.assertEqual((bitacora.accion, bitacora.via, bitacora.usuario, bitacora.resultado),
                         ("fichas.crear", "automatizacion", self.robot, Resultado.OK))  # fmt: skip
        self.assertEqual(bitacora.token_id, motor.token_de(ejecucion))
        nueva = Ficha.objects.get(titulo=f"Seguimiento de Nueva #{ficha.pk}")
        self.assertEqual(nueva.responsable, self.robot)
        # El evento de la ficha que creó la regla no la vuelve a disparar: no es `se_dispara_con_lo_propio`.
        motor.procesar_eventos()
        self.assertEqual(EjecucionDeRegla.objects.count(), 1)

    def test_patron_filtro_y_activacion(self):
        otra = self.regla(evento="fichas.*", config={"filtro": {"todas": [
            {"campo": "evento.salida.texto", "op": "=", "valor": "Importante"}]}})  # fmt: skip
        pausada = self.regla(evento="fichas.*", activa=False)
        self.crear("Cualquiera")
        self.crear("Importante")
        motor.procesar_eventos()
        self.assertEqual(EjecucionDeRegla.objects.filter(regla=otra).count(), 1)
        self.assertFalse(EjecucionDeRegla.objects.filter(regla=pausada).exists())

    def test_procesar_dos_veces_no_duplica(self):
        self.regla()
        self.crear()
        motor.procesar_eventos()
        motor.procesar_eventos()
        Avance.objects.update(ultimo_evento=0)  # aunque se pierda la marca, la unicidad (regla, evento) manda
        motor.procesar_eventos()
        self.assertEqual(EjecucionDeRegla.objects.count(), 1)
        self.assertEqual(Ficha.objects.filter(responsable=self.robot).count(), 1)
        avance = Avance.objects.get(lector=motor.LECTOR)
        self.assertGreater(avance.ultimo_evento, 0)

    def test_condicion_que_no_se_cumple_termina_hecha_sin_correr(self):
        regla = self.regla([
            {"tipo": "condicion", "todas": [{"campo": "evento.salida.texto", "op": "=", "valor": "Otra"}],
             "motivo": "No es la ficha que buscamos."},
            self.paso_crear("No debe salir"),
        ])  # fmt: skip
        self.crear("Nueva")
        motor.procesar_eventos()
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual((ejecucion.estado, ejecucion.error), (Estado.HECHA, "No es la ficha que buscamos."))
        self.assertEqual(list(ejecucion.pasos_ejecutados.values_list("tipo", "salida")),
                         [("condicion", {"cumple": False})])  # fmt: skip
        self.assertFalse(Ficha.objects.filter(titulo="No debe salir").exists())

    def test_condiciones_de_la_regla(self):
        regla = self.regla(condiciones={"todas": [{"campo": "evento.salida.texto", "op": "contiene", "valor": "vip"}]})
        self.crear("Normal")
        motor.procesar_eventos()
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual(
            (ejecucion.estado, ejecucion.error), (Estado.HECHA, "No se cumplen las condiciones de la regla.")
        )
        self.assertFalse(ejecucion.pasos_ejecutados.exists())

    def test_variables_de_un_paso_anterior(self):
        regla = self.regla([
            self.paso_crear("Borrador"),
            {"tipo": "accion", "accion": "fichas.renombrar",
             "datos": {"id": "{{pasos.0.salida.id}}", "titulo": "Lista {{pasos.0.salida.id}}"}},
        ])  # fmt: skip
        self.crear()
        motor.procesar_eventos()
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual(ejecucion.estado, Estado.HECHA)
        creada = ejecucion.variables["pasos"][0]["salida"]["id"]
        self.assertEqual(Ficha.objects.get(pk=creada).titulo, f"Lista {creada}")

    def test_ruta_inexistente_es_error_claro(self):
        regla = self.regla([self.paso_crear("{{evento.salida.nada}}")])
        self.crear()
        motor.procesar_eventos()
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        self.assertIn("{{evento.salida.nada}} no existe", ejecucion.error)
        self.assertIsNone(ejecucion.pasos_ejecutados.get().accion_ejecucion)

    def test_pausada_despues_del_disparo_se_cancela(self):
        regla = self.regla()
        self.crear()
        with (
            override_settings(DJANGOM={"AUTOMATIZACIONES_EN_LINEA": False}),
            mock.patch.object(tareas, "encolar") as encolar,
            self.captureOnCommitCallbacks(execute=True),
        ):
            motor.procesar_eventos()
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        encolar.assert_called_once_with(ejecucion.pk)
        self.assertEqual(ejecucion.estado, Estado.PENDIENTE)
        Regla.objects.filter(pk=regla.pk).update(activa=False)
        self.assertEqual(motor.correr(ejecucion.pk).estado, Estado.CANCELADA)
        self.assertEqual(motor.correr(ejecucion.pk).intentos, 1)  # ya no estaba pendiente: no corre otra vez

    def test_comando(self):
        self.regla()
        self.crear()
        salida = io.StringIO()
        call_command("automatizaciones", "procesar", stdout=salida)
        self.assertIn("1 ejecuciones nuevas (en línea)", salida.getvalue())


class SeguridadTests(Motor):
    def test_cuenta_sin_permiso_queda_negada(self):
        regla = self.regla(cuenta=self.miron)
        self.crear()
        motor.procesar_eventos()
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        self.assertIn("negada", ejecucion.error)
        paso = ejecucion.pasos_ejecutados.get()
        self.assertEqual(paso.salida["resultado"], "negada")
        self.assertEqual((paso.accion_ejecucion.resultado, paso.accion_ejecucion.via), ("negada", "automatizacion"))

    @override_settings(DJANGOM={"ACCIONES_AGENTES": {
        "ver": ["*"], "mover": ["*"], "por_via": {"automatizacion": {"mover": ["actividades.*"]}}}})  # fmt: skip
    def test_alcance_de_agentes_por_via_automatizacion(self):
        regla = self.regla()
        self.crear()  # por la pantalla: el alcance no aplica
        motor.procesar_eventos()
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        self.assertIn("no está en lo que los agentes pueden mover por 'automatizacion'", ejecucion.error)

    def test_sin_cuenta_de_servicio_falla(self):
        regla = self.regla()
        Regla.objects.filter(pk=regla.pk).update(cuenta=self.captura)
        self.crear()
        motor.procesar_eventos()
        self.assertEqual(EjecucionDeRegla.objects.get(regla=regla).error, "La regla no tiene cuenta de servicio.")

    def test_cadena_infinita_se_corta_en_la_profundidad_maxima(self):
        # Título corto: «Seguimiento de …» anidado cinco veces pasa de los 80 de Ficha.titulo, y Postgres sí lo rechaza.
        regla = self.regla(pasos=[self.paso_crear("S {{evento.salida.texto}}")], se_dispara_con_lo_propio=True)
        self.crear("Origen")
        motor.procesar_eventos()
        estados = list(EjecucionDeRegla.objects.filter(regla=regla).order_by("pk").values_list("profundidad", "estado"))
        self.assertEqual(estados, [*[(n, Estado.HECHA) for n in range(1, 6)], (6, Estado.FALLIDA)])
        ultima = EjecucionDeRegla.objects.filter(regla=regla).order_by("-pk").first()
        self.assertIn("profundidad 6 pasa el tope de 5", ultima.error)
        self.assertEqual(Ficha.objects.filter(responsable=self.robot).count(), 5)

    @override_settings(DJANGOM={"AUTOMATIZACIONES_PROFUNDIDAD_MAX": 2})
    def test_cadena_entre_dos_reglas(self):
        a = self.regla()
        b = self.regla()
        self.crear()
        motor.procesar_eventos()
        # Cada una se dispara con lo de la otra (no es lo propio): la cadena sigue hasta el tope.
        self.assertEqual(EjecucionDeRegla.objects.filter(estado=Estado.HECHA).count(), 4)
        self.assertTrue(EjecucionDeRegla.objects.filter(profundidad=3, estado=Estado.FALLIDA).exists())
        self.assertEqual({a.pk, b.pk}, set(EjecucionDeRegla.objects.values_list("regla", flat=True)))

    def test_token_de_otra_via_no_se_hace_pasar_por_regla(self):
        regla = self.regla()
        self.crear(via="mcp", token_id=f"automatizacion:{regla.pk}:999")
        motor.procesar_eventos()
        self.assertEqual(EjecucionDeRegla.objects.get(regla=regla).profundidad, 1)


class AccionesTests(Motor):
    def datos(self, **cambios):
        return {
            "nombre": "Seguimiento", "cuenta_id": self.robot.pk, "disparador": {"evento": "fichas.creada"},
            "pasos": [self.paso_crear("Seguimiento de {{evento.salida.texto}}")], **cambios,
        }  # fmt: skip

    def test_crear_activar_editar_pausar(self):
        hecho = acciones.ejecutar("automatizaciones.crear", self.jefa, self.datos(), via="mcp")
        regla = Regla.objects.get(pk=hecho.valor.pk)
        self.assertEqual((regla.activa, regla.creada_por, regla.disparador_tipo), (False, self.jefa, "evento"))
        self.assertEqual(regla.disparador_config, {"evento": "fichas.creada"})
        acciones.ejecutar("automatizaciones.activar", self.jefa, {"id": regla.pk})
        acciones.ejecutar("automatizaciones.editar", self.jefa, {"id": regla.pk, "nombre": "Otro"})
        regla.refresh_from_db()
        self.assertEqual((regla.activa, regla.nombre, regla.version), (True, "Otro", 2))
        self.assertIsNotNone(regla.activa_desde)
        acciones.ejecutar("automatizaciones.pausar", self.jefa, {"id": regla.pk})
        regla.refresh_from_db()
        self.assertFalse(regla.activa)
        self.assertEqual(Ejecucion.objects.get(accion="automatizaciones.crear").via, "mcp")

    def test_validaciones_al_crear(self):
        malos = {
            "accion inexistente": (self.datos(pasos=[{"tipo": "accion", "accion": "no.existe"}]), acciones.ReglaDeNegocio),
            "cuenta de persona": (self.datos(cuenta_id=self.captura.pk), acciones.ReglaDeNegocio),
            "operador raro": (self.datos(condiciones={"todas": [{"campo": "x", "op": "~", "valor": 1}]}),
                              acciones.EntradaInvalida),
            "sin pasos": (self.datos(pasos=[]), acciones.EntradaInvalida),
            "disparador de otra fase": (self.datos(disparador={"tipo": "programado", "evento": "x"}),
                                        acciones.EntradaInvalida),
            "paso desconocido": (self.datos(pasos=[{"tipo": "ia"}]), acciones.EntradaInvalida),
        }  # fmt: skip
        for caso, (datos, error) in malos.items():
            with self.subTest(caso), self.assertRaises(error):
                acciones.ejecutar("automatizaciones.crear", self.jefa, datos)
        self.assertFalse(Regla.objects.exists())

    def test_no_se_arma_una_regla_con_mas_poder_que_el_propio(self):
        """Quien administra automatizaciones pero solo ve fichas no hace correr «fichas.crear» como el robot."""
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "tiene «editar» en fichas y tú «ver»"):
            acciones.ejecutar("automatizaciones.crear", self.corta, self.datos())
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "tu rol no permite fichas.crear"):
            acciones.ejecutar("automatizaciones.crear", self.corta, self.datos(cuenta_id=self.miron.pk))
        self.assertFalse(Regla.objects.exists())
        regla = self.regla()
        with self.assertRaises(acciones.ReglaDeNegocio):
            acciones.ejecutar("automatizaciones.editar", self.corta, {"id": regla.pk, "nombre": "Otro"})
        regla.refresh_from_db()
        self.assertEqual(regla.nombre, "Seguimiento")

    def test_un_paso_solo_de_personas_se_niega_al_guardar(self):
        """Juez tanda 2b: un paso «web.cambiar_contrasena» (CUENTA_PROPIA) daba ValueError «Módulo sin registrar: 'cuenta'»."""
        datos = self.datos(pasos=[{"tipo": "accion", "accion": "web.cambiar_contrasena"}])
        for usuario in (self.corta, self.jefa):
            with self.subTest(usuario.username), self.assertRaisesMessage(acciones.ReglaDeNegocio, "solo la hace una persona"):
                acciones.ejecutar("automatizaciones.crear", usuario, datos)
        self.assertFalse(Regla.objects.exists())

    def test_una_cuenta_administradora_solo_la_asigna_quien_administra(self):
        poderosa = acciones.crear_cuenta_de_servicio("poderosa", "robot")
        poderosa.is_superuser = True
        poderosa.save(update_fields=["is_superuser"])
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "solo una persona administradora la asigna"):
            acciones.ejecutar("automatizaciones.crear", self.jefa, self.datos(cuenta_id=poderosa.pk))

    def test_permisos(self):
        for usuario in (self.captura, self.operador, self.lector):
            with self.subTest(usuario.username), self.assertRaises(acciones.SinPermiso):
                acciones.ejecutar("automatizaciones.crear", usuario, self.datos())
        regla = self.regla()
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("automatizaciones.editar", self.lector, {"id": regla.pk, "nombre": "x"})
        lista = acciones.ejecutar("automatizaciones.listar", self.lector, {"activa": True}).salida
        self.assertEqual((lista["total"], lista["reglas"][0]["id"]), (1, regla.pk))
        detalle = acciones.ejecutar("automatizaciones.detalle", self.lector, {"id": regla.pk}).salida
        self.assertEqual(detalle["pasos"], regla.pasos)

    def test_listar_pagina(self):
        self.regla()
        self.regla()
        recorrer(self, "automatizaciones.listar", self.lector, {}, "reglas")

    def test_reintentar_una_fallida(self):
        regla = self.regla(cuenta=self.miron)
        self.crear()
        motor.procesar_eventos()
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        acciones.ejecutar("automatizaciones.editar", self.jefa, {"id": regla.pk, "cuenta_id": self.robot.pk})
        with self.captureOnCommitCallbacks(execute=True):
            acciones.ejecutar("automatizaciones.reintentar", self.operador, {"id": ejecucion.pk})
        ejecucion.refresh_from_db()
        self.assertEqual((ejecucion.estado, ejecucion.intentos, ejecucion.error), (Estado.HECHA, 2, ""))
        self.assertEqual(ejecucion.pasos_ejecutados.count(), 2)  # el fallido y el bueno, los dos en el historial
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Solo se reintenta una ejecución fallida"):
            acciones.ejecutar("automatizaciones.reintentar", self.operador, {"id": ejecucion.pk})

    def test_historial(self):
        regla = self.regla()
        self.crear()
        motor.procesar_eventos()
        hoy = timezone.localdate(EjecucionDeRegla.objects.get().creada)  # el mes del CRM, no el de UTC
        lista = acciones.ejecutar("automatizaciones.ejecuciones", self.lector,
                                  {"regla": regla.pk, "mes": hoy.strftime("%Y-%m")}).salida  # fmt: skip
        self.assertEqual((lista["total"], lista["ejecuciones"][0]["estado"]), (1, "hecha"))
        vacia = acciones.ejecutar("automatizaciones.ejecuciones", self.lector, {"estado": "fallida"}).salida
        self.assertEqual(vacia["total"], 0)
        with self.assertRaises(acciones.EntradaInvalida):
            acciones.ejecutar("automatizaciones.ejecuciones", self.lector, {"mes": "2026-10", "desde": "2026-10-01"})
        una = acciones.ejecutar("automatizaciones.ejecucion", self.lector, {"id": lista["ejecuciones"][0]["id"]}).salida
        self.assertEqual(una["pasos"][0]["tipo"], "accion")
        self.assertIsNotNone(una["pasos"][0]["accion_ejecucion"])


class RobustezTests(Motor):
    """Lo que encontró el consejo en la fase A: un evento venenoso, un worker muerto y datos de otros módulos."""

    def test_nan_no_es_numero(self):
        """Antes: InvalidOperation fuera de ErrorDeRegla. Ahora es un error de regla claro, que el lector registra."""
        with self.assertRaisesMessage(ErrorDeRegla, "No se puede comparar x"):
            cumple({"todas": [{"campo": "x", "op": ">", "valor": 5}]}, {"x": "nan"})

    def test_un_evento_venenoso_no_detiene_el_lector(self):
        filtro = {"todas": [{"campo": "evento.salida.texto", "op": ">", "valor": 5}]}
        regla = self.regla(config={"filtro": filtro})
        self.crear("nan")
        self.crear("10")
        motor.procesar_eventos()
        self.assertEqual(EjecucionDeRegla.objects.filter(regla=regla).count(), 1)
        self.assertGreater(Avance.objects.get().ultimo_evento, 0)

    def test_una_corriendo_colgada_se_retoma_sin_repetir_lo_hecho(self):
        regla = self.regla()
        self.crear("Nueva")
        with override_settings(DJANGOM={"AUTOMATIZACIONES_EN_LINEA": False}), mock.patch.object(motor, "despachar"):
            motor.procesar_eventos()
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        EjecucionDeRegla.objects.filter(pk=ejecucion.pk).update(
            estado=Estado.CORRIENDO, iniciada=timezone.now() - timedelta(hours=1)
        )
        motor.procesar_eventos()
        ejecucion.refresh_from_db()
        self.assertEqual(ejecucion.estado, Estado.HECHA)
        self.assertEqual(Ficha.objects.filter(titulo__startswith="Seguimiento").count(), 1)

    def test_con_ver_no_se_leen_los_datos_de_la_ejecucion(self):
        regla = self.regla()
        self.crear("Secreta")
        motor.procesar_eventos()
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        vista = acciones.ejecutar("automatizaciones.ejecucion", self.lector, {"id": ejecucion.pk}).salida
        self.assertIsNone(vista["variables"])
        self.assertTrue(all(p["entrada"] is None and p["salida"] is None for p in vista["pasos"]))
        completa = acciones.ejecutar("automatizaciones.ejecucion", self.jefa, {"id": ejecucion.pk}).salida
        self.assertEqual(completa["variables"]["evento"]["salida"]["texto"], "Secreta")


class ProcrastinateTests(Motor):
    def test_el_trabajo_se_encola(self):
        import procrastinate
        from procrastinate.testing import InMemoryConnector

        conector = InMemoryConnector()
        app = procrastinate.App(connector=conector)
        app.add_tasks_from(tareas.crear_blueprint(), namespace=tareas.NAMESPACE)
        self.assertIn(tareas.TAREA_PROCESAR, app.tasks)
        self.assertTrue(app.periodic_registry.periodic_tasks)
        regla = self.regla()
        ejecucion = EjecucionDeRegla.objects.create(regla=regla, clave_disparo="prueba")
        with app.open():
            tareas.encolar(ejecucion.pk, app=app)
            tareas.encolar(ejecucion.pk, app=app)  # el candado por ejecución no deja dos en cola
        trabajos = list(conector.jobs.values())
        self.assertEqual(len(trabajos), 1)
        self.assertEqual(
            (trabajos[0]["task_name"], trabajos[0]["args"]), (tareas.TAREA_CORRER, {"ejecucion_id": ejecucion.pk})
        )
