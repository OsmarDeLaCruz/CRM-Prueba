"""Teléfonos múltiples por contacto (T2-07; Creativo `crm/models.py` Telefono con WhatsApp y conmutador, cimejal
`telefonos_norm`, gardenia).

Antes un contacto tenía un solo `telefono` y lo demás iba suelto en `extra`, donde duplicados.py no lo veía. Ahora
`TelefonoDeContacto` guarda varios, normalizados, con uno principal copiado en `Contacto.telefono`."""

from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import override_settings

from djangom import acciones
from djangom.acciones.models import Ejecucion, Evento
from djangom.auditoria import historial
from djangom.contactos import servicios
from djangom.contactos.duplicados import MISMO_TELEFONO, posibles_duplicados
from djangom.contactos.models import Contacto, TelefonoDeContacto
from tests.contactos_base import AJUSTES, Base, empresa, persona


def numeros(contacto):
    return [(t.numero, t.principal) for t in contacto.telefonos.all()]


class ServiciosTests(Base):
    def test_alta_con_telefono_crea_el_principal(self):
        c = self.crear(telefono="33 1234 5678")
        self.assertEqual(numeros(c), [("523312345678", True)])

    def test_agregar_normaliza_y_el_primero_es_principal(self):
        c = self.crear()
        t = servicios.agregar_telefono(c, self.vendedor, {"numero": "(33) 1234-5678", "etiqueta": "Oficina"})
        c.refresh_from_db()
        self.assertEqual((t.numero, t.principal, c.telefono), ("523312345678", True, "523312345678"))
        self.assertEqual(historial(c).first().cambios["telefono"], [None, "523312345678"])

    def test_cambiar_el_principal_reordena_y_copia_al_contacto(self):
        c = self.crear(telefono="3312345678")
        otro = servicios.agregar_telefono(c, self.vendedor, {"numero": "3398765432", "whatsapp": False})
        self.assertFalse(otro.principal)
        servicios.actualizar_telefono(otro, self.vendedor, {"principal": True})
        c.refresh_from_db()
        self.assertEqual(c.telefono, "523398765432")
        self.assertEqual(numeros(c), [("523398765432", True), ("523312345678", False)])

    def test_quitar_el_principal_promueve_el_siguiente(self):
        c = self.crear(telefono="3312345678")
        servicios.agregar_telefono(c, self.vendedor, {"numero": "3398765432"})
        servicios.quitar_telefono(c.telefonos.get(principal=True), self.vendedor)
        c.refresh_from_db()
        self.assertEqual((c.telefono, numeros(c)), ("523398765432", [("523398765432", True)]))
        servicios.quitar_telefono(c.telefonos.get(), self.vendedor)
        c.refresh_from_db()
        self.assertEqual((c.telefono, numeros(c)), ("", []))

    def test_actualizar_el_contacto_mueve_el_principal(self):
        c = self.crear(telefono="3312345678")
        servicios.agregar_telefono(c, self.vendedor, {"numero": "3398765432"})
        c = servicios.actualizar(c, self.vendedor, {"telefono": "3398765432"})
        self.assertEqual(numeros(c), [("523398765432", True), ("523312345678", False)])
        c = servicios.actualizar(c, self.vendedor, {"telefono": "3311112222"})
        self.assertEqual(numeros(c), [("523311112222", True), ("523312345678", False)])
        c = servicios.actualizar(c, self.vendedor, {"telefono": ""})
        self.assertEqual((c.telefono, numeros(c)), ("523312345678", [("523312345678", True)]))

    def test_numero_repetido_o_invalido_se_rechaza(self):
        c = self.crear(telefono="3312345678")
        with self.assertRaises(ValidationError):
            servicios.agregar_telefono(c, self.vendedor, {"numero": "33 1234 5678"})
        with self.assertRaises(ValidationError):
            servicios.agregar_telefono(c, self.vendedor, {"numero": "123"})

    def test_la_base_admite_un_solo_principal(self):
        c = self.crear(telefono="3312345678")
        with self.assertRaises(IntegrityError), transaction.atomic():
            TelefonoDeContacto.objects.create(contacto=c, numero="523398765432", principal=True)

    def test_fusionar_junta_los_telefonos_sin_repetir(self):
        a = self.crear(telefono="3312345678")
        b = self.crear(persona(nombre="Otra Persona"), telefono="3312345678")
        servicios.agregar_telefono(b, self.jefe, {"numero": "3398765432"})
        resultado = servicios.fusionar(a, b, self.jefe)
        self.assertEqual(numeros(a), [("523312345678", True), ("523398765432", False)])
        self.assertEqual(resultado.movidos["teléfonos"], 1)

    def test_fusionar_en_uno_sin_telefono_toma_el_principal(self):
        a = self.crear()
        b = self.crear(persona(nombre="Otra Persona"), telefono="3312345678")
        servicios.fusionar(a, b, self.jefe)
        a.refresh_from_db()
        self.assertEqual((a.telefono, numeros(a)), ("523312345678", [("523312345678", True)]))

    def test_duplicados_busca_en_los_telefonos_adicionales(self):
        c = self.crear()
        servicios.agregar_telefono(c, self.jefe, {"numero": "3312345678"})
        servicios.agregar_telefono(c, self.jefe, {"numero": "3398765432"})
        hallados = posibles_duplicados({"nombre": "Nada que ver", "telefono": "33 9876 5432"})
        self.assertEqual([(d.contacto, d.motivos) for d in hallados], [(c, [MISMO_TELEFONO])])

    def test_la_migracion_crea_un_principal_por_telefono(self):
        con = self.crear(telefono="3312345678")
        sin = self.crear(persona(nombre="Sin Teléfono"))
        TelefonoDeContacto.objects.all().delete()
        migracion = import_module("djangom.contactos.migrations.0006_telefonos")
        migracion.llenar(apps, SimpleNamespace(connection=connection))
        self.assertEqual(numeros(con), [("523312345678", True)])
        self.assertEqual(numeros(sin), [])


