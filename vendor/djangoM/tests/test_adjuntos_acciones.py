"""djangom.adjuntos por acciones: paridad con la UI (fase 1 de plataforma, nuevo).

Sin proyecto de origen: lo que una persona hace en el panel «Documentos» (subir, nueva versión, archivar, ver el
expediente y bajar) lo hace un agente por `acciones.ejecutar`, con el mismo permiso, el mismo alcance «solo las
fichas mías» y la misma revisión del archivo por sus bytes. El archivo del agente llega en base64. Cada escritura deja
su Ejecucion con la vía y su Evento.
"""

import base64
import json
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.adjuntos import acciones as acciones_adjuntos
from djangom.adjuntos import servicios, vistas
from djangom.adjuntos.models import Adjunto
from djangom.adjuntos.templatetags.djangom_adjuntos import panel_de
from tests.app_prueba.models import Ficha, Persona
from tests.paginas import recorrer
from tests.test_adjuntos import AJUSTES, HTML, PDF, AlmacenFirmado, Base, almacen, archivos_en_disco, subido

CONTRATO = {
    "adjuntos.archivar": ("destructiva", "adjuntos.editar"),
    "adjuntos.descargar": ("lee", "adjuntos.ver"),
    "adjuntos.descargar_zip": ("lee", "adjuntos.ver"),
    "adjuntos.detalle": ("lee", "adjuntos.ver"),
    "adjuntos.expediente": ("lee", "adjuntos.ver"),
    "adjuntos.listar": ("lee", "adjuntos.ver"),
    "adjuntos.reemplazar": ("escribe", "adjuntos.editar"),
    "adjuntos.subir": ("escribe", "adjuntos.editar"),
    "adjuntos.subir_varios": ("escribe", "adjuntos.editar"),
    "adjuntos.versiones": ("lee", "adjuntos.ver"),
}


