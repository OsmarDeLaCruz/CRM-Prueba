"""Pantallas de levantamientos, formulario público, portal de clientes y solicitudes del portal."""

import base64
from datetime import timedelta
from decimal import Decimal as D

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from djangom.adjuntos.models import Adjunto
from djangom.web.contrasena_temporal import quitar_contrasena_temporal

from comercial import servicios as s
from comercial.models import (
    CuentaPortal,
    EstadoLevantamiento,
    EstadoSolicitudPortal,
    FichaCliente,
    Levantamiento,
    PiezaPortal,
    SolicitudPortal,
)
from nucleo.empresa import SESION_EMPRESA
from nucleo.tests import fabrica
from nucleo.tests.base import Base

L = EstadoLevantamiento
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def png(nombre="placa.png"):
    return SimpleUploadedFile(nombre, PNG, content_type="image/png")


class Escenario(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.cdm = fabrica.razon("CDM")
        self.cliente = fabrica.cliente()

    def lev(self, usuario, razon=None, **datos):
        return s.crear_levantamiento(usuario, razon_social=razon or self.coe, datos={"cliente": self.cliente, **datos})


class Listado(Escenario):
    def test_direccion_ve_todo_y_filtra_por_empresa(self):
        u = self.entrar("direccion")
        a, b = self.lev(u, aplicacion="Leche"), self.lev(u, self.cdm, aplicacion="Jarabe", cliente=None)
        r = self.client.get(reverse("comercial:levantamientos"))
        self.assertContains(r, a.folio)
        self.assertContains(r, b.folio)
        self.assertContains(r, reverse("comercial:levantamiento_detalle", args=[a.pk]))
        sesion = self.client.session
        sesion[SESION_EMPRESA] = self.cdm.pk
        sesion.save()
        r = self.client.get(reverse("comercial:levantamientos"))
        self.assertNotContains(r, a.folio)
        self.assertContains(r, b.folio)

    def test_busqueda_estado_y_periodo(self):
        u = self.entrar("direccion")
        a, b = self.lev(u, aplicacion="Leche entera"), self.lev(u, aplicacion="Jarabe")
        r = self.client.get(reverse("comercial:levantamientos"), {"q": "leche"})
        self.assertContains(r, a.folio)
        self.assertNotContains(r, b.folio)
        hoy = timezone.localdate()
        r = self.client.get(reverse("comercial:levantamientos"), {"periodo": "mes", "mes": hoy.month, "anio": hoy.year - 1})
        self.assertNotContains(r, a.folio)

    def test_ambar_tras_siete_dias(self):
        u = self.entrar("direccion")
        a = self.lev(u)
        Levantamiento.objects.filter(pk=a.pk).update(actualizado=timezone.now() - timedelta(days=9))
        self.assertContains(self.client.get(reverse("comercial:levantamientos")), "9 d")

    def test_ventas_solo_lo_suyo(self):
        otro = self.usuario("ventas", "otro@prueba.mx")
        ajeno = self.lev(otro)
        u = self.entrar("ventas")
        propio = self.lev(u)
        r = self.client.get(reverse("comercial:levantamientos"))
        self.assertContains(r, propio.folio)
        self.assertNotContains(r, ajeno.folio)
        self.assertEqual(self.client.get(reverse("comercial:levantamiento_detalle", args=[ajeno.pk])).status_code, 404)

    def test_sin_acceso(self):
        for rol in ("compras", "almacen", "cliente_portal"):
            with self.subTest(rol):
                self.client.force_login(self.usuario(rol, f"{rol}@x.mx"))
                self.assertEqual(self.client.get(reverse("comercial:levantamientos")).status_code, 403)


class Detalle(Escenario):
    def test_alta_crea_al_guardar(self):
        self.entrar("ventas")
        url = reverse("comercial:levantamiento_nuevo")
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertFalse(Levantamiento.objects.exists())
        r = self.client.post(url, {"razon_social": self.coe.pk, "cliente": self.cliente.pk, "aplicacion": "Leche"})
        lev = Levantamiento.objects.get()
        self.assertRedirects(r, reverse("comercial:levantamiento_detalle", args=[lev.pk]))
        self.assertTrue(lev.folio.startswith("COE-LV-"))

    def test_guardar_secciones_y_multiples(self):
        u = self.entrar("ventas")
        lev = self.lev(u)
        r = self.client.post(reverse("comercial:levantamiento_detalle", args=[lev.pk]), {
            "cliente": self.cliente.pk, "aplicacion": "Leche", "flujo_valor": "12", "flujo_unidad": "m3/h",
            "caracteristicas": ["sanitario", "corrosivo"], "normas_sanitarias": ["FDA"],
            "observaciones_tecnicas": "Bomba lobular",
        })  # fmt: skip
        self.assertEqual(r.status_code, 302)
        lev.refresh_from_db()
        self.assertEqual(lev.caracteristicas, ["sanitario", "corrosivo"])
        self.assertEqual(lev.flujo_valor, D("12"))
        self.assertEqual(lev.observaciones_tecnicas, "Bomba lobular")
        r = self.client.get(reverse("comercial:levantamiento_detalle", args=[lev.pk]))
        self.assertContains(r, "6. Uso interno COEBSA")
        self.assertContains(r, "Historial")

    def test_listo_exige_minimos(self):
        u = self.entrar("ventas")
        lev = self.lev(u)
        url = reverse("comercial:levantamiento_estado", args=[lev.pk])
        self.client.post(url, {"estado": L.EN_REVISION})
        r = self.client.post(url, {"estado": L.LISTO}, follow=True)
        self.assertContains(r, "Faltan datos mínimos")
        lev.refresh_from_db()
        self.assertEqual(lev.estado, L.EN_REVISION)

    def test_taller_solo_ve(self):
        lev = self.lev(self.usuario("direccion"))
        self.entrar("taller")
        url = reverse("comercial:levantamiento_detalle", args=[lev.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, {"aplicacion": "x"}).status_code, 403)
        self.assertEqual(self.client.post(reverse("comercial:levantamiento_enlace", args=[lev.pk])).status_code, 403)

    def test_enlace_generar_y_revocar(self):
        u = self.entrar("ventas")
        lev = self.lev(u)
        url = reverse("comercial:levantamiento_enlace", args=[lev.pk])
        self.client.post(url, {"accion": "generar"})
        lev.refresh_from_db()
        self.assertTrue(lev.enlace_vigente)
        self.assertContains(self.client.get(reverse("comercial:levantamiento_detalle", args=[lev.pk])),
                            f"/levantamiento/{lev.token}/")  # fmt: skip
        self.client.post(url, {"accion": "revocar"})
        lev.refresh_from_db()
        self.assertIsNone(lev.token)

    def test_archivos_subir_bajar_quitar(self):
        u = self.entrar("ventas")
        lev = self.lev(u)
        from djangom.adjuntos import servicios as adjuntos

        tipo = adjuntos.tipos_para(lev).get(nombre="Placa de datos")
        self.client.post(reverse("comercial:levantamiento_archivos", args=[lev.pk]),
                         {"tipo": tipo.pk, "archivos": [png(), png("otra.png")]})  # fmt: skip
        self.assertEqual(adjuntos.adjuntos_de(lev).count(), 2)
        a = adjuntos.adjuntos_de(lev).first()
        r = self.client.get(reverse("comercial:levantamiento_archivo", args=[lev.pk, a.pk]))
        self.assertEqual(r.status_code, 200)
        self.client.post(reverse("comercial:levantamiento_archivo_quitar", args=[lev.pk, a.pk]))
        self.assertEqual(adjuntos.adjuntos_de(lev).count(), 1)
        otro = self.usuario("ventas", "otro@prueba.mx")
        self.client.force_login(otro)
        self.assertEqual(self.client.get(reverse("comercial:levantamiento_archivo", args=[lev.pk, a.pk])).status_code, 404)

    def test_crear_cotizacion_enlaza_al_editor(self):
        u = self.entrar("ventas")
        lev = self.lev(u)
        r = self.client.get(reverse("comercial:levantamiento_detalle", args=[lev.pk]))
        try:
            esperado = reverse("comercial:cotizacion_nueva") + f"?levantamiento={lev.pk}"
        except Exception:  # la pantalla del editor es de otra área
            return
        self.assertContains(r, esperado)


class Publico(Escenario):
    def setUp(self):
        super().setUp()
        self.u = self.usuario("ventas")
        self.l = self.lev(self.u)
        self.token = s.generar_enlace(self.l, self.u)
        self.url = reverse("levantamiento_publico", args=[self.token])

    def test_sin_sesion_sin_seccion_interna(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Uso interno")
        self.assertNotContains(r, 'name="cliente"')

    def test_guardar_avance_ignora_campos_internos_y_sube_archivo(self):
        from djangom.adjuntos import servicios as adjuntos

        tipo = adjuntos.tipos_para(self.l).get(nombre="Croquis")
        r = self.client.post(self.url, {"accion": "guardar", "aplicacion": "Agua", "observaciones_tecnicas": "hack",
                                        "tipo": tipo.pk, "archivos": png("croquis.png")})  # fmt: skip
        self.assertRedirects(r, self.url)
        self.l.refresh_from_db()
        self.assertEqual(self.l.aplicacion, "Agua")
        self.assertEqual(self.l.observaciones_tecnicas, "")
        self.assertEqual(Adjunto.objects.filter(object_id=str(self.l.pk)).count(), 1)

    def test_enviar_invalida_el_enlace(self):
        r = self.client.post(self.url, {"accion": "enviar", "aplicacion": "Agua"})
        self.assertContains(r, "Solicitud enviada")
        self.l.refresh_from_db()
        self.assertEqual(self.l.estado, L.EN_REVISION)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 404)
        self.assertContains(r, "ya no está disponible", status_code=404)

    def test_vencido(self):
        Levantamiento.objects.filter(pk=self.l.pk).update(token_expira=timezone.localdate() - timedelta(days=1))
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_archivo_no_permitido(self):
        from djangom.adjuntos import servicios as adjuntos

        tipo = adjuntos.tipos_para(self.l).first()
        malo = SimpleUploadedFile("x.exe", b"MZ\x90\x00", content_type="application/octet-stream")
        r = self.client.post(self.url, {"accion": "guardar", "tipo": tipo.pk, "archivos": malo})
        self.assertEqual(r.status_code, 422)
        self.assertFalse(Adjunto.objects.exists())

    def test_tope_de_envios(self):
        from comercial import vistas_levantamientos as v

        for _ in range(v.PUBLICO_ENVIOS_HORA):
            self.client.post(self.url, {"accion": "guardar"})
        self.assertEqual(self.client.post(self.url, {"accion": "guardar"}).status_code, 429)


class Portal(Escenario):
    def setUp(self):
        super().setUp()
        self.admin = self.usuario("direccion")
        self.bomba = fabrica.producto("00-1030-55", precio="1000", existencia=10)
        self.sello = fabrica.producto("00-2040-11", precio="100", existencia=0)
        self.ajena = fabrica.producto("99-0000-01", precio="10")
        s.activar_portal(self.cliente, self.admin)
        s.guardar_pieza_portal(self.cliente, self.admin, producto=self.bomba, datos={"alias_cliente": "Bomba de leche"})
        s.guardar_pieza_portal(self.cliente, self.admin, producto=self.sello)
        cuenta = s.alta_cuenta_portal(self.cliente, self.admin, nombre="Ana", apellidos="", correo="ana@cliente.mx",
                                      contrasena="x-temporal-123")  # fmt: skip
        self.cuenta = cuenta.usuario
        quitar_contrasena_temporal(self.cuenta)
        otro = fabrica.cliente("Otro cliente")
        SolicitudPortal.objects.create(cliente=otro, producto=self.ajena, cantidad=1)

    def test_cliente_ve_sus_piezas_y_disponibilidad(self):
        self.client.force_login(self.cuenta)
        r = self.client.get(reverse("portal:inicio"))
        self.assertContains(r, "Bomba de leche")
        self.assertContains(r, "Sin existencia")
        self.assertNotContains(r, self.ajena.codigo)
        for pestana in ("equipos", "remisiones", "solicitudes"):
            self.assertEqual(self.client.get(reverse("portal:inicio"), {"pestana": pestana}).status_code, 200)

    def piezas(self):
        r = self.client.get(reverse("portal:inicio"))
        return {p.producto.codigo: d for p, d in r.context["piezas"]}

    def test_disponibilidad_de_la_razon_que_le_vende(self):
        # El sello solo tiene existencia en CDM. Sin cotizaciones le vende COEBSA (dueña del almacén por defecto):
        # no ve lo de CDM aunque la suma de las empresas lo tenga.
        fabrica.existencia(self.sello, self.cdm, 4)
        FichaCliente.objects.filter(contacto=self.cliente).update(portal_mostrar_cantidad=True)
        self.client.force_login(self.cuenta)
        self.assertEqual(s.razon_que_vende(self.cliente), self.coe)
        piezas = self.piezas()
        self.assertEqual(piezas[self.bomba.codigo]["cantidad"], 10)
        self.assertEqual(piezas[self.sello.codigo]["tono"], "error")
        # Su cotización más reciente es de CDM: ve el almacén de CDM.
        vende = self.usuario("ventas", "vende@prueba.mx")
        cot = s.guardar_cotizacion(None, vende, razon_social=self.cdm, datos={"cliente": self.cliente},
                                   partidas=[{"producto": self.sello, "cantidad": 1}])  # fmt: skip
        self.assertEqual(s.razon_que_vende(self.cliente), self.cdm)
        piezas = self.piezas()
        self.assertEqual(piezas[self.sello.codigo]["cantidad"], 4)
        self.assertEqual(piezas[self.bomba.codigo]["tono"], "error")
        # Cancelada ya no cuenta: vuelve a COEBSA.
        type(cot).objects.filter(pk=cot.pk).update(estado="cancelada")
        self.assertEqual(s.razon_que_vende(self.cliente), self.coe)

    def test_solicitar_solo_lo_suyo(self):
        self.client.force_login(self.cuenta)
        r = self.client.post(reverse("portal:solicitar"), {f"cantidad_{self.bomba.pk}": "3",
                                                          f"cantidad_{self.sello.pk}": "0", "mensaje": "Urgente"})
        self.assertEqual(r.status_code, 302)
        sol = SolicitudPortal.objects.get(cliente=self.cliente)
        self.assertEqual((sol.cantidad, sol.mensaje), (D("3"), "Urgente"))
        self.client.post(reverse("portal:solicitar"), {f"cantidad_{self.ajena.pk}": "2"})
        self.assertEqual(SolicitudPortal.objects.filter(cliente=self.cliente).count(), 1)
        r = self.client.get(reverse("portal:inicio"), {"pestana": "solicitudes"})
        self.assertNotContains(r, self.ajena.codigo)

    def test_portal_deshabilitado(self):
        FichaCliente.objects.filter(contacto=self.cliente).update(portal_activo=False)
        self.client.force_login(self.cuenta)
        self.assertContains(self.client.get(reverse("portal:inicio")), "no está habilitado")

    def test_cliente_portal_sin_lo_interno(self):
        self.client.force_login(self.cuenta)
        for nombre in ("comercial:solicitudes_portal", "comercial:levantamientos"):
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 403)

    def test_atender_y_cotizar(self):
        sol = SolicitudPortal.objects.create(cliente=self.cliente, producto=self.bomba, cantidad=2, mensaje="ojo")
        self.client.force_login(self.admin)
        r = self.client.get(reverse("comercial:solicitudes_portal"))
        self.assertContains(r, self.bomba.codigo)
        self.client.post(reverse("comercial:solicitudes_portal_accion"), {"accion": "atender", "solicitud": [sol.pk]})
        sol.refresh_from_db()
        self.assertEqual(sol.estado, EstadoSolicitudPortal.ATENDIDA)
        self.client.post(reverse("comercial:solicitudes_portal_accion"), {"unica": sol.pk})
        sol.refresh_from_db()
        self.assertEqual(sol.estado, EstadoSolicitudPortal.COTIZADA)
        self.assertEqual(sol.cotizacion.venta.cliente, self.cliente)
        self.assertEqual(sol.cotizacion.venta.partidas.get().precio_unitario, D("1000"))

    def test_cotizar_sale_a_nombre_de_la_razon_que_le_vende_al_cliente(self):
        previa = SolicitudPortal.objects.create(cliente=self.cliente, producto=self.bomba, cantidad=1)
        s.cotizar_solicitudes([previa], self.admin, razon_social=self.cdm)
        sol = SolicitudPortal.objects.create(cliente=self.cliente, producto=self.bomba, cantidad=2)
        self.client.force_login(self.admin)
        sesion = self.client.session
        sesion[SESION_EMPRESA] = self.coe.pk
        sesion.save()
        self.client.post(reverse("comercial:solicitudes_portal_accion"), {"unica": sol.pk})
        sol.refresh_from_db()
        self.assertEqual(sol.cotizacion.razon_social, self.cdm)

    def test_ventas_solo_solicitudes_de_sus_clientes(self):
        self.entrar("ventas")
        r = self.client.get(reverse("comercial:solicitudes_portal"), {"estado": "todas"})
        self.assertNotContains(r, self.ajena.codigo)

    def test_portal_cliente_alta_de_cuenta_y_pieza(self):
        self.client.force_login(self.admin)
        url = reverse("comercial:portal_cliente", args=[self.cliente.pk])
        self.assertContains(self.client.get(url), "ana@cliente.mx")
        r = self.client.post(url, {"accion": "cuenta", "nombre": "Luis", "correo": "luis@cliente.mx"})
        self.assertContains(r, "Contraseña temporal")
        nueva = CuentaPortal.objects.get(usuario__username="luis@cliente.mx")
        self.assertEqual(nueva.cliente, self.cliente)
        self.client.post(url, {"accion": "pieza", "producto": self.ajena.pk, "alias_cliente": "Empaque"})
        self.assertTrue(PiezaPortal.objects.filter(cliente=self.cliente, producto=self.ajena, activo=True).exists())
        self.client.post(url, {"accion": "cuenta_activo", "cuenta": nueva.pk, "activo": "0"})
        nueva.refresh_from_db()
        self.assertFalse(nueva.usuario.is_active)

    def test_portal_cliente_sin_permiso(self):
        self.entrar("taller")
        self.assertEqual(self.client.get(reverse("comercial:portal_cliente", args=[self.cliente.pk])).status_code, 403)