class AccionesTests(Base):
    def correr(self, nombre, usuario, datos):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def evento(self, hecho):
        return Evento.objects.get(ejecucion=Ejecucion.objects.get(pk=hecho.ejecucion)).nombre

    def test_agregar_actualizar_y_quitar(self):
        c = self.crear(empresa())
        hecho = self.correr("contactos.agregar_telefono", self.vendedor, {"contacto": c.pk, "numero": "3312345678"})
        self.assertEqual(self.evento(hecho), "contactos.telefono_agregado")
        t = TelefonoDeContacto.objects.get()
        hecho = self.correr("contactos.actualizar_telefono", self.vendedor, {"id": t.pk, "etiqueta": "Conmutador"})
        self.assertEqual(self.evento(hecho), "contactos.telefono_actualizado")
        detalle = self.correr("contactos.detalle", self.consulta, {"id": c.pk}).salida
        self.assertEqual([(x["numero"], x["etiqueta"], x["principal"]) for x in detalle["telefonos"]],
                         [("523312345678", "Conmutador", True)])  # fmt: skip
        hecho = self.correr("contactos.quitar_telefono", self.vendedor, {"id": t.pk})
        self.assertEqual(self.evento(hecho), "contactos.telefono_quitado")
        self.assertEqual(Contacto.objects.get(pk=c.pk).telefono, "")

    def test_consulta_no_escribe(self):
        c = self.crear()
        with self.assertRaises(acciones.SinPermiso):
            self.correr("contactos.agregar_telefono", self.consulta, {"contacto": c.pk, "numero": "3312345678"})

    @override_settings(DJANGOM={**AJUSTES, "CONTACTOS_ALCANCE_POR_RESPONSABLE": True})
    def test_telefono_de_un_contacto_ajeno_no_existe(self):
        ajeno = self.crear(responsable=self.otro_vendedor, telefono="3312345678")
        t = ajeno.telefonos.get()
        for nombre, datos in (("contactos.actualizar_telefono", {"id": t.pk, "etiqueta": "x"}),
                              ("contactos.quitar_telefono", {"id": t.pk})):  # fmt: skip
            with self.subTest(nombre), self.assertRaises(acciones.NoEncontrado):
                self.correr(nombre, self.vendedor, datos)
