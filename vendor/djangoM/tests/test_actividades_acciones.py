"""djangom.actividades por acciones: paridad con la UI (fase 1 de plataforma, nuevo).

Sin proyecto de origen: lo que una persona hace en la agenda lo hace un agente por `acciones.ejecutar`, con el mismo
permiso, el mismo alcance «solo las mías», las mismas reglas de los formularios (no agendar al pasado, responsable
válido) y los mismos filtros de la agenda. Cada escritura deja su Ejecucion con la vía y su Evento.
"""

from datetime import time, timedelta
from pathlib import Path

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from djangom import acciones, permisos
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.actividades import acciones as acciones_actividades
from djangom.actividades import servicios, vistas
from djangom.actividades.formularios import ERROR_PASADO
from djangom.actividades.models import Actividad, Estado
from tests.paginas import recorrer
from tests.test_actividades import Base

pantallas = override_settings(ROOT_URLCONF="tests.actividades_urls", LOGIN_URL="/entrar/")

CONTRATO = {
    "actividades.agenda": ("lee", "actividades.ver"),
    "actividades.cancelar": ("destructiva", "actividades.editar"),
    "actividades.completar": ("escribe", "actividades.editar"),
    "actividades.crear": ("escribe", "actividades.editar"),
    "actividades.del_objeto": ("lee", "actividades.ver"),
    "actividades.detalle": ("lee", "actividades.ver"),
    "actividades.editar": ("escribe", "actividades.editar"),
    "actividades.reprogramar": ("escribe", "actividades.editar"),
    "actividades.responsables": ("lee", "actividades.editar"),
    "actividades.tipos": ("lee", "actividades.ver"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_actividades.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        self.assertEqual(paridad.escrituras_directas(Path(vistas.__file__), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {
            a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("actividades.")
        }
        self.assertEqual(propias, CONTRATO)


class EscrituraTests(Base):
    def correr(self, nombre, usuario, datos):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)
        return ejecucion

    def test_crear_sobre_un_registro(self):
        ref = servicios.ref_de(self.cliente)
        datos = {"titulo": "Llamar", "vence": self.hoy.isoformat(), "hora": "10:30", "objeto": ref}
        hecho = self.correr("actividades.crear", self.ana, {**datos, "responsable": self.beto.pk})
        a = hecho.valor
        self.assertEqual(
            (a.responsable, a.creada_por, a.objeto, a.hora), (self.beto, self.ana, self.cliente, time(10, 30))
        )
        self.assertEqual(self.bitacora(hecho, "actividades.creada").object_id, str(a.pk))
        self.assertEqual(hecho.salida["id"], a.pk)

    def test_el_responsable_ve_el_modulo_y_la_fila_del_objeto(self):
        """T1-13, cimejal ccbb83b y 074ab24: agendar o reasignar dejaba a cargo a quien no veía el registro."""
        from djangom.permisos import registro as registro_permisos
        from tests.app_prueba.models import Persona

        self.addCleanup(registro_permisos.restaurar, registro_permisos.copia())
        ref = servicios.ref_de(self.cliente)
        datos = {"titulo": "Llamar", "vence": self.hoy.isoformat(), "objeto": ref}
        suelta = self.correr("actividades.crear", self.ana, {**datos, "responsable": self.ana.pk}).valor
        beto = self.beto.pk
        permisos.registrar_alcance(Persona, lambda u, qs: qs.none() if u.pk == beto else qs)
        mensaje = "no ve el registro"
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, mensaje):
            self.correr("actividades.crear", self.ana, {**datos, "responsable": beto})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, mensaje):
            self.correr("actividades.editar", self.ana, {"id": suelta.pk, "responsable": beto})
        siguiente = {"titulo": "Otra", "vence": self.hoy.isoformat(), "responsable": beto}
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, mensaje):
            self.correr("actividades.completar", self.ana, {"id": suelta.pk, "siguiente": siguiente})
        registro_permisos.alcances.clear()
        permisos.registrar_modulo("personas", "Personas", modelos=[Persona])  # nadie tiene el módulo
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, mensaje):
            self.correr("actividades.crear", self.ana, {**datos, "responsable": beto})
        self.correr("actividades.crear", self.ana, {"titulo": "Suelta", "vence": str(self.hoy), "responsable": beto})
        self.assertEqual(Actividad.objects.filter(responsable_id=beto).count(), 1)

    def test_nadie_se_asigna_lo_de_un_modulo_que_no_ve(self):
        """Auditoría 2026-11-08 (consejo sobre T1-13): sin responsable, o con el propio, `_responsable` no revisaba
        `ve_el_objeto`; crear solo exige la fila, y en un modelo sin alcance todas las filas se ven. Así uno se
        asignaba actividades de un módulo ajeno."""
        from djangom.permisos import registro as registro_permisos
        from tests.app_prueba.models import Persona

        self.addCleanup(registro_permisos.restaurar, registro_permisos.copia())
        ref = servicios.ref_de(self.cliente)
        datos = {"titulo": "Llamar", "vence": self.hoy.isoformat()}
        suelta = self.correr("actividades.crear", self.ana, {**datos, "objeto": ref}).valor
        permisos.registrar_modulo("personas", "Personas", modelos=[Persona])  # nadie tiene el módulo
        mensaje = "no ve el registro"
        for responsable in ({}, {"responsable": self.ana.pk}):
            with self.subTest(responsable), self.assertRaisesMessage(acciones.ReglaDeNegocio, mensaje):
                self.correr("actividades.crear", self.ana, {**datos, "objeto": ref, **responsable})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, mensaje):
            self.correr("actividades.editar", self.ana, {"id": suelta.pk, "responsable": self.ana.pk})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, mensaje):
            self.correr("actividades.completar", self.ana, {"id": suelta.pk, "siguiente": datos})
        self.assertEqual(Actividad.objects.count(), 1)

    def test_un_modelo_sin_modulo_solo_lo_toma_el_administrador(self):
        """Auditoría 2026-11-08 (consejo sobre T1-13): `ve_el_objeto` fallaba abierto con un modelo sin módulo
        declarado y dejaba la fila como única revisión; adjuntos ya lo cierra al administrador (T1-01)."""
        from django.contrib.auth import get_user_model

        from djangom.permisos import registro as registro_permisos
        from tests.app_prueba.models import Persona

        self.addCleanup(registro_permisos.restaurar, registro_permisos.copia())
        registro_permisos.modelos.pop(permisos._registro._llave_modelo(Persona))
        self.assertIsNone(permisos.modulo_del_modelo(Persona))
        self.assertFalse(servicios.ve_el_objeto(self.ana, self.cliente))
        raiz = get_user_model().objects.create_superuser("raiz", "raiz@ejemplo.test")
        self.assertTrue(servicios.ve_el_objeto(raiz, self.cliente))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no ve el registro"):
            self.correr("actividades.crear", self.ana,
                        {"titulo": "X", "vence": str(self.hoy), "objeto": servicios.ref_de(self.cliente)})  # fmt: skip

    def test_el_select_solo_ofrece_a_quien_ve_el_objeto(self):
        """Auditoría 2026-11-08 (T1-13): la acción rechazaba al responsable que no ve el registro, pero el select del
        alta, la edición y el siguiente paso lo seguían ofreciendo; elegirlo daba un error al guardar."""
        from djangom.actividades.formularios import ActividadForm, CompletarForm
        from djangom.permisos import registro as registro_permisos
        from tests.app_prueba.models import Persona

        self.addCleanup(registro_permisos.restaurar, registro_permisos.copia())
        beto = self.beto.pk
        datos = {"titulo": "Llamar", "vence": self.hoy.isoformat(), "objeto": servicios.ref_de(self.cliente)}
        actividad = self.correr("actividades.crear", self.ana, {**datos, "responsable": self.ana.pk}).valor
        suelta = ActividadForm(usuario=self.ana).fields["responsable"].queryset
        self.assertIn(beto, suelta.values_list("pk", flat=True))
        permisos.registrar_alcance(Persona, lambda u, qs: qs.none() if u.pk == beto else qs)
        for form, campo in (
            (ActividadForm(usuario=self.ana, objeto=self.cliente), "responsable"),
            (ActividadForm(instance=actividad, usuario=self.ana), "responsable"),
            (CompletarForm(actividad=actividad, usuario=self.ana), "sig_responsable"),
        ):
            with self.subTest(type(form).__name__):
                self.assertNotIn(beto, form.fields[campo].queryset.values_list("pk", flat=True))
        self.assertIn(beto, ActividadForm(usuario=self.ana).fields["responsable"].queryset.values_list("pk", flat=True))

    def test_crear_con_las_reglas_del_formulario(self):
        ayer = (self.hoy - timedelta(1)).isoformat()
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, ERROR_PASADO):
            self.correr("actividades.crear", self.ana, {"titulo": "Tarde", "vence": ayer})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Ese responsable no existe"):
            self.correr("actividades.crear", self.ana, {"titulo": "X", "vence": str(self.hoy), "responsable": 99999})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Tipo de actividad desconocido"):
            self.correr("actividades.crear", self.ana, {"titulo": "X", "vence": str(self.hoy), "tipo": "fax"})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("actividades.crear", self.ana, {"titulo": "X", "vence": str(self.hoy), "estado": "hecha"})
        ref = f"app_prueba.persona:{self.cliente.pk + 999}"
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("actividades.crear", self.ana, {"titulo": "X", "vence": str(self.hoy), "objeto": ref})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("actividades.crear", self.lalo, {"titulo": "X", "vence": str(self.hoy)})
        self.assertFalse(Actividad.objects.exists())

    def test_editar_solo_lo_que_viene(self):
        a = self.act(-2, "Atrasada", hora=time(9, 0), notas="Nota")
        hecho = self.correr("actividades.editar", self.ana, {"id": a.pk, "titulo": "Atrasada, urgente"})
        a.refresh_from_db()
        self.assertEqual(
            (a.titulo, a.vence, a.hora, a.notas), ("Atrasada, urgente", self.hoy - timedelta(2), time(9, 0), "Nota")
        )
        self.bitacora(hecho, "actividades.editada")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, ERROR_PASADO):
            self.correr("actividades.editar", self.ana, {"id": a.pk, "vence": str(self.hoy - timedelta(5))})
        de_beto = self.act(0, "De Beto", responsable=self.beto, creada_por=self.beto)
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("actividades.editar", self.ana, {"id": de_beto.pk, "titulo": "Mía"})

    def test_reprogramar_conserva_o_quita_la_hora(self):
        a = self.act(0, "Visita", hora=time(9, 0))
        manana = self.hoy + timedelta(1)
        hecho = self.correr("actividades.reprogramar", self.ana, {"id": a.pk, "vence": str(manana), "motivo": "Viaje"})
        self.assertEqual((hecho.valor.vence, hecho.valor.hora), (manana, time(9, 0)))
        self.bitacora(hecho, "actividades.reprogramada")
        hecho = self.correr("actividades.reprogramar", self.ana, {"id": a.pk, "vence": str(manana), "hora": None})
        self.assertIsNone(hecho.valor.hora)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, ERROR_PASADO):
            self.correr("actividades.reprogramar", self.ana, {"id": a.pk, "vence": str(self.hoy - timedelta(1))})

    def test_completar_con_siguiente_y_una_cerrada(self):
        a = servicios.crear(self.ana, titulo="Llamar", vence=self.hoy, objeto=self.cliente, responsable=self.beto)
        sig = {"titulo": "Enviar contrato", "vence": str(self.hoy + timedelta(1))}
        hecho = self.correr("actividades.completar", self.ana, {"id": a.pk, "resultado": "Ok", "siguiente": sig})
        siguiente = hecho.valor["siguiente"]
        self.assertEqual(
            (siguiente.anterior_id, siguiente.responsable, siguiente.objeto), (a.pk, self.beto, self.cliente)
        )
        self.assertEqual(hecho.salida["siguiente"]["id"], siguiente.pk)
        self.assertEqual(Actividad.objects.get(pk=a.pk).estado, Estado.HECHA)
        self.bitacora(hecho, "actividades.completada")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Esa actividad ya estaba cerrada."):
            self.correr("actividades.completar", self.ana, {"id": a.pk})
        self.assertEqual(Ejecucion.objects.order_by("-pk").first().resultado, Resultado.RECHAZADA)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("actividades.completar", self.lalo, {"id": siguiente.pk})

    def test_cancelar_y_lo_ajeno(self):
        a = self.act(1, "Visita")
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("actividades.cancelar", self.beto, {"id": a.pk})
        hecho = self.correr("actividades.cancelar", self.carla, {"id": a.pk, "motivo": "Cambió de planes"})
        a.refresh_from_db()
        self.assertEqual((a.estado, a.resultado, a.cerrada_por), (Estado.CANCELADA, "Cambió de planes", self.carla))
        self.bitacora(hecho, "actividades.cancelada")
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("actividades.cancelar", self.ana, {"id": a.pk})

    @pantallas
    def test_la_pantalla_pasa_por_el_ejecutor(self):
        a = self.act(0, "Llamar")
        self.client.force_login(self.ana)
        self.client.post(reverse("djangom_actividades:completar", args=[a.pk]))
        ejecucion = Ejecucion.objects.get(accion="actividades.completar")
        self.assertEqual((ejecucion.via, ejecucion.usuario, ejecucion.resultado), ("web", self.ana, Resultado.OK))