def archivo(nombre="acta.pdf", contenido=PDF, tipo_mime="application/pdf"):
    return {"nombre": nombre, "tipo_mime": tipo_mime, "contenido": base64.b64encode(contenido).decode()}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_adjuntos.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        self.assertEqual(paridad.escrituras_directas(Path(vistas.__file__), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("adjuntos.")}
        self.assertEqual(propias, CONTRATO)

    def test_lo_que_toca_el_storage_no_se_simula(self):
        externas = {a.nombre for a in registro.todas() if a.nombre.startswith("adjuntos.") and a.externa}
        self.assertEqual(externas, {"adjuntos.subir_varios", "adjuntos.subir", "adjuntos.reemplazar"})

    def test_el_esquema_no_expone_el_campo_de_la_vista(self):
        esquema = json.dumps(registro.obtener("adjuntos.subir_varios").esquema())
        self.assertIn("contenido", esquema)
        self.assertNotIn('"archivo"', esquema)


class EscrituraTests(Base):
    def correr(self, nombre, usuario, datos, **kw):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp", **kw)

    def ref(self, ficha=None):
        return servicios.ref_de(ficha or self.ficha)

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)
        return ejecucion

    def test_subir_varios_guarda_con_tipo_y_vence(self):
        vence = (timezone.localdate() + timedelta(days=30)).isoformat()
        datos = {
            "objeto": self.ref(),
            "archivos": [archivo("a.pdf"), archivo("b.pdf", PDF + b" 2")],
            "tipo": self.acta.pk,
            "vence": vence,
            "descripcion": "Escaneo",
        }
        with mock.patch("djangom.adjuntos.acciones.contexto.contaminar") as contaminar:
            hecho = self.correr("adjuntos.subir_varios", self.ana, datos)
        contaminar.assert_called_once()
        a, b = hecho.valor
        self.assertEqual(
            (a.objeto, a.subido_por, a.tipo, a.vence.isoformat(), a.descripcion),
            (self.ficha, self.ana, self.acta, vence, "Escaneo"),
        )
        self.assertEqual((a.mime, b.nombre), ("application/pdf", "b.pdf"))
        with a.archivo.open("rb") as f:
            self.assertEqual(f.read(), PDF)
        self.assertEqual(len(archivos_en_disco()), 2)
        self.bitacora(hecho, "adjuntos.subidos")

    def test_la_bitacora_guarda_la_huella_y_no_el_archivo(self):
        grande = PDF + b"x" * 5000
        hecho = self.correr("adjuntos.subir", self.ana, {"objeto": self.ref(), "archivo": archivo(contenido=grande)})
        ejecucion = self.bitacora(hecho, "adjuntos.subido")
        guardado = ejecucion.datos["archivo"]
        self.assertTrue(guardado["contenido"].startswith("sha256:"))
        self.assertLess(len(json.dumps(ejecucion.datos)), 600)
        self.assertEqual(guardado["nombre"], "acta.pdf")

    def test_el_tipo_real_sale_de_los_bytes_no_de_lo_declarado(self):
        datos = {"objeto": self.ref(), "archivo": archivo("falso.pdf", HTML, "application/pdf")}
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no se acepta"):
            self.correr("adjuntos.subir", self.ana, datos)
        self.assertFalse(Adjunto.objects.exists())
        self.assertEqual(archivos_en_disco(), [])

    def test_todos_o_ninguno(self):
        datos = {"objeto": self.ref(), "archivos": [archivo("a.pdf"), archivo("b.pdf", HTML)]}
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("adjuntos.subir_varios", self.ana, datos)
        self.assertFalse(Adjunto.objects.exists())
        self.assertEqual(archivos_en_disco(), [])

    def test_reglas_de_la_entrada(self):
        base = {"objeto": self.ref()}
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no es base64 válido"):
            self.correr("adjuntos.subir", self.ana, {**base, "archivo": {**archivo(), "contenido": "no es base64!"}})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no aplica"):
            self.correr("adjuntos.subir", self.ana, {**base, "archivo": archivo(), "tipo": self.de_persona.pk})
        with override_settings(DJANGOM={**AJUSTES, "ADJUNTOS_MAX_POR_ENVIO": 2}):
            with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Sube a lo más 2 archivos"):
                self.correr("adjuntos.subir_varios", self.ana, {**base, "archivos": [archivo()] * 3})
        with override_settings(DJANGOM={**AJUSTES, "ADJUNTOS_MAX_MB": 0.0001}):
            with self.assertRaises(acciones.EntradaInvalida):
                self.correr("adjuntos.subir", self.ana, {**base, "archivo": archivo(contenido=PDF + b"x" * 500)})
        with self.assertRaises(acciones.EntradaInvalida):  # el campo de la vista no se acepta por JSON
            self.correr("adjuntos.subir", self.ana, {**base, "archivo": {"nombre": "a.pdf", "archivo": "texto"}})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("adjuntos.subir", self.ana, {**base, "archivo": archivo(), "estado": "x"})
        self.assertFalse(Adjunto.objects.exists())

    def test_permisos_y_alcance(self):
        datos = {"objeto": self.ref(), "archivo": archivo()}
        with self.assertRaises(acciones.SinPermiso):
            self.correr("adjuntos.subir", self.lector, datos)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("adjuntos.expediente", self.sin_rol, {"objeto": self.ref()})
        with self.assertRaises(acciones.NoEncontrado):  # la ficha de Beto no la ve Ana
            self.correr("adjuntos.subir", self.ana, {**datos, "objeto": self.ref(self.ajena)})
        persona = Persona.objects.create(nombre="X")
        for ref in (servicios.ref_de(persona), "app_prueba.ficha:9999", "sin_formato", "nada.nada:1"):
            with self.assertRaises(acciones.NoEncontrado, msg=ref):  # modelo fuera de ADJUNTOS_MODELOS, o no existe
                self.correr("adjuntos.subir", self.ana, {**datos, "objeto": ref})
        self.assertFalse(Adjunto.objects.exists())
        with self.assertRaises(acciones.NoSimulable):
            self.correr("adjuntos.subir", self.ana, datos, simular=True)

    def test_reemplazar_conserva_la_anterior(self):
        v1 = servicios.subir(self.ficha, subido(), self.ana, tipo=self.acta)
        hecho = self.correr("adjuntos.reemplazar", self.ana, {"id": v1.pk, "archivo": archivo("v2.pdf", PDF + b"2")})
        v2 = hecho.valor
        v1.refresh_from_db()
        self.assertEqual((v2.version, v2.reemplaza, v2.tipo, v2.actual, v1.actual), (2, v1, self.acta, True, False))
        self.assertEqual(self.bitacora(hecho, "adjuntos.reemplazado").object_id, str(v1.pk))
        self.assertEqual(len(archivos_en_disco()), 2)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "versión vigente"):
            self.correr("adjuntos.reemplazar", self.ana, {"id": v1.pk, "archivo": archivo("v3.pdf")})
        self.assertEqual(len(archivos_en_disco()), 2)

    def test_reemplazar_y_archivar_lo_ajeno_no_se_encuentra(self):
        ajeno = servicios.subir(self.ajena, subido(), self.beto)
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("adjuntos.reemplazar", self.ana, {"id": ajeno.pk, "archivo": archivo()})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("adjuntos.archivar", self.ana, {"id": ajeno.pk})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("adjuntos.archivar", self.ana, {"id": ajeno.pk + 99})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("adjuntos.archivar", self.lector, {"id": ajeno.pk})
        ajeno.refresh_from_db()
        self.assertFalse(ajeno.archivado)

    def test_archivar_no_borra_y_se_puede_simular(self):
        v1 = servicios.subir(self.ficha, subido(), self.ana, tipo=self.acta)
        v2 = servicios.reemplazar(v1, subido("v2.pdf"), self.ana)
        simulada = self.correr("adjuntos.archivar", self.ana, {"id": v2.pk}, simular=True)
        self.assertTrue(simulada.simulada)
        self.assertFalse(Adjunto.objects.filter(archivado=True).exists())
        hecho = self.correr("adjuntos.archivar", self.ana, {"id": v2.pk, "nota": "Era de otra ficha"})
        self.bitacora(hecho, "adjuntos.archivado")
        self.assertEqual(set(Adjunto.objects.values_list("archivado", flat=True)), {True})
        self.assertTrue(v2.archivo.storage.exists(v2.archivo.name))
        self.assertEqual(servicios.expediente(self.ficha).filas[0].estado, "faltante")


