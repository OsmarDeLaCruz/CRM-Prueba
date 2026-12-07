"""djangom.embudo por acciones: paridad con la UI (fase 1 de plataforma, nuevo).

Sin proyecto de origen: lo que una persona hace con una oportunidad en la lista, el tablero y el detalle lo hace un
agente por `acciones.ejecutar`, con el mismo permiso, el mismo alcance «solo mis oportunidades», las reglas de los
formularios (contacto activo y visible, motivo de pérdida activo, etapa de alta abierta) y los mismos filtros. Cada
escritura deja su Ejecucion con la vía y su Evento; el tablero mueve por la misma acción.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.contactos import servicios as contactos
from djangom.embudo import acciones as acciones_embudo
from djangom.embudo import consultas, indicadores, servicios, tablero, vistas, vistas_indicadores
from djangom.embudo.models import Etapa, MotivoPerdida, Oportunidad
from djangom.periodo import periodo_anio
from tests.app_prueba.models import Encargo
from tests.embudo_base import AJUSTES, Base

CONTRATO = {
    "embudo.crear": ("escribe", "embudo.editar"),
    "embudo.crear_documento": ("escribe", "embudo.editar"),
    "embudo.creador_de_documento": ("lee", "embudo.ver"),
    "embudo.detalle": ("lee", "embudo.ver"),
    "embudo.editar": ("escribe", "embudo.editar"),
    "embudo.enlazar_documento": ("escribe", "embudo.editar"),
    "embudo.etapa_inicial": ("lee", "embudo.ver"),
    "embudo.etapas": ("lee", "embudo.ver"),
    "embudo.ganar": ("escribe", "embudo.editar"),
    "embudo.indicadores": ("lee", "embudo.ver"),
    "embudo.lista": ("lee", "embudo.ver"),
    "embudo.motivos": ("lee", "embudo.ver"),
    "embudo.mover": ("escribe", "embudo.editar"),
    "embudo.perder": ("escribe", "embudo.editar"),
    "embudo.reabrir": ("escribe", "embudo.editar"),
    "embudo.tablero": ("lee", "embudo.ver"),
    "embudo.ultima_abierta": ("lee", "embudo.ver"),
}
ENCARGO = "tests.test_embudo_acciones.crear_encargo"


def crear_encargo(oportunidad, usuario):
    """La función de EMBUDO_CREAR_DOCUMENTO de las pruebas: un registro cualquiera hace de cotización."""
    return Encargo.objects.create(titulo=f"Cotización de {oportunidad}")


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_embudo.SIN_ACCION), [])

    def test_las_vistas_y_el_tablero_escriben_por_el_ejecutor(self):
        for modulo in (vistas, vistas_indicadores, tablero):
            with self.subTest(modulo.__name__):
                self.assertEqual(paridad.escrituras_directas(Path(modulo.__file__), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("embudo.")}
        self.assertEqual(propias, CONTRATO)


class AccionesBase(Base):
    def correr(self, nombre, usuario, datos=None, **extra):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp", **extra)

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)
        return ejecucion


class EscrituraTests(AccionesBase):
    def test_crear_con_todo_y_sin_etapa(self):
        persona = contactos.agregar_persona(self.cliente, self.jefe, {"nombre": "Luis Pérez"})
        datos = {
            "titulo": "Equipo para planta", "contacto": self.cliente.pk, "persona": persona.pk,
            "responsable": self.vendedor.pk, "monto": "85000.50", "probabilidad": 60,
            "cierre_estimado": "2026-11-30", "origen": "sitio", "notas": "Urgente",
        }  # fmt: skip
        hecho = self.correr("embudo.crear", self.vendedor, datos)
        o = hecho.valor
        self.assertEqual(
            (o.contacto, o.persona, o.responsable, o.monto, o.etapa, o.moneda, o.cierre_estimado),
            (self.cliente, persona, self.vendedor, Decimal("85000.50"), self.e["Nueva"], "MXN", date(2026, 11, 30)),
        )
        self.assertEqual(self.bitacora(hecho, "embudo.creada").object_id, str(o.pk))
        self.assertEqual(hecho.salida["id"], o.pk)

    def test_crear_con_las_reglas_del_formulario(self):
        base = {"titulo": "X", "contacto": self.cliente.pk}
        archivado = contactos.archivar(contactos.crear(self.jefe, {"tipo": "empresa", "nombre": "Cerrado"}), self.jefe)
        casos = [
            ({**base, "contacto": 99999}, "Elige un contacto activo"),
            ({**base, "contacto": archivado.pk}, "Elige un contacto activo"),
            ({**base, "persona": 99999}, "Esa persona no es de ese contacto"),
            ({**base, "responsable": 99999}, "Elige un responsable activo"),
            ({**base, "etapa": self.e["Ganada"].pk}, "Elige una etapa abierta y activa"),
            ({**base, "moneda": "EUR"}, "EUR"),
        ]
        for datos, mensaje in casos:
            with self.subTest(mensaje), self.assertRaisesMessage(acciones.ReglaDeNegocio, mensaje):
                self.correr("embudo.crear", self.vendedor, datos)
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("embudo.crear", self.vendedor, {**base, "monto": "-1"})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("embudo.crear", self.vendedor, {**base, "estado": "ganada"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("embudo.crear", self.consulta, base)
        self.assertFalse(Oportunidad.objects.exists())

    def test_crear_con_un_contacto_ajeno(self):
        with override_settings(DJANGOM={**AJUSTES, "CONTACTOS_ALCANCE_POR_RESPONSABLE": True}):
            propio = contactos.crear(self.jefe, {"tipo": "empresa", "nombre": "Mío", "responsable": self.vendedor})
            with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Elige un contacto activo"):
                self.correr("embudo.crear", self.vendedor, {"titulo": "X", "contacto": self.cliente.pk})
            hecho = self.correr("embudo.crear", self.vendedor, {"titulo": "Y", "contacto": propio.pk})
        self.assertEqual(hecho.valor.contacto, propio)

    def test_editar_solo_lo_que_viene(self):
        o = self.crear("Original", notas="Nota", probabilidad=40, responsable=self.vendedor)
        hecho = self.correr("embudo.editar", self.vendedor, {"id": o.pk, "titulo": "Nuevo nombre", "monto": "500"})
        o.refresh_from_db()
        self.assertEqual(
            (o.titulo, o.monto, o.notas, o.probabilidad, o.responsable),
            ("Nuevo nombre", 500, "Nota", 40, self.vendedor),
        )
        self.bitacora(hecho, "embudo.editada")
        self.correr("embudo.editar", self.vendedor, {"id": o.pk, "probabilidad": None, "responsable": None})
        o.refresh_from_db()
        self.assertEqual((o.probabilidad, o.responsable), (None, None))
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("embudo.editar", self.vendedor, {"id": o.pk, "etapa": self.e["Ganada"].pk})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("embudo.editar", self.vendedor, {"id": o.pk, "titulo": ""})

    def test_editar_cambia_de_contacto_y_suelta_a_la_persona(self):
        persona = contactos.agregar_persona(self.cliente, self.jefe, {"nombre": "Luis Pérez"})
        o = self.crear(persona=persona)
        self.correr("embudo.editar", self.vendedor, {"id": o.pk, "contacto": self.otro_cliente.pk})
        o.refresh_from_db()
        self.assertEqual((o.contacto, o.persona), (self.otro_cliente, None))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Esa persona no es de ese contacto"):
            self.correr("embudo.editar", self.vendedor, {"id": o.pk, "persona": persona.pk})

    def test_lo_ajeno_no_se_encuentra(self):
        o = self.crear(responsable=self.otro_vendedor)
        with override_settings(DJANGOM={**AJUSTES, "EMBUDO_ALCANCE_POR_RESPONSABLE": True}):
            for nombre, datos in [
                ("embudo.editar", {"titulo": "Mía"}),
                ("embudo.ganar", {}),
                ("embudo.perder", {"motivo": self.precio.pk}),
                ("embudo.mover", {"etapa": self.e["Calificada"].pk}),
                ("embudo.detalle", {}),
            ]:
                with self.subTest(nombre), self.assertRaises(acciones.NoEncontrado):
                    self.correr(nombre, self.vendedor, {"id": o.pk, **datos})
            self.assertEqual(self.correr("embudo.lista", self.vendedor, {}).salida["total"], 0)
            self.correr("embudo.ganar", self.jefe, {"id": o.pk})

    def test_mover_perder_ganar_y_reabrir(self):
        o = self.crear()
        hecho = self.correr("embudo.mover", self.vendedor, {"id": o.pk, "etapa": self.e["Negociación"].pk})
        self.assertEqual(hecho.valor.etapa, self.e["Negociación"])
        self.bitacora(hecho, "embudo.movida")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ya estaba en"):
            self.correr("embudo.mover", self.vendedor, {"id": o.pk, "etapa": self.e["Negociación"].pk})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Elige el motivo de la pérdida"):
            self.correr("embudo.mover", self.vendedor, {"id": o.pk, "etapa": self.e["Perdida"].pk})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Esa etapa no existe"):
            self.correr("embudo.mover", self.vendedor, {"id": o.pk, "etapa": 99999})

        hecho = self.correr("embudo.perder", self.vendedor, {"id": o.pk, "motivo": self.precio.pk, "nota": "Caro"})
        perdida = hecho.valor
        self.assertEqual(
            (perdida.etapa, perdida.motivo_perdida, perdida.nota_perdida), (self.e["Perdida"], self.precio, "Caro")
        )
        self.assertEqual(perdida.fecha_cierre, timezone.localdate())
        self.bitacora(hecho, "embudo.perdida")

        hecho = self.correr("embudo.reabrir", self.vendedor, {"id": o.pk})
        self.assertEqual((hecho.valor.etapa, hecho.valor.motivo_perdida), (self.e["Negociación"], None))
        self.bitacora(hecho, "embudo.reabierta")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ya está abierta"):
            self.correr("embudo.reabrir", self.vendedor, {"id": o.pk})

        hecho = self.correr("embudo.ganar", self.vendedor, {"id": o.pk, "nota": "Firmó"})
        self.assertEqual((hecho.valor.etapa, hecho.valor.fecha_cierre), (self.e["Ganada"], timezone.localdate()))
        self.bitacora(hecho, "embudo.ganada")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Para reabrir, elige una etapa abierta"):
            self.correr("embudo.reabrir", self.vendedor, {"id": o.pk, "etapa": self.e["Perdida"].pk})
        hecho = self.correr("embudo.reabrir", self.vendedor, {"id": o.pk, "etapa": self.e["Calificada"].pk})
        self.assertEqual(hecho.valor.etapa, self.e["Calificada"])

    def test_perder_pide_un_motivo_activo(self):
        o = self.crear()
        inactivo = MotivoPerdida.objects.create(nombre="Viejo", activo=False)
        for motivo in (inactivo.pk, 99999):
            with self.subTest(motivo), self.assertRaisesMessage(acciones.ReglaDeNegocio, "Elige el motivo"):
                self.correr("embudo.perder", self.vendedor, {"id": o.pk, "motivo": motivo})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("embudo.perder", self.vendedor, {"id": o.pk})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("embudo.perder", self.consulta, {"id": o.pk, "motivo": self.precio.pk})
        o.refresh_from_db()
        self.assertEqual(o.etapa, self.e["Nueva"])

    def test_simular_no_escribe(self):
        o = self.crear()
        hecho = self.correr("embudo.ganar", self.vendedor, {"id": o.pk}, simular=True)
        self.assertTrue(hecho.simulada)
        o.refresh_from_db()
        self.assertEqual(o.etapa, self.e["Nueva"])

    def test_documento_enlazar_y_crear(self):
        o = self.crear()
        encargo = Encargo.objects.create(titulo="Pedido 1")
        ref = f"app_prueba.encargo:{encargo.pk}"
        hecho = self.correr("embudo.enlazar_documento", self.vendedor, {"id": o.pk, "documento": ref})
        self.assertEqual(hecho.valor.documento, encargo)
        self.bitacora(hecho, "embudo.documento_enlazado")
        for mal in ("app_prueba.encargo:99999", "nada", "app_prueba.noexiste:1"):
            with self.subTest(mal), self.assertRaisesMessage(acciones.ReglaDeNegocio, "Ese documento no existe"):
                self.correr("embudo.enlazar_documento", self.vendedor, {"id": o.pk, "documento": mal})
        quitado = self.correr("embudo.enlazar_documento", self.vendedor, {"id": o.pk, "documento": None})
        self.assertIsNone(quitado.valor.documento)

        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Falta DJANGOM"):
            self.correr("embudo.crear_documento", self.vendedor, {"id": o.pk})
        with self.settings(DJANGOM={**AJUSTES, "EMBUDO_CREAR_DOCUMENTO": ENCARGO}):
            hecho = self.correr("embudo.crear_documento", self.vendedor, {"id": o.pk})
        self.assertEqual(hecho.valor.titulo, f"Cotización de {o}")
        o.refresh_from_db()
        self.assertEqual(o.documento, hecho.valor)
        self.bitacora(hecho, "embudo.documento_creado")


class VistasPorAccionesTests(AccionesBase):
    """Lo que hace la UI deja su Ejecucion con vía «web»."""

    def test_la_vista_escribe_por_el_ejecutor(self):
        o = self.crear()
        self.client.force_login(self.vendedor)
        self.client.post(reverse("djangom_embudo:ganar", args=[o.pk]), {"nota": "Ok"})
        ejecucion = Ejecucion.objects.get(accion="embudo.ganar")
        self.assertEqual((ejecucion.via, ejecucion.resultado, ejecucion.usuario), ("web", Resultado.OK, self.vendedor))

    def test_el_tablero_mueve_por_el_ejecutor(self):
        o = self.crear()
        self.client.force_login(self.vendedor)
        datos = {"objeto": o.pk, "columna": str(self.e["Calificada"].pk), "desde": str(self.e["Nueva"].pk)}
        self.client.post("/oportunidades/mover/", datos)
        self.assertEqual(Ejecucion.objects.get(accion="embudo.mover").via, "web")
        datos = {"objeto": o.pk, "columna": str(self.e["Perdida"].pk), "desde": str(self.e["Calificada"].pk)}
        datos |= {"perder-motivo": self.precio.pk, "perder-nota": "Caro"}
        self.client.post("/oportunidades/mover/", datos)
        o.refresh_from_db()
        self.assertEqual((o.etapa, o.motivo_perdida, o.nota_perdida), (self.e["Perdida"], self.precio, "Caro"))
        self.assertEqual(Ejecucion.objects.filter(accion="embudo.mover", resultado=Resultado.OK).count(), 2)


class LecturaTests(AccionesBase):
    def setUp(self):
        self.a = self.crear("Abierta uno", responsable=self.vendedor, cierre_estimado=date(2026, 3, 5), origen="sitio")
        self.b = self.crear("Abierta dos", etapa=self.e["Negociación"], monto=Decimal("5000"), moneda="USD")
        self.g = self.crear("Ganada", etapa=self.e["Ganada"], fecha_cierre=date(2026, 3, 10))
        self.p = self.crear(
            "Perdida", etapa=self.e["Perdida"], motivo_perdida=self.precio, fecha_cierre=date(2026, 3, 12)
        )

    def ids(self, hecho):
        return [f["id"] for f in hecho.salida["oportunidades"]]

    def test_lista_igual_que_la_vista(self):
        ganada = str(self.e["Ganada"].pk)
        casos = [
            ({}, {}),
            ({"estado": "todas"}, {"estado": "todas"}),
            ({"estado": "perdidas"}, {"estado": "perdidas"}),
            ({"q": "dos"}, {"q": "dos"}),
            ({"origen": "sitio"}, {"origen": "sitio"}),
            ({"responsable": "yo"}, {"responsable": "yo"}),
            ({"responsable": "sin", "estado": "todas"}, {"responsable": "sin", "estado": "todas"}),
            ({"etapa": self.e["Ganada"].pk}, {"etapa": ganada}),
            (
                {"estado": "todas", "mes": "2026-03"},
                {"estado": "todas", "cierre_periodo": "mes", "cierre_mes": "2026-03"},
            ),
            (
                {"estado": "todas", "desde": "2026-03-11", "hasta": "2026-03-31"},
                {"estado": "todas", "cierre_periodo": "rango", "cierre_desde": "2026-03-11",
                 "cierre_hasta": "2026-03-31"},
            ),
        ]  # fmt: skip
        self.client.force_login(self.vendedor)
        for datos, params in casos:
            with self.subTest(datos):
                esperado, _, _ = consultas.filtrar(self.vendedor, params)
                hecho = self.correr("embudo.lista", self.vendedor, datos)
                self.assertEqual(self.ids(hecho), [o.pk for o in esperado])
                self.assertEqual(hecho.salida["total"], esperado.count())
                cabeceras = {"HTTP_ACCEPT": "application/json", "HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
                r = self.client.get(reverse("djangom_embudo:lista"), params, **cabeceras)
                self.assertEqual([f["id"] for f in r.json()["resultados"]], self.ids(hecho))

    def test_lista_con_tope_y_filtros_invalidos(self):
        hecho = self.correr("embudo.lista", self.vendedor, {"estado": "todas", "limite": 2})
        self.assertEqual((len(self.ids(hecho)), hecho.salida["total"], hecho.salida["ocultas"]), (2, 4, 2))
        self.assertEqual(hecho.salida["oportunidades"][0]["contacto"]["nombre"], "Cliente Norte")
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("embudo.lista", self.vendedor, {"limite": 500})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("embudo.lista", self.vendedor, {"mes": "2026-03", "anio": 2026})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Origen desconocido"):
            self.correr("embudo.lista", self.vendedor, {"origen": "marte"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("embudo.lista", self.sin_rol, {})

    def test_tablero_igual_que_la_pagina(self):
        hecho = self.correr("embudo.tablero", self.vendedor, {})
        por_etapa = {c["etapa"]["nombre"]: c for c in hecho.salida["columnas"]}
        self.assertEqual([t["titulo"] for t in por_etapa["Nueva"]["oportunidades"]], ["Abierta uno"])
        # Las cerradas fuera del mes en curso no salen en el kanban (están en la lista).
        self.assertEqual((por_etapa["Ganada"]["total"], por_etapa["Perdida"]["total"]), (0, 0))
        yo = self.correr("embudo.tablero", self.vendedor, {"responsable": "yo"}).salida["columnas"]
        self.assertEqual(sum(c["total"] for c in yo), 1)
        corto = self.correr("embudo.tablero", self.vendedor, {"limite": 1})
        self.assertTrue(all(len(c["oportunidades"]) <= 1 for c in corto.salida["columnas"]))
        self.client.force_login(self.vendedor)
        pagina = self.client.get(reverse("djangom_embudo:tablero"))
        self.assertContains(pagina, "Abierta uno")
        self.assertContains(pagina, "Abierta dos")

    def test_detalle_con_la_linea_y_el_documento(self):
        self.correr("embudo.mover", self.vendedor, {"id": self.a.pk, "etapa": self.e["Calificada"].pk})
        self.correr("embudo.perder", self.vendedor, {"id": self.a.pk, "motivo": self.precio.pk})
        encargo = Encargo.objects.create(titulo="Pedido 1")
        servicios.enlazar_documento(self.a, self.vendedor, encargo)
        d = self.correr("embudo.detalle", self.consulta, {"id": self.a.pk}).salida
        self.assertEqual([p["etapa"]["nombre"] for p in d["linea"]], ["Nueva", "Calificada", "Perdida"])
        self.assertEqual(d["documento"]["ref"], f"app_prueba.encargo:{encargo.pk}")
        self.assertEqual((d["reabriria_en"]["nombre"], d["motivo_perdida"]), ("Calificada", "Precio"))
        self.assertTrue(d["linea"][-1]["actual"])
        self.assertEqual(d["etapa"]["nombre"], "Perdida")

    def test_lecturas_de_servicios_y_catalogos(self):
        self.assertEqual(self.correr("embudo.etapa_inicial", self.consulta).salida["nombre"], "Nueva")
        self.assertIsNone(self.correr("embudo.ultima_abierta", self.consulta, {"id": self.g.pk}).salida)
        servicios.mover(self.g, self.e["Calificada"], self.jefe)
        servicios.ganar(self.g, self.jefe)
        ultima = self.correr("embudo.ultima_abierta", self.consulta, {"id": self.g.pk})
        self.assertEqual(ultima.salida["nombre"], "Calificada")
        self.assertFalse(self.correr("embudo.creador_de_documento", self.consulta).salida["configurado"])
        ajustes = {**AJUSTES, "EMBUDO_CREAR_DOCUMENTO": ENCARGO, "EMBUDO_TEXTO_DOCUMENTO": "Cotizar"}
        with self.settings(DJANGOM=ajustes):
            self.assertEqual(
                self.correr("embudo.creador_de_documento", self.consulta).salida,
                {"configurado": True, "texto": "Cotizar"},
            )
        etapas = self.correr("embudo.etapas", self.consulta).salida["etapas"]
        self.assertEqual([e["nombre"] for e in etapas], [e.nombre for e in Etapa.objects.filter(activa=True)])
        motivos = self.correr("embudo.motivos", self.consulta).salida["motivos"]
        self.assertIn("Precio", [m["nombre"] for m in motivos])
        Etapa.objects.filter(tipo="abierta").update(activa=False)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "No hay etapas abiertas activas"):
            self.correr("embudo.etapa_inicial", self.consulta)

    def test_indicadores_igual_que_el_calculo(self):
        hoy = timezone.localdate()
        s = self.correr("embudo.indicadores", self.vendedor, {"anio": 2026}).salida
        pron = indicadores.pronostico(Oportunidad.objects.all(), periodo_anio(2026, hoy), "MXN", hoy)
        self.assertEqual(
            (s["pronostico"]["total"], s["pronostico"]["ponderado"]), (f"{pron.total:.2f}", f"{pron.ponderado:.2f}")
        )
        self.assertEqual(len(s["pronostico"]["meses"]), 12)
        self.assertEqual((s["embudo_hoy"]["cantidad"], s["embudo_hoy"]["otras_monedas"]), (2, 1))
        self.assertEqual((s["cierres"]["ganadas"], s["cierres"]["perdidas"]), (1, 1))
        self.assertEqual(s["motivos_perdida"], [{"motivo": "Precio", "cantidad": 1, "monto": "10000.00"}])
        usd = self.correr("embudo.indicadores", self.vendedor, {"anio": 2026, "moneda": "USD"}).salida
        self.assertEqual(usd["embudo_hoy"]["monto"], "5000.00")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Moneda desconocida"):
            self.correr("embudo.indicadores", self.vendedor, {"moneda": "EUR"})
        sin_periodo = self.correr("embudo.indicadores", self.vendedor, {}).salida["periodo"]
        self.assertEqual(sin_periodo["desde"], date(hoy.year, 1, 1).isoformat())

        self.client.force_login(self.vendedor)
        pagina = self.client.get(reverse("djangom_embudo:indicadores"), {"periodo": "anio", "anio": "2026"})
        self.assertEqual(pagina.context["cierres"].ganadas, s["cierres"]["ganadas"])
        self.assertEqual(f"{pagina.context['pronostico'].total:.2f}", s["pronostico"]["total"])