@pantallas
class LecturaTests(Base):
    def setUp(self):
        self.act(-2, "Llamada atrasada", tipo="llamada")
        self.act(0, "Visita de hoy", tipo="visita", hora=time(11, 30))
        self.act(1, "Correo de mañana", tipo="correo")
        self.act(0, "De Beto", responsable=self.beto, creada_por=self.beto)
        self.act(0, "Que Ana le pasó a Beto", responsable=self.beto)
        fuera = self.hoy.replace(day=1) + timedelta(days=70)
        self.lejana = Actividad.objects.create(
            titulo="Otro mes", vence=fuera, responsable=self.ana, creada_por=self.ana
        )
        servicios.completar(self.act(0, "Ya hecha"), self.ana)

    def por_vista(self, usuario, params):
        self.client.force_login(usuario)
        resp = self.client.get(reverse("djangom_actividades:agenda"), params)
        return {g.clave: [a.titulo for a in g.actividades] for g in resp.context["agenda"].grupos}

    def por_accion(self, usuario, datos):
        salida = acciones.ejecutar("actividades.agenda", usuario, datos, via="mcp").salida
        return {g["clave"]: [a["titulo"] for a in g["actividades"]] for g in salida["grupos"]}

    def test_agenda_da_lo_mismo_que_la_vista(self):
        casos = [
            (self.ana, {}, {}),
            (self.ana, {"responsable": "todas"}, {"responsable": "todas"}),
            (self.ana, {"responsable": str(self.beto.pk)}, {"responsable": self.beto.pk}),
            (self.carla, {"responsable": "todas"}, {"responsable": "todas"}),
            (self.carla, {"responsable": str(self.beto.pk)}, {"responsable": self.beto.pk}),
            (self.ana, {"tipo": "visita"}, {"tipo": "visita"}),
            (self.ana, {"periodo": "mes", "mes": f"{self.lejana.vence:%Y-%m}"}, {"mes": f"{self.lejana.vence:%Y-%m}"}),
            (self.ana, {"periodo": "rango", "desde": str(self.hoy)}, {"desde": str(self.hoy)}),
            (
                self.carla,
                {"responsable": "todas", "periodo": "este_mes"},
                {"responsable": "todas", "atajo": "este_mes"},
            ),
        ]
        for usuario, params, datos in casos:
            with self.subTest(usuario=usuario.username, params=params):
                self.assertEqual(self.por_accion(usuario, datos), self.por_vista(usuario, params))

    def test_agenda_con_tope_y_filtros_invalidos(self):
        salida = acciones.ejecutar("actividades.agenda", self.ana, {"limite": 1}).salida
        proximas = next(g for g in salida["grupos"] if g["clave"] == "proximas")
        self.assertEqual((len(proximas["actividades"]), proximas["total"], proximas["ocultas"]), (1, 2, 1))
        hoy = next(g for g in salida["grupos"] if g["clave"] == "hoy")["actividades"][0]
        self.assertEqual(
            (hoy["cuando"], hoy["hora"], hoy["responsable"]["nombre"]), ("Hoy · 11:30", "11:30", "Ana Ramírez")
        )
        with self.assertRaises(acciones.ReglaDeNegocio):
            acciones.ejecutar("actividades.agenda", self.ana, {"tipo": "fax"})
        with self.assertRaises(acciones.EntradaInvalida):
            acciones.ejecutar("actividades.agenda", self.ana, {"mes": "2026-01", "desde": "2026-01-01"})
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("actividades.agenda", self.nadie, {}, via="mcp")

    def test_detalle_con_seguimiento(self):
        a = servicios.crear(self.ana, titulo="Llamar", vence=self.hoy, objeto=self.cliente, notas="Antes de las 12")
        sig = servicios.completar(a, self.ana, "Hecho", siguiente={"titulo": "Visitar", "vence": self.hoy})
        salida = acciones.ejecutar("actividades.detalle", self.ana, {"id": a.pk}, via="mcp").salida
        self.assertEqual(
            (salida["estado"], salida["resultado"], salida["notas"]), ("hecha", "Hecho", "Antes de las 12")
        )
        self.assertEqual(salida["objeto"], {"ref": servicios.ref_de(self.cliente), "texto": "Cliente Uno"})
        self.assertEqual([s["id"] for s in salida["siguientes"]], [sig.pk])
        self.assertEqual(
            acciones.ejecutar("actividades.detalle", self.ana, {"id": sig.pk}).salida["anterior"]["id"], a.pk
        )
        de_beto = Actividad.objects.get(titulo="De Beto")
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("actividades.detalle", self.ana, {"id": de_beto.pk}, via="mcp")

    def test_del_objeto_como_la_ficha(self):
        a = servicios.crear(self.ana, titulo="Pendiente", vence=self.hoy, objeto=self.cliente)
        servicios.cancelar(servicios.crear(self.ana, titulo="Cancelada", vence=self.hoy, objeto=self.cliente), self.ana)
        datos = {"objeto": servicios.ref_de(self.cliente)}
        salida = acciones.ejecutar("actividades.del_objeto", self.ana, datos, via="mcp").salida
        self.assertEqual([p["id"] for p in salida["pendientes"]], [a.pk])
        self.assertEqual(([c["titulo"] for c in salida["cerradas"]], salida["total"]), (["Cancelada"], 1))
        self.assertEqual(acciones.ejecutar("actividades.del_objeto", self.beto, datos).salida["pendientes"], [])
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("actividades.del_objeto", self.ana, {"objeto": "app_prueba.persona:999999"})

    def test_paginas(self):
        for titulo in ("Uno", "Dos", "Tres"):
            servicios.crear(self.ana, titulo=titulo, vence=self.hoy, objeto=self.cliente)
        datos = {"objeto": servicios.ref_de(self.cliente)}
        recorrer(self, "actividades.del_objeto", self.ana, datos, "pendientes")
        recorrer(self, "actividades.responsables", self.ana, {}, "responsables")

    def test_tipos_y_responsables(self):
        tipos = acciones.ejecutar("actividades.tipos", self.lalo, via="mcp").salida
        self.assertEqual((tipos["defecto"], tipos["tipos"][0]), ("tarea", {"valor": "llamada", "etiqueta": "Llamada"}))
        salida = acciones.ejecutar("actividades.responsables", self.ana, via="mcp").salida
        self.assertIn({"id": self.beto.pk, "nombre": "Beto Ruiz"}, salida["responsables"])
        self.assertNotIn(self.nadie.pk, [p["id"] for p in salida["responsables"]])
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("actividades.responsables", self.lalo, via="mcp")
