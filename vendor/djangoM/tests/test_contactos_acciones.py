"""djangom.contactos por acciones: paridad con la UI (fase 1 de plataforma, nuevo).

Sin proyecto de origen: lo que una persona hace en el listado, el detalle, el formulario y la fusión lo hace un agente
por `acciones.ejecutar`, con el mismo permiso, el mismo alcance «solo mis contactos», las mismas reglas (datos
fiscales contra el SAT, responsable elegible, aviso de posibles duplicados hasta `es_otro`) y los mismos filtros del
listado. Cada escritura deja su Ejecucion con la vía y su Evento.
"""

from pathlib import Path

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.contactos import acciones as acciones_contactos
from djangom.contactos import servicios, vistas
from djangom.contactos.models import Contacto, Direccion, PersonaDeContacto
from tests.contactos_base import AJUSTES, FETCH, RFC_FISICA, RFC_MORAL, Base, User, empresa, persona
from tests.paginas import recorrer

CONTRATO = {
    "contactos.actualizar": ("escribe", "contactos.editar"),
    "contactos.actualizar_direccion": ("escribe", "contactos.editar"),
    "contactos.actualizar_persona": ("escribe", "contactos.editar"),
    "contactos.actualizar_telefono": ("escribe", "contactos.editar"),
    "contactos.agregar_direccion": ("escribe", "contactos.editar"),
    "contactos.agregar_persona": ("escribe", "contactos.editar"),
    "contactos.agregar_telefono": ("escribe", "contactos.editar"),
    "contactos.archivar": ("destructiva", "contactos.editar"),
    "contactos.buscar": ("lee", "contactos.ver"),
    "contactos.crear": ("escribe", "contactos.editar"),
    "contactos.detalle": ("lee", "contactos.ver"),
    "contactos.duplicados": ("lee", "contactos.editar"),
    "contactos.etiquetas": ("lee", "contactos.ver"),
    "contactos.fusionar": ("destructiva", "contactos.administrar"),
    "contactos.lista": ("lee", "contactos.ver"),
    "contactos.quitar_direccion": ("destructiva", "contactos.editar"),
    "contactos.quitar_persona": ("destructiva", "contactos.editar"),
    "contactos.quitar_telefono": ("destructiva", "contactos.editar"),
    "contactos.reactivar": ("escribe", "contactos.editar"),
    "contactos.responsables": ("lee", "contactos.editar"),
}
DIR = {"calle": "Calle 1", "estado": "JAL", "cp": "44100"}
solo_mios = override_settings(DJANGOM={**AJUSTES, "CONTACTOS_ALCANCE_POR_RESPONSABLE": True})


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_contactos.SIN_ACCION), [])

    def test_las_vistas_escriben_por_el_ejecutor(self):
        self.assertEqual(paridad.escrituras_directas(Path(vistas.__file__), servicios), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("contactos.")}
        self.assertEqual(propias, CONTRATO)