class ServiciosPortal(Escenario):
    def setUp(self):
        super().setUp()
        self.admin = self.usuario("direccion")

    def test_cotizar_convierte_moneda_y_exige_un_cliente(self):
        from django.core.exceptions import ValidationError

        from nucleo.models import Parametros

        usd = fabrica.producto("US-1", precio="10")
        usd.moneda = "USD"
        usd.save()
        tc = Parametros.actuales().tc_usd
        a = SolicitudPortal.objects.create(cliente=self.cliente, producto=usd, cantidad=1)
        b = SolicitudPortal.objects.create(cliente=fabrica.cliente("Otro"), producto=usd, cantidad=1)
        with self.assertRaises(ValidationError):
            s.cotizar_solicitudes([a, b], self.admin, razon_social=self.coe)
        cot = s.cotizar_solicitudes([a], self.admin, razon_social=self.coe)
        self.assertEqual(cot.venta.partidas.get().precio_unitario, (D("10") * tc).quantize(D("0.01")))
        with self.assertRaises(ValidationError):
            s.cotizar_solicitudes([a], self.admin, razon_social=self.coe)

    def test_correo_repetido(self):
        from django.core.exceptions import ValidationError

        s.alta_cuenta_portal(self.cliente, self.admin, nombre="A", apellidos="", correo="a@x.mx", contrasena="x-123-abc")
        with self.assertRaises(ValidationError):
            s.alta_cuenta_portal(self.cliente, self.admin, nombre="B", apellidos="", correo="A@x.mx", contrasena="x")

    def test_guardar_levantamiento_cotizado_no_se_edita(self):
        from django.core.exceptions import ValidationError

        lev = self.lev(self.admin)
        Levantamiento.objects.filter(pk=lev.pk).update(estado=L.COTIZADO)
        with self.assertRaises(ValidationError):
            s.guardar_levantamiento(lev, self.admin, {"aplicacion": "x"})