class LecturaTests(Base):
    def correr(self, nombre, usuario, datos):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def setUp(self):
        super().setUp()
        self.ref = servicios.ref_de(self.ficha)
        hoy = timezone.localdate()
        self.v1 = servicios.subir(self.ficha, subido(), self.ana, tipo=self.acta)
        self.v2 = servicios.reemplazar(self.v1, subido("acta-2.pdf", PDF + b"2"), self.ana)
        self.ine_vencida = servicios.subir(
            self.ficha, subido("ine.pdf"), self.ana, tipo=self.ine, vence=hoy - timedelta(days=1)
        )
        self.suelto = servicios.subir(self.ficha, subido("suelto.pdf"), self.ana)
        self.archivado = servicios.subir(self.ficha, subido("viejo.pdf"), self.ana)
        servicios.archivar(self.archivado, self.ana)
        self.ajeno = servicios.subir(self.ajena, subido("ajeno.pdf"), self.beto)

    def test_expediente_es_el_de_la_vista(self):
        salida = self.correr("adjuntos.expediente", self.ana, {"objeto": self.ref}).salida
        exp = servicios.expediente(self.ficha)
        self.assertEqual([f["tipo"]["id"] for f in salida["filas"]], [f.tipo.pk for f in exp.filas])
        self.assertEqual([f["estado"] for f in salida["filas"]], [f.estado for f in exp.filas])
        self.assertEqual(salida["faltantes"], ["Comprobante de domicilio"])
        self.assertEqual(salida["vencidos"], ["Identificación"])
        self.assertFalse(salida["completo"])
        self.assertEqual((salida["requeridos"], salida["presentes"]), (3, 1))
        self.assertEqual(salida["filas"][0]["adjunto"]["id"], self.v2.pk)
        self.assertTrue(salida["filas"][1]["adjunto"]["vencido"])

    def test_listar_es_el_panel(self):
        salida = self.correr("adjuntos.listar", self.ana, {"objeto": self.ref}).salida
        panel = panel_de(self.ficha, self.ana)
        ids = [d["actual"]["id"] for d in salida["documentos"]]
        self.assertEqual(ids, [d.actual.pk for d in panel.documentos])
        self.assertEqual(salida["documentos"][-1]["anteriores"][0]["id"], self.v1.pk)
        self.assertNotIn(self.archivado.pk, ids)
        self.assertNotIn(self.ajeno.pk, ids)
        self.assertEqual((salida["total"], salida["ocultas"]), (3, 0))
        self.assertEqual(salida["limites"]["max_por_envio"], 10)
        corta = self.correr("adjuntos.listar", self.ana, {"objeto": self.ref, "limite": 1}).salida
        self.assertEqual((len(corta["documentos"]), corta["total"], corta["ocultas"]), (1, 3, 2))

    def test_paginas(self):
        recorrer(self, "adjuntos.listar", self.ana, {"objeto": self.ref}, "documentos")
        recorrer(self, "adjuntos.versiones", self.ana, {"id": self.v1.pk}, "versiones")

    def test_versiones_y_detalle(self):
        salida = self.correr("adjuntos.versiones", self.ana, {"id": self.v1.pk}).salida
        self.assertEqual([v["id"] for v in salida["versiones"]], [v.pk for v in servicios.versiones(self.v1)])
        detalle = self.correr("adjuntos.detalle", self.ana, {"id": self.v1.pk}).salida
        self.assertEqual(
            (detalle["reemplazado_por"], detalle["actual"], detalle["sha256"]), (self.v2.pk, False, self.v1.sha256)
        )
        self.assertEqual(self.correr("adjuntos.detalle", self.ana, {"id": self.v2.pk}).salida["reemplaza"], self.v1.pk)

    def test_lo_ajeno_no_se_encuentra(self):
        ref = servicios.ref_de(self.ajena)
        for nombre, datos in (
            ("adjuntos.expediente", {"objeto": ref}),
            ("adjuntos.listar", {"objeto": ref}),
            ("adjuntos.descargar_zip", {"objeto": ref}),
            ("adjuntos.versiones", {"id": self.ajeno.pk}),
            ("adjuntos.detalle", {"id": self.ajeno.pk}),
            ("adjuntos.descargar", {"id": self.ajeno.pk}),
        ):
            with self.assertRaises(acciones.NoEncontrado, msg=nombre):
                self.correr(nombre, self.ana, datos)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("adjuntos.listar", self.sin_rol, {"objeto": self.ref})
        # Quien ve todas las fichas (el lector) sí ve la de Beto.
        self.assertEqual(self.correr("adjuntos.listar", self.lector, {"objeto": ref}).salida["total"], 1)

    def test_descargar_da_la_ruta_protegida_y_no_los_bytes(self):
        salida = self.correr("adjuntos.descargar", self.ana, {"id": self.v2.pk}).salida
        self.assertEqual((salida["nombre"], salida["disponible"], salida["url_firmada"]), ("acta-2.pdf", True, None))
        self.assertEqual(salida["ruta"], reverse("djangom_adjuntos:descargar", args=[self.v2.pk]) + "?descargar=1")
        self.assertEqual(self.client.get(salida["ruta"]).status_code, 200)
        self.v2.archivo.storage.delete(self.v2.archivo.name)
        self.assertFalse(self.correr("adjuntos.descargar", self.ana, {"id": self.v2.pk}).salida["disponible"])

    def test_descargar_con_storage_que_firma(self):
        with override_settings(STORAGES=almacen("tests.test_adjuntos.AlmacenFirmado")):
            AlmacenFirmado.pedidas.clear()
            nuevo = servicios.subir(self.ficha, subido("firmado.pdf"), self.ana)
            salida = self.correr("adjuntos.descargar", self.ana, {"id": nuevo.pk}).salida
        self.assertTrue(salida["url_firmada"].startswith("https://bucket.ejemplo/"))
        self.assertEqual(salida["caduca_seg"], 120)
        disposicion = AlmacenFirmado.pedidas[-1]["parameters"]["ResponseContentDisposition"]
        self.assertTrue(disposicion.startswith("attachment"))

    def test_descargar_zip_dice_lo_que_diria_la_vista(self):
        salida = self.correr("adjuntos.descargar_zip", self.ana, {"objeto": self.ref}).salida
        self.assertTrue(salida["listo"])
        self.assertEqual([d["id"] for d in salida["documentos"]], [self.v2.pk, self.ine_vencida.pk, self.suelto.pk])
        self.assertEqual(self.client.get(salida["ruta"]).status_code, 200)
        with override_settings(DJANGOM={**AJUSTES, "ADJUNTOS_ZIP_MAX_MB": 0}):
            chico = self.correr("adjuntos.descargar_zip", self.ana, {"objeto": self.ref}).salida
        self.assertEqual((chico["listo"], chico["motivo"][:25]), (False, "Los documentos pasan de 0"))
        self.suelto.archivo.storage.delete(self.suelto.archivo.name)
        faltante = self.correr("adjuntos.descargar_zip", self.ana, {"objeto": self.ref}).salida
        self.assertEqual((faltante["listo"], faltante["motivo"]), (False, "«suelto.pdf» ya no está en el servidor."))
        sin_nada = Ficha.objects.create(titulo="Vacía", linea=self.ficha.linea, responsable=self.ana)
        vacio = self.correr("adjuntos.descargar_zip", self.ana, {"objeto": servicios.ref_de(sin_nada)}).salida
        self.assertEqual(vacio["motivo"], "No hay documentos.")