class EscrituraTests(Base):
    def correr(self, nombre, usuario, datos):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)
        return ejecucion

    def test_crear_con_datos_fiscales_y_etiquetas(self):
        datos = {**empresa(), "uso_cfdi": "G03", "rfc": "eje-010101-ab1", "etiquetas": ["Mayoreo", "norte"]}
        hecho = self.correr("contactos.crear", self.vendedor, datos)
        c = hecho.valor
        self.assertEqual((c.rfc, c.regimen_fiscal, c.uso_cfdi, c.responsable), (RFC_MORAL, "601", "G03", self.vendedor))
        self.assertEqual(sorted(e.nombre for e in c.etiquetas.all()), ["Mayoreo", "norte"])
        self.assertEqual(self.bitacora(hecho, "contactos.creado").object_id, str(c.pk))
        self.assertEqual(hecho.salida["id"], c.pk)
        sin = self.correr("contactos.crear", self.vendedor, persona(nombre="Sin dueño", responsable=None)).valor
        self.assertIsNone(sin.responsable)

    def test_crear_con_las_reglas_del_sat_y_del_formulario(self):
        casos = [
            ({"tipo": "empresa", "nombre": "X", "rfc": RFC_FISICA}, "lleva RFC de 12 caracteres"),
            ({"tipo": "empresa", "nombre": "X", "rfc": RFC_MORAL, "cp_fiscal": "44100"}, "Elige el régimen fiscal"),
            ({**empresa(nombre="X"), "regimen_fiscal": "612"}, "no es de persona moral"),
            ({**empresa(nombre="X"), "cp_fiscal": "4410"}, "código postal"),
            ({**empresa(nombre="X"), "uso_cfdi": "D01"}, "no aplica al régimen 601"),
            ({"nombre": "X", "responsable": 99999}, "Ese responsable no existe"),
        ]
        for datos, mensaje in casos:
            with self.subTest(mensaje=mensaje), self.assertRaisesMessage(acciones.ReglaDeNegocio, mensaje):
                self.correr("contactos.crear", self.vendedor, datos)
        baja = User.objects.create_user("baja", is_active=False)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ya no está activo"):
            self.correr("contactos.crear", self.vendedor, {"nombre": "X", "responsable": baja.pk})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("contactos.crear", self.vendedor, {"nombre": "X", "activo": False})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("contactos.crear", self.consulta, {"nombre": "X"})
        self.assertFalse(Contacto.objects.exists())

    def test_crear_avisa_de_duplicados_hasta_es_otro(self):
        existente = self.crear()
        datos = {"tipo": "empresa", "nombre": "ejemplo industrial"}
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Ya hay un contacto que se parece a este.") as caso:
            self.correr("contactos.crear", self.vendedor, datos)
        self.assertIn(f"#{existente.pk}, mismo nombre", caso.exception.mensaje)
        self.assertEqual(caso.exception.errores[0]["campo"], "es_otro")
        nuevo = self.correr("contactos.crear", self.vendedor, {**datos, "es_otro": True}).valor
        self.assertEqual(Contacto.objects.count(), 2)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Ya hay un contacto con ese RFC."):
            self.correr("contactos.crear", self.vendedor, {**empresa(nombre="Otro"), "es_otro": True})
        self.assertNotEqual(nuevo.pk, existente.pk)

    def test_actualizar_solo_lo_que_viene(self):
        c = self.crear(etiquetas=["Mayoreo"], correo="a@ejemplo.mx", responsable=self.vendedor)
        hecho = self.correr("contactos.actualizar", self.vendedor, {"id": c.pk, "telefono": "33 1234 5678"})
        c.refresh_from_db()
        self.assertEqual((c.telefono, c.correo, c.rfc), ("523312345678", "a@ejemplo.mx", RFC_MORAL))
        self.assertEqual([e.nombre for e in c.etiquetas.all()], ["Mayoreo"])
        self.bitacora(hecho, "contactos.actualizado")
        self.correr("contactos.actualizar", self.vendedor, {"id": c.pk, "etiquetas": [], "responsable": None})
        c.refresh_from_db()
        self.assertEqual((c.etiquetas.count(), c.responsable), (0, None))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Elige el régimen fiscal"):
            self.correr("contactos.actualizar", self.vendedor, {"id": c.pk, "regimen_fiscal": ""})
        self.crear(persona(nombre="Norte Comercial"))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "se parece"):
            self.correr("contactos.actualizar", self.vendedor, {"id": c.pk, "nombre": "Norte Comercial SA"})

    @solo_mios
    def test_lo_ajeno_no_se_encuentra(self):
        ajeno = self.crear(empresa(responsable=self.otro_vendedor))
        d = servicios.agregar_direccion(ajeno, self.jefe, DIR)
        p = servicios.agregar_persona(ajeno, self.jefe, {"nombre": "Laura"})
        pasos = [
            ("contactos.actualizar", {"id": ajeno.pk, "nombre": "Mío"}),
            ("contactos.archivar", {"id": ajeno.pk}),
            ("contactos.agregar_direccion", {"contacto": ajeno.pk, **DIR}),
            ("contactos.actualizar_direccion", {"id": d.pk, "calle": "Otra"}),
            ("contactos.quitar_direccion", {"id": d.pk}),
            ("contactos.agregar_persona", {"contacto": ajeno.pk, "nombre": "Pepe"}),
            ("contactos.actualizar_persona", {"id": p.pk, "nombre": "Otra"}),
            ("contactos.quitar_persona", {"id": p.pk}),
            ("contactos.detalle", {"id": ajeno.pk}),
            ("contactos.duplicados", {"id": ajeno.pk}),
        ]
        for nombre, datos in pasos:
            with self.subTest(nombre), self.assertRaises(acciones.NoEncontrado):
                self.correr(nombre, self.vendedor, datos)
        self.assertEqual((Direccion.objects.get().calle, PersonaDeContacto.objects.get().nombre), ("Calle 1", "Laura"))

    def test_archivar_y_reactivar(self):
        c = self.crear()
        hecho = self.correr("contactos.archivar", self.vendedor, {"id": c.pk, "nota": "Cerró"})
        self.assertFalse(Contacto.objects.get(pk=c.pk).activo)
        self.bitacora(hecho, "contactos.archivado")
        hecho = self.correr("contactos.reactivar", self.vendedor, {"id": c.pk})
        self.assertTrue(Contacto.objects.get(pk=c.pk).activo)
        self.bitacora(hecho, "contactos.reactivado")
        with self.assertRaises(acciones.SinPermiso):
            self.correr("contactos.archivar", self.consulta, {"id": c.pk})

    def test_direcciones(self):
        c = self.crear()
        hecho = self.correr("contactos.agregar_direccion", self.vendedor, {"contacto": c.pk, **DIR, "tipo": "fiscal"})
        d = hecho.valor
        self.assertEqual((d.contacto, d.tipo, d.principal), (c, "fiscal", True))
        self.assertEqual(self.bitacora(hecho, "contactos.direccion_agregada").object_id, str(c.pk))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Elige el estado."):
            self.correr("contactos.agregar_direccion", self.vendedor, {"contacto": c.pk, "calle": "X", "cp": "44100"})
        hecho = self.correr("contactos.actualizar_direccion", self.vendedor, {"id": d.pk, "numero_exterior": "12"})
        d.refresh_from_db()
        self.assertEqual((d.calle, d.numero_exterior, d.tipo), ("Calle 1", "12", "fiscal"))
        self.bitacora(hecho, "contactos.direccion_actualizada")
        hecho = self.correr("contactos.quitar_direccion", self.vendedor, {"id": d.pk})
        self.assertFalse(Direccion.objects.exists())
        self.assertEqual(hecho.salida["id"], c.pk)
        self.bitacora(hecho, "contactos.direccion_quitada")

    def test_personas(self):
        c = self.crear()
        hecho = self.correr("contactos.agregar_persona", self.vendedor, {"contacto": c.pk, "nombre": "Laura"})
        p = hecho.valor
        self.assertTrue(p.principal)
        self.bitacora(hecho, "contactos.persona_agregada")
        hecho = self.correr("contactos.actualizar_persona", self.vendedor, {"id": p.pk, "puesto": "Compras"})
        p.refresh_from_db()
        self.assertEqual((p.nombre, p.puesto), ("Laura", "Compras"))
        self.bitacora(hecho, "contactos.persona_actualizada")
        individuo = self.crear(persona())
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Las personas de contacto son de una empresa"):
            self.correr("contactos.agregar_persona", self.vendedor, {"contacto": individuo.pk, "nombre": "Pepe"})
        hecho = self.correr("contactos.quitar_persona", self.vendedor, {"id": p.pk})
        self.assertFalse(PersonaDeContacto.objects.exists())
        self.bitacora(hecho, "contactos.persona_quitada")

    def test_fusionar(self):
        a = self.crear(empresa(rfc="", regimen_fiscal="", cp_fiscal="", nombre="Norte"))
        b = self.crear(empresa(nombre="Norte SA", correo="b@norte.mx"))
        servicios.agregar_direccion(b, self.jefe, DIR)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("contactos.fusionar", self.vendedor, {"id": a.pk, "eliminar": b.pk})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Elige dos contactos distintos."):
            self.correr("contactos.fusionar", self.jefe, {"id": a.pk, "eliminar": a.pk})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("contactos.fusionar", self.jefe, {"id": a.pk, "eliminar": b.pk + 999})
        hecho = self.correr("contactos.fusionar", self.jefe, {"id": a.pk, "eliminar": b.pk, "nota": "Era el mismo"})
        self.assertFalse(Contacto.objects.filter(pk=b.pk).exists())
        a.refresh_from_db()
        self.assertEqual((a.rfc, a.correo, Direccion.objects.get().contacto), (RFC_MORAL, "b@norte.mx", a))
        self.assertEqual(hecho.salida["eliminado"], {"id": b.pk, "texto": "Norte SA"})
        self.assertEqual((hecho.salida["movidos"], hecho.salida["total"]), ({"direcciones": 1}, 1))
        self.assertEqual(self.bitacora(hecho, "contactos.fusionado").object_id, str(a.pk))

    def test_la_pantalla_pasa_por_el_ejecutor(self):
        c = self.crear()
        self.client.force_login(self.vendedor)
        self.client.post(reverse("djangom_contactos:archivar", args=[c.pk]))
        ejecucion = Ejecucion.objects.get(accion="contactos.archivar")
        self.assertEqual((ejecucion.via, ejecucion.usuario, ejecucion.resultado), ("web", self.vendedor, Resultado.OK))
        r = self.client.post(reverse("djangom_contactos:nuevo"), {**empresa(nombre="Otro"), "es_otro": "1"})
        self.assertContains(r, "Ya hay un contacto con ese RFC", status_code=422)


