"""djangom.proyectos por acciones: paridad con la UI, contrato, alcance y bitácora de lo que hace un agente."""

import base64
import io
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase
from openpyxl import load_workbook

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.actividades.models import Actividad
from djangom.actividades.servicios import ref_de
from djangom.proyectos import acciones as acciones_proyectos
from djangom.proyectos import servicios, vistas
from djangom.proyectos.models import PaqueteHoras, RegistroHoras
from tests.proyectos_base import Base, h

CONTRATO = {
    "proyectos.cambiar_estado": ("escribe", "proyectos.editar"),
    "proyectos.crear": ("escribe", "proyectos.editar"),
    "proyectos.detalle": ("lee", "proyectos.ver"),
    "proyectos.editar": ("escribe", "proyectos.editar"),
    "proyectos.estados": ("lee", "proyectos.ver"),
    "proyectos.exportar_horas": ("lee", "proyectos.ver"),
    "proyectos.horas": ("lee", "proyectos.ver"),
    "proyectos.horas_anular": ("destructiva", "proyectos.editar"),
    "proyectos.horas_corregir": ("escribe", "proyectos.editar"),
    "proyectos.horas_detalle": ("lee", "proyectos.ver"),
    "proyectos.horas_por": ("lee", "proyectos.ver"),
    "proyectos.horas_registrar": ("escribe", "proyectos.editar"),
    "proyectos.listado": ("lee", "proyectos.ver"),
    "proyectos.paquete_cancelar": ("destructiva", "proyectos.administrar"),
    "proyectos.paquete_crear": ("escribe", "proyectos.administrar"),
    "proyectos.paquete_editar": ("escribe", "proyectos.administrar"),
    "proyectos.personas": ("lee", "proyectos.ver"),
    "proyectos.por_agotarse": ("lee", "proyectos.ver"),
    "proyectos.revisar_avisos": ("escribe", "proyectos.editar"),
    "proyectos.saldo": ("lee", "proyectos.ver"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_proyectos.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        self.assertEqual(paridad.escrituras_directas(Path(vistas.__file__), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {
            a.nombre: (a.efecto.value, a.permiso_base) for a in registro.todas() if a.nombre.startswith("proyectos.")
        }
        self.assertEqual(propias, CONTRATO)


class EscrituraTests(Base):
    def correr(self, nombre, usuario, datos):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)

    def test_crear_con_contacto_visible(self):
        hecho = self.correr("proyectos.crear", self.beto, {"contacto": self.sur.pk, "nombre": "Nuevo", "extra": {"a": 1}})
        p = hecho.valor
        self.assertEqual((p.responsable, p.extra, p.estado), (self.beto, {"a": 1}, "abierto"))
        self.bitacora(hecho, "proyectos.creado")
        with self.assertRaises(acciones.SinPermiso):
            self.correr("proyectos.crear", self.lectora, {"contacto": self.sur.pk, "nombre": "X"})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("proyectos.crear", self.beto, {"contacto": 99999, "nombre": "X"})

    def test_editar_solo_lo_que_viene_y_a_quien_lo_lleva(self):
        hecho = self.correr("proyectos.editar", self.beto, {"id": self.p_norte.pk, "nombre": "Renombrado"})
        self.assertEqual(hecho.valor.nombre, "Renombrado")
        self.assertEqual(hecho.valor.responsable, self.beto)
        self.bitacora(hecho, "proyectos.editado")
        with self.assertRaises(acciones.SinPermiso):
            self.correr("proyectos.editar", self.carla, {"id": self.p_norte.pk, "nombre": "Miembro no"})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("proyectos.editar", self.beto, {"id": self.p_sur.pk, "nombre": "Ajeno no"})
        self.correr("proyectos.editar", self.jefa, {"id": self.p_sur.pk, "responsable": None, "miembros": [self.beto.pk]})
        self.p_sur.refresh_from_db()
        self.assertIsNone(self.p_sur.responsable)
        self.assertEqual(list(self.p_sur.miembros.all()), [self.beto])

    def test_cambiar_estado_valida_el_catalogo(self):
        hecho = self.correr("proyectos.cambiar_estado", self.beto, {"id": self.p_norte.pk, "estado": "cerrado"})
        self.assertTrue(hecho.valor.cerrado)
        self.bitacora(hecho, "proyectos.estado_cambiado")
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("proyectos.cambiar_estado", self.beto, {"id": self.p_norte.pk, "estado": "inventado"})

    def test_paquetes_son_de_quien_administra(self):
        datos = {"proyecto": self.p_norte.pk, "horas": "40", "vence": str(self.hoy)}
        with self.assertRaises(acciones.SinPermiso):
            self.correr("proyectos.paquete_crear", self.beto, datos)
        hecho = self.correr("proyectos.paquete_crear", self.jefa, datos)
        self.bitacora(hecho, "proyectos.paquete_creado")
        paquete = hecho.valor
        hecho = self.correr("proyectos.paquete_editar", self.jefa, {"id": paquete.pk, "horas": "50", "vence": None})
        self.assertEqual((hecho.valor.horas, hecho.valor.vence), (h("50"), None))
        self.bitacora(hecho, "proyectos.paquete_editado")
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("proyectos.paquete_editar", self.jefa, {"id": paquete.pk, "horas": "-1"})
        hecho = self.correr("proyectos.paquete_cancelar", self.jefa, {"id": paquete.pk, "motivo": "Se canceló"})
        self.bitacora(hecho, "proyectos.paquete_cancelado")
        self.assertTrue(PaqueteHoras.objects.filter(pk=paquete.pk, activo=False).exists())

    def test_registrar_horas(self):
        datos = {"proyecto": self.p_norte.pk, "fecha": str(self.hoy), "horas": "1.50", "descripcion": "Junta"}
        hecho = self.correr("proyectos.horas_registrar", self.carla, datos)
        self.assertEqual((hecho.valor.usuario, hecho.valor.horas), (self.carla, h("1.50")))
        self.bitacora(hecho, "proyectos.horas_registradas")
        for malo in ("0", "-2", "25"):
            with self.subTest(malo), self.assertRaises(acciones.ReglaDeNegocio) as ctx:
                self.correr("proyectos.horas_registrar", self.carla, {**datos, "horas": malo})
            self.assertEqual(ctx.exception.errores[0]["campo"], "horas")
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("proyectos.horas_registrar", self.carla, {**datos, "horas": "NaN"})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("proyectos.horas_registrar", self.carla, {**datos, "tarifa": "100"})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("proyectos.horas_registrar", self.carla, {**datos, "proyecto": self.p_sur.pk})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("proyectos.horas_registrar", self.lectora, datos)
        self.assertEqual(RegistroHoras.objects.count(), 1)

    def test_corregir_y_anular(self):
        de_carla = self.horas(usuario=self.carla, horas="1")
        hecho = self.correr("proyectos.horas_corregir", self.carla, {"id": de_carla.pk, "horas": "2", "motivo": "Mal"})
        self.bitacora(hecho, "proyectos.horas_corregidas")
        self.assertEqual(hecho.valor.horas, h("2"))
        lectura = self.correr("proyectos.horas_detalle", self.carla, {"id": de_carla.pk}).salida
        self.assertEqual(lectura["bitacora"][0]["nota"], "Mal")
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("proyectos.horas_corregir", self.carla, {"id": de_carla.pk, "horas": "3"})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("proyectos.horas_corregir", self.dani, {"id": de_carla.pk, "horas": "3", "motivo": "Ajena"})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("proyectos.horas_anular", self.dani, {"id": de_carla.pk, "motivo": "Ajena"})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("proyectos.horas_corregir", self.carla,
                        {"id": de_carla.pk, "proyecto": self.p_sur.pk, "motivo": "Mover a lo ajeno"})  # fmt: skip
        hecho = self.correr("proyectos.horas_anular", self.carla, {"id": de_carla.pk, "motivo": "Duplicada"})
        self.bitacora(hecho, "proyectos.horas_anuladas")
        self.assertTrue(RegistroHoras.objects.get(pk=de_carla.pk).anulado)

    def test_simular_no_deja_nada(self):
        self.paquete(horas="1")
        datos = {"proyecto": self.p_norte.pk, "fecha": str(self.hoy), "horas": "1"}
        acciones.ejecutar("proyectos.horas_registrar", self.beto, datos, simular=True)
        self.assertFalse(RegistroHoras.objects.exists())
        self.assertFalse(Evento.objects.filter(nombre=servicios.EVENTO_POR_AGOTARSE).exists())

    def test_revisar_avisos(self):
        self.paquete(horas="2", inicio=date(2020, 1, 1))
        self.horas(horas="2", fecha=date(2021, 1, 1))
        vence = self.hoy + timedelta(days=1)
        self.paquete(horas="10", inicio=self.hoy, vence=vence)
        self.assertEqual(self.correr("proyectos.revisar_avisos", self.jefa, None).salida, {"avisados": []})
        with mock.patch("django.utils.timezone.localdate", return_value=vence + timedelta(days=1)):
            hecho = self.correr("proyectos.revisar_avisos", self.jefa, None)
        self.assertEqual(hecho.salida, {"avisados": [self.p_norte.pk]})
        self.assertEqual(Evento.objects.filter(nombre=servicios.EVENTO_POR_AGOTARSE).count(), 2)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("proyectos.revisar_avisos", self.lectora, None)


class LecturaTests(Base):
    def leer(self, nombre, usuario, datos=None):
        return acciones.ejecutar(nombre, usuario, datos or {}, via="mcp").salida

    def test_saldo_y_detalle(self):
        self.paquete(horas="10")
        self.horas(horas="8")
        salida = self.leer("proyectos.saldo", self.carla, {"id": self.p_norte.pk})
        self.assertEqual((salida["disponibles"], salida["tono"], salida["porcentaje"]), ("2.00", "aviso", 80))
        self.assertEqual(salida["paquetes"][0]["consumidas"], "8.00")
        detalle = self.leer("proyectos.detalle", self.beto, {"id": self.p_norte.pk})
        self.assertEqual(detalle["saldo"]["consumidas"], "8.00")
        self.assertEqual(detalle["miembros"][0]["id"], self.carla.pk)
        self.assertEqual(detalle["ref_actividades"], f"djangom_proyectos.proyecto:{self.p_norte.pk}")
        with self.assertRaises(acciones.NoEncontrado):
            self.leer("proyectos.saldo", self.dani, {"id": self.p_norte.pk})
        with self.assertRaises(acciones.SinPermiso):
            self.leer("proyectos.saldo", self.sin_rol, {"id": self.p_norte.pk})

    def test_listado_con_alcance_y_filtros(self):
        self.assertEqual([p["id"] for p in self.leer("proyectos.listado", self.beto)["proyectos"]], [self.p_norte.pk])
        self.assertEqual(self.leer("proyectos.listado", self.jefa)["total"], 2)
        servicios.cambiar_estado(self.p_sur, self.jefa, "cerrado")
        self.assertEqual(self.leer("proyectos.listado", self.jefa)["total"], 1)
        self.assertEqual(self.leer("proyectos.listado", self.jefa, {"estado": "todos"})["total"], 2)
        self.assertEqual(self.leer("proyectos.listado", self.jefa, {"estado": "cerrado"})["total"], 1)
        por_q = self.leer("proyectos.listado", self.jefa, {"q": "norte"})["proyectos"]
        self.assertEqual([p["id"] for p in por_q], [self.p_norte.pk])
        por_contacto = self.leer("proyectos.listado", self.jefa, {"contacto": self.norte.pk})["proyectos"]
        self.assertEqual([p["id"] for p in por_contacto], [self.p_norte.pk])

    def test_horas_por_mes_y_rango(self):
        self.horas(usuario=self.beto, horas="2", fecha=date(2026, 1, 31))
        self.horas(usuario=self.carla, horas="3", fecha=date(2026, 2, 1))
        enero = self.leer("proyectos.horas", self.jefa, {"mes": "2026-01"})
        self.assertEqual([r["horas"] for r in enero["horas"]], ["2.00"])
        self.assertEqual(enero["periodo"]["desde"], "2026-01-01")
        rango = self.leer("proyectos.horas", self.jefa, {"desde": "2026-01-31", "hasta": "2026-02-01"})
        self.assertEqual(rango["total"], 2)
        de_carla = self.leer("proyectos.horas", self.carla, {"desde": "2026-01-01", "hasta": "2026-12-31"})
        self.assertEqual([r["persona"]["id"] for r in de_carla["horas"]], [self.carla.pk])
        with self.assertRaises(acciones.EntradaInvalida):
            self.leer("proyectos.horas", self.jefa, {"mes": "2026-01", "desde": "2026-01-01"})
        suma = self.leer("proyectos.horas_por", self.jefa, {"anio": 2026, "agrupar": "mes"})
        self.assertEqual([(f["texto"], f["horas"]) for f in suma["filas"]], [("enero 2026", "2.00"), ("febrero 2026", "3.00")])
        with self.assertRaises(acciones.EntradaInvalida):
            self.leer("proyectos.horas_por", self.jefa, {"anio": 2026, "agrupar": "tarifa"})

    def test_por_agotarse_estados_y_personas(self):
        self.paquete(horas="1")
        self.horas(horas="1")
        self.assertEqual([p["id"] for p in self.leer("proyectos.por_agotarse", self.jefa)["proyectos"]], [self.p_norte.pk])
        self.assertEqual(self.leer("proyectos.por_agotarse", self.dani)["proyectos"], [])
        estados = self.leer("proyectos.estados", self.beto)
        self.assertEqual((estados["estados"][0]["valor"], estados["cerrados"]), ("abierto", ["cerrado"]))
        ids = {p["id"] for p in self.leer("proyectos.personas", self.jefa)["personas"]}
        self.assertIn(self.carla.pk, ids)
        self.assertNotIn(self.sin_rol.pk, ids)

    def test_exportar_horas_con_alcance(self):
        self.horas(usuario=self.beto, horas="2", fecha=date(2026, 1, 31), descripcion="Junta")
        self.horas(usuario=self.carla, horas="3", fecha=date(2026, 1, 31))
        salida = self.leer("proyectos.exportar_horas", self.carla, {"mes": "2026-01"})
        hoja = load_workbook(io.BytesIO(base64.b64decode(salida["contenido"]))).worksheets[0]
        filas = [[c.value for c in f] for f in hoja.iter_rows()]
        nombres = [f[3] for f in filas]
        self.assertIn("Carla Dos", nombres)
        self.assertNotIn("Beto Uno", nombres)


class TareasEnActividades(Base):
    """Las tareas de un proyecto son actividades colgadas de él, sin modelo propio."""

    def test_agendar_sobre_el_proyecto_y_respetar_el_alcance(self):
        ref = ref_de(self.p_norte)
        self.assertEqual(ref, f"djangom_proyectos.proyecto:{self.p_norte.pk}")
        datos = {"titulo": "Entregar diseño", "vence": str(self.hoy), "objeto": ref}
        hecho = acciones.ejecutar("actividades.crear", self.carla, datos, via="mcp")
        self.assertEqual(hecho.valor.objeto, self.p_norte)
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("actividades.crear", self.dani, datos, via="mcp")
        self.assertEqual(Actividad.objects.count(), 1)