class VistasPorElEjecutorTests(Base):
    def test_subir_por_la_web_deja_su_ejecucion(self):
        respuesta = self.subir(archivos=[subido("a.pdf"), subido("b.pdf", PDF + b"2")], tipo=self.acta.pk)
        self.assertEqual(respuesta.status_code, 302)
        ejecucion = Ejecucion.objects.get(accion="adjuntos.subir_varios")
        self.assertEqual((ejecucion.via, ejecucion.resultado, ejecucion.usuario), ("web", Resultado.OK, self.ana))
        self.assertEqual(Adjunto.objects.count(), 2)
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, "adjuntos.subidos")
        self.assertNotIn("PDF", json.dumps(ejecucion.datos))

    def test_reemplazar_y_archivar_por_la_web(self):
        v1 = servicios.subir(self.ficha, subido(), self.ana)
        self.client.post(reverse("djangom_adjuntos:reemplazar", args=[v1.pk]), {"archivo": subido("v2.pdf")})
        self.assertEqual(Adjunto.objects.get(actual=True).version, 2)
        self.client.post(reverse("djangom_adjuntos:archivar", args=[v1.pk]))
        self.assertTrue(Adjunto.objects.get(actual=True).archivado)
        self.assertEqual(
            list(Ejecucion.objects.order_by("pk").values_list("accion", flat=True)),
            ["adjuntos.reemplazar", "adjuntos.archivar"],
        )