class LecturaTests(Base):
    def setUp(self):
        self.norte = self.crear(empresa(nombre="Norte Industrial", responsable=self.vendedor), etiquetas=["Mayoreo"])
        self.sur = self.crear(persona(nombre="Sur Pérez", es_proveedor=True, es_cliente=False, telefono="3312345678"))
        self.viejo = self.crear(persona(nombre="Norte Viejo", responsable=self.vendedor))
        servicios.archivar(self.viejo, self.jefe)
        servicios.agregar_persona(self.norte, self.jefe, {"nombre": "Laura Sur", "telefono": "33 9999 0000"})
        self.mayoreo = self.norte.etiquetas.get()

    def por_vista(self, usuario, params):
        self.client.force_login(usuario)
        r = self.client.get(reverse("djangom_contactos:listado"), params, **FETCH)
        return [c["id"] for c in r.json()["resultados"]]

    def por_accion(self, usuario, datos):
        return [c["id"] for c in acciones.ejecutar("contactos.lista", usuario, datos, via="mcp").salida["contactos"]]

    def casos(self):
        return [
            ({}, {}),
            ({"q": "sur"}, {"q": "sur"}),
            ({"q": "33 1234 5678"}, {"q": "33 1234 5678"}),
            ({"tipo": "persona"}, {"tipo": "persona"}),
            ({"rol": "proveedor"}, {"rol": "proveedor"}),
            ({"etiqueta": str(self.mayoreo.pk)}, {"etiqueta": self.mayoreo.pk}),
            ({"responsable": "yo"}, {"responsable": "yo"}),
            ({"responsable": "sin"}, {"responsable": "sin"}),
            (
                {"responsable": str(self.vendedor.pk), "estado": "todos"},
                {"responsable": self.vendedor.pk, "estado": "todos"},
            ),
            ({"estado": "archivados"}, {"estado": "archivados"}),
        ]

    def test_lista_da_lo_mismo_que_la_vista(self):
        for params, datos in self.casos():
            with self.subTest(params=params):
                self.assertEqual(self.por_accion(self.vendedor, datos), self.por_vista(self.vendedor, params))

    @solo_mios
    def test_lista_con_alcance_y_tope(self):
        for params, datos in self.casos():
            with self.subTest(params=params):
                self.assertEqual(self.por_accion(self.vendedor, datos), self.por_vista(self.vendedor, params))
        salida = acciones.ejecutar("contactos.lista", self.jefe, {"estado": "todos", "limite": 1}).salida
        self.assertEqual((len(salida["contactos"]), salida["total"], salida["ocultas"]), (1, 3, 2))
        fila = salida["contactos"][0]
        self.assertEqual((fila["nombre"], fila["etiquetas"], fila["responsable"]["nombre"]),
                         ("Norte Industrial", ["Mayoreo"], "Beto Ventas"))  # fmt: skip
        with self.assertRaises(acciones.EntradaInvalida):
            acciones.ejecutar("contactos.lista", self.jefe, {"estado": "borrados"})
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("contactos.lista", self.sin_rol, {}, via="mcp")

    def test_buscar_da_lo_mismo_que_la_vista(self):
        self.client.force_login(self.consulta)
        for datos in ({"q": "norte"}, {"q": "sur"}, {"q": "sur", "tipo": "proveedor"}, {"q": "  "}):
            with self.subTest(datos=datos):
                vista = self.client.get(reverse("djangom_contactos:buscar"), datos, **FETCH).json()
                self.assertEqual(acciones.ejecutar("contactos.buscar", self.consulta, datos, via="mcp").salida, vista)

    def test_paginas(self):
        self.crear(persona(nombre="Oeste Ruiz"), etiquetas=["Menudeo"])
        recorrer(self, "contactos.lista", self.jefe, {"estado": "todos"}, "contactos")
        recorrer(self, "contactos.etiquetas", self.jefe, {}, "etiquetas")
        recorrer(self, "contactos.responsables", self.jefe, {}, "responsables")

    def test_detalle(self):
        servicios.agregar_direccion(self.norte, self.jefe, DIR)
        salida = acciones.ejecutar("contactos.detalle", self.consulta, {"id": self.norte.pk}, via="mcp").salida
        self.assertEqual((salida["rfc"], salida["regimen_fiscal"], salida["datos_fiscales_completos"]),
                         (RFC_MORAL, "601", True))  # fmt: skip
        self.assertEqual(salida["direcciones"][0]["texto"], Direccion.objects.get().texto)
        self.assertEqual(
            [(p["nombre"], p["telefono"]) for p in salida["personas"]], [("Laura Sur", "+52 33 9999 0000")]
        )

    def test_duplicados_como_la_pantalla_de_fusionar(self):
        otro = self.crear(empresa(nombre="Norte Industrial SA", rfc="", regimen_fiscal="", cp_fiscal=""))
        self.client.force_login(self.jefe)
        r = self.client.get(reverse("djangom_contactos:fusionar", args=[self.norte.pk]))
        vista = [(c.pk, motivos) for c, motivos in r.context["candidatos"]]
        salida = acciones.ejecutar("contactos.duplicados", self.jefe, {"id": self.norte.pk}, via="mcp").salida
        self.assertEqual([(d["id"], " y ".join(d["motivos"])) for d in salida["duplicados"]], vista)
        self.assertIn(otro.pk, [d["id"] for d in salida["duplicados"]])
        por_datos = acciones.ejecutar("contactos.duplicados", self.vendedor, {"nombre": "norte industrial"}).salida
        self.assertEqual({d["id"] for d in por_datos["duplicados"]}, {self.norte.pk, otro.pk})
        with self.assertRaises(acciones.EntradaInvalida):
            acciones.ejecutar("contactos.duplicados", self.jefe, {"id": self.norte.pk, "nombre": "x"})
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("contactos.duplicados", self.consulta, {"nombre": "x"})

    def test_etiquetas_y_responsables(self):
        salida = acciones.ejecutar("contactos.etiquetas", self.consulta, via="mcp").salida
        self.assertEqual(salida["etiquetas"], [{"id": self.mayoreo.pk, "nombre": "Mayoreo", "tono": "neutro"}])
        User.objects.create_user("baja", is_active=False)
        salida = acciones.ejecutar("contactos.responsables", self.vendedor, via="mcp").salida
        self.assertIn({"id": self.vendedor.pk, "nombre": "Beto Ventas"}, salida["responsables"])
        self.assertNotIn("baja", [p["nombre"] for p in salida["responsables"]])
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("contactos.responsables", self.consulta, via="mcp")
