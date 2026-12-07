"""Adjuntos: quien no llega al módulo del registro dueño no llega a sus archivos, por ninguna ruta ni por /media/.

Las listas salen de nucleo.roles.MATRIZ: «ver» es tener alguna letra del módulo dueño y «editar», tener C o E. Con «P»,
una fila ajena responde 404. El contacto que es cliente y proveedor a la vez lo ve quien llegue por cualquiera de los dos.
"""

from pathlib import Path

from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from djangom.adjuntos import servicios as adjuntos
from djangom.adjuntos.models import Adjunto
from djangom.conf import ajuste
from djangom.contactos.models import Contacto

from abasto import servicios as compras
from comercial import servicios as comercial
from comercial import servicios_crm as crm
from comercial.models import PartidaCotizacion
from nucleo import adjuntos as acceso
from operacion import servicios as operacion
from operacion import servicios_equipos

from . import fabrica
from .base import MEDIA, Base

ROLES = ("direccion", "administracion", "ventas", "compras", "almacen", "taller", "cliente_portal")
PNG = b"\x89PNG\r\n\x1a\n"

# Dueño -> (roles que lo ven, roles que lo editan). Dirección siempre: su rol es «todo».
ACCESO = {
    "cliente": ("direccion administracion ventas", "direccion administracion ventas"),
    "proveedor": ("direccion administracion compras", "direccion administracion compras"),
    "ambos": ("direccion administracion ventas compras", "direccion administracion ventas compras"),
    "ot": ("direccion administracion ventas compras almacen taller", "direccion administracion ventas taller"),
    "levantamiento": ("direccion administracion ventas taller", "direccion administracion ventas"),
    "acta": ("direccion administracion ventas compras almacen taller", "direccion administracion ventas taller"),
    "remision": ("direccion administracion ventas almacen", "direccion administracion ventas almacen"),
    "cotizacion": ("direccion administracion ventas compras", "direccion administracion ventas"),
    "producto": ("direccion administracion ventas compras almacen taller", "direccion administracion almacen"),
    "oportunidad": ("direccion administracion ventas", "direccion administracion ventas"),
    "solicitud": ("direccion administracion ventas compras", "direccion administracion compras"),
}


def _archivo(nombre="doc.txt"):
    return SimpleUploadedFile(nombre, b"contenido", content_type="text/plain")


@override_settings(MEDIA_ROOT=MEDIA)
class Datos(Base):
    @classmethod
    def setUpTestData(cls):
        cls.cuentas = {rol: cls._cuenta(rol) for rol in ROLES}
        cls.ajeno = cls._cuenta("ventas", "ajeno@prueba.mx")
        cls.coe = fabrica.razon()
        etapas = fabrica.etapas()
        ventas, direccion = cls.cuentas["ventas"], cls.cuentas["direccion"]
        cliente = fabrica.cliente("Cliente Uno")
        producto = fabrica.producto("MZ-1")
        fabrica.existencia(producto, cls.coe, "10")

        def cotizacion(vendedor):
            return comercial.guardar_cotizacion(
                None, vendedor, razon_social=cls.coe, partidas=[{"producto": producto, "cantidad": 1}],
                datos={"cliente": cliente, "vendedor": vendedor})  # fmt: skip

        def remision(vendedor):
            return operacion.guardar_remision(
                None, vendedor, razon_social=cls.coe, datos={"cliente": cliente, "tipo": "venta"},
                partidas=[{"producto": producto, "cantidad": 1, "precio_unitario": "10"}])  # fmt: skip

        def oportunidad(vendedor):
            return crm.crear_oportunidad(vendedor, razon_social=cls.coe, ficha={}, datos={
                "titulo": "Oportunidad", "contacto": cliente, "monto": "10", "moneda": "MXN",
                "etapa": etapas["Primera llamada"]})  # fmt: skip

        def levantamiento(vendedor):
            return comercial.crear_levantamiento(vendedor, razon_social=cls.coe, datos={"cliente": cliente})

        cls.cotizacion = cotizacion(ventas)
        cls.duenos = {
            "cliente": cliente,
            "proveedor": fabrica.proveedor("Proveedor Uno"),
            "ambos": Contacto.objects.create(nombre="Los dos", es_cliente=True, es_proveedor=True),
            "ot": operacion.crear_ot(ventas, razon_social=cls.coe, datos={
                "cliente": cliente, "vendedor": ventas, "descripcion": "Ensamble"}),  # fmt: skip
            "levantamiento": levantamiento(ventas),
            "acta": servicios_equipos.crear_acta(direccion, razon_social=cls.coe, datos={"cliente": cliente}),
            "remision": remision(ventas),
            "cotizacion": cls.cotizacion,
            "producto": producto,
            "oportunidad": oportunidad(ventas),
            "solicitud": compras.crear_solicitud(ventas, razon_social=cls.coe,
                                                 partidas=[{"producto": producto, "cantidad": 1}]),  # fmt: skip
        }
        cls.ajenos = {
            "levantamiento": levantamiento(cls.ajeno),
            "remision": remision(cls.ajeno),
            "cotizacion": cotizacion(cls.ajeno),
            "oportunidad": oportunidad(cls.ajeno),
            "ot": operacion.crear_ot(cls.ajeno, razon_social=cls.coe, datos={
                "cliente": cliente, "vendedor": cls.ajeno, "descripcion": "Ensamble ajeno"}),  # fmt: skip
            "solicitud": compras.crear_solicitud(cls.ajeno, razon_social=cls.coe,
                                                 partidas=[{"producto": producto, "cantidad": 1}]),  # fmt: skip
        }
        cls.archivos = {k: adjuntos.subir(d, _archivo(), direccion) for k, d in cls.duenos.items()}
        cls.archivos_ajenos = {k: adjuntos.subir(d, _archivo(), direccion) for k, d in cls.ajenos.items()}

    @classmethod
    def _cuenta(cls, rol, correo=None):
        return cls("run").usuario(rol, correo or f"{rol}@adjuntos.mx")

    def como(self, rol):
        self.client.force_login(self.cuentas[rol])

    @staticmethod
    def _ct(objeto):
        return ContentType.objects.get_for_model(objeto).pk

    def _codigo(self, url):
        r = self.client.get(url)
        # Consumirla, no cerrarla: close() directo dispara request_finished y en Postgres corta la conexión de la prueba.
        if r.streaming:
            b"".join(r.streaming_content)
        return r.status_code

    def _rutas_de_lectura(self, clave):
        dueno, adjunto = self.duenos[clave], self.archivos[clave]
        args = [self._ct(dueno), dueno.pk]
        return [reverse("djangom_adjuntos:objeto", args=args), reverse("djangom_adjuntos:zip", args=args),
                reverse("djangom_adjuntos:descargar", args=[adjunto.pk])]  # fmt: skip


class Lectura(Datos):
    def test_listar_descargar_y_zip_por_rol_y_dueno(self):
        for clave, (ven, _) in ACCESO.items():
            for rol in ROLES:
                self.como(rol)
                esperado = 200 if rol in ven.split() else 403
                for url in self._rutas_de_lectura(clave):
                    with self.subTest(dueno=clave, rol=rol, url=url):
                        self.assertEqual(self._codigo(url), esperado)

    def test_media_respeta_la_misma_regla(self):
        for clave, (ven, _) in ACCESO.items():
            url = f"/media/{self.archivos[clave].archivo.name}"
            for rol in ROLES:
                self.como(rol)
                with self.subTest(dueno=clave, rol=rol):
                    self.assertEqual(self._codigo(url), 200 if rol in ven.split() else 404)

    def test_una_version_anterior_tampoco_sale_por_media(self):
        anterior = adjuntos.subir(self.duenos["proveedor"], _archivo("vieja.txt"), self.cuentas["direccion"])
        adjuntos.reemplazar(anterior, _archivo("nueva.txt"), self.cuentas["direccion"])
        self.como("taller")
        self.assertEqual(self._codigo(f"/media/{anterior.archivo.name}"), 404)
        self.como("compras")
        self.assertEqual(self._codigo(f"/media/{anterior.archivo.name}"), 200)

    def test_vendedor_no_llega_a_los_archivos_de_fila_ajena(self):
        self.como("ventas")
        for clave, dueno in self.ajenos.items():
            adjunto = self.archivos_ajenos[clave]
            rutas = [reverse("djangom_adjuntos:objeto", args=[self._ct(dueno), dueno.pk]),
                     reverse("djangom_adjuntos:zip", args=[self._ct(dueno), dueno.pk]),
                     reverse("djangom_adjuntos:descargar", args=[adjunto.pk]), f"/media/{adjunto.archivo.name}"]  # fmt: skip
            for url in rutas:
                with self.subTest(dueno=clave, url=url):
                    self.assertEqual(self._codigo(url), 404)

    def test_contacto_sin_rol_de_cliente_ni_proveedor_solo_direccion(self):
        suelto = Contacto.objects.create(nombre="Suelto", es_cliente=False, es_proveedor=False)
        adjunto = adjuntos.subir(suelto, _archivo(), self.cuentas["direccion"])
        url = reverse("djangom_adjuntos:descargar", args=[adjunto.pk])
        self.como("administracion")
        self.assertEqual(self._codigo(url), 403)
        self.assertEqual(self._codigo(f"/media/{adjunto.archivo.name}"), 404)
        self.como("direccion")
        self.assertEqual(self._codigo(url), 200)

    def test_cada_modelo_que_admite_adjuntos_tiene_su_regla(self):
        self.assertEqual(sorted(acceso.MODULOS), sorted(ajuste("ADJUNTOS_MODELOS", [])))


class Escritura(Datos):
    def test_subir_por_rol_y_dueno(self):
        for clave, (_, editan) in ACCESO.items():
            dueno = self.duenos[clave]
            url = reverse("djangom_adjuntos:subir", args=[self._ct(dueno), dueno.pk])
            for rol in ROLES:
                self.como(rol)
                antes = adjuntos.adjuntos_de(dueno).count()
                r = self.client.post(url, {"archivos": _archivo("nuevo.txt")})
                with self.subTest(dueno=clave, rol=rol):
                    if rol in editan.split():
                        self.assertEqual(r.status_code, 302)
                        self.assertEqual(adjuntos.adjuntos_de(dueno).count(), antes + 1)
                    else:
                        self.assertEqual(r.status_code, 403)
                        self.assertEqual(adjuntos.adjuntos_de(dueno).count(), antes)

    def test_reemplazar_y_archivar_por_rol_y_dueno(self):
        direccion = self.cuentas["direccion"]
        for clave, (_, editan) in ACCESO.items():
            dueno = self.duenos[clave]
            for rol in ROLES:
                self.como(rol)
                adjunto = adjuntos.subir(dueno, _archivo(f"{rol}.txt"), direccion)
                esperado = 302 if rol in editan.split() else 403
                with self.subTest(dueno=clave, rol=rol, ruta="reemplazar"):
                    r = self.client.post(reverse("djangom_adjuntos:reemplazar", args=[adjunto.pk]),
                                         {"archivo": _archivo(f"{rol}-2.txt")})  # fmt: skip
                    self.assertEqual(r.status_code, esperado)
                    adjunto.refresh_from_db()
                    self.assertEqual(adjunto.actual, esperado != 302)
                adjunto = adjuntos.subir(dueno, _archivo(f"{rol}-3.txt"), direccion)
                with self.subTest(dueno=clave, rol=rol, ruta="archivar"):
                    r = self.client.post(reverse("djangom_adjuntos:archivar", args=[adjunto.pk]))
                    self.assertEqual(r.status_code, esperado)
                    adjunto.refresh_from_db()
                    self.assertEqual(adjunto.archivado, esperado == 302)

    def test_vendedor_no_escribe_en_fila_ajena(self):
        self.como("ventas")
        for clave, dueno in self.ajenos.items():
            adjunto = self.archivos_ajenos[clave]
            with self.subTest(dueno=clave):
                r = self.client.post(reverse("djangom_adjuntos:subir", args=[self._ct(dueno), dueno.pk]),
                                     {"archivos": _archivo()})  # fmt: skip
                # La solicitud ya la corta el permiso (Ventas no escribe en compras) antes de buscar la fila.
                esperado = 403 if clave == "solicitud" else 404
                self.assertEqual(r.status_code, esperado)
                r = self.client.post(reverse("djangom_adjuntos:archivar", args=[adjunto.pk]))
                self.assertEqual(r.status_code, esperado)
                adjunto.refresh_from_db()
                self.assertFalse(adjunto.archivado)

    def test_negado_no_borra_ni_reemplaza(self):
        adjunto = self.archivos["cliente"]
        self.como("taller")
        self.client.post(reverse("djangom_adjuntos:archivar", args=[adjunto.pk]))
        self.client.post(reverse("djangom_adjuntos:reemplazar", args=[adjunto.pk]), {"archivo": _archivo()})
        self.assertEqual(Adjunto.objects.filter(pk=adjunto.pk, archivado=False, actual=True).count(), 1)


class OtrosArchivosDeMedia(Datos):
    """Firmas, fotos y logos: solo quien tiene la pantalla que los pinta. Lo que no tiene regla no sale."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        acta = cls.duenos["acta"]
        acta.firma_cliente.save("acta-firma.png", ContentFile(PNG))
        cls.firma_acta = acta.firma_cliente.name
        rem, ajena = cls.duenos["remision"], cls.ajenos["remision"]
        rem.firma.save("rem-propia.png", ContentFile(PNG))
        ajena.firma.save("rem-ajena.png", ContentFile(PNG))
        cls.firma_rem, cls.firma_ajena = rem.firma.name, ajena.firma.name
        cls.partida = cls._foto_de_partida(cls.cotizacion, "propia.png")
        cls.partida_ajena = cls._foto_de_partida(cls.ajenos["cotizacion"], "ajena.png")
        for ruta in ("razones/logo.png", "productos/p.png", "paquetes/q.png", "base-instalada/placas/b.png",
                     "djangom_importar/token.xlsx", "otra/cosa.png"):  # fmt: skip
            archivo = Path(MEDIA) / ruta
            archivo.parent.mkdir(parents=True, exist_ok=True)
            archivo.write_bytes(PNG)

    @staticmethod
    def _foto_de_partida(cotizacion, nombre):
        partida = PartidaCotizacion.objects.get(partida__venta=cotizacion.venta)
        partida.imagen.save(nombre, ContentFile(PNG))
        return partida.imagen.name

    def _revisar(self, ruta, ven):
        for rol in ROLES:
            self.como(rol)
            with self.subTest(ruta=ruta, rol=rol):
                self.assertEqual(self._codigo(f"/media/{ruta}"), 200 if rol in ven.split() else 404)

    def test_logos_y_catalogo_para_todos_tambien_el_portal(self):
        for ruta in ("razones/logo.png", "productos/p.png", "paquetes/q.png"):
            self._revisar(ruta, " ".join(ROLES))

    def test_firma_de_acta_con_el_modulo_de_equipos(self):
        self._revisar(self.firma_acta, "direccion administracion ventas compras almacen taller")

    def test_firma_de_remision_con_el_modulo_y_la_fila(self):
        self._revisar(self.firma_rem, "direccion administracion ventas almacen")
        self._revisar(self.firma_ajena, "direccion administracion almacen")

    def test_foto_de_partida_con_el_modulo_y_la_fila(self):
        self._revisar(self.partida, "direccion administracion ventas compras")
        self._revisar(self.partida_ajena, "direccion administracion compras")

    def test_base_instalada_con_el_modulo_de_clientes(self):
        self._revisar("base-instalada/placas/b.png", "direccion administracion ventas")

    def test_lo_que_no_tiene_regla_no_sale(self):
        for ruta in ("djangom_importar/token.xlsx", "otra/cosa.png"):
            self._revisar(ruta, "direccion")

    def test_los_puntos_siguen_sin_salir_del_prefijo(self):
        self.como("taller")
        for ruta in (f"razones/../{self.firma_rem}", f"razones/./../{self.firma_rem}", f"razones//{self.firma_rem}",
                     f"razones/..\\{self.firma_rem}"):  # fmt: skip
            with self.subTest(ruta=ruta):
                self.assertEqual(self._codigo(f"/media/{ruta}"), 404)


class SinSesion(Datos):
    def test_toda_ruta_manda_a_entrar(self):
        adjunto = self.archivos["cliente"]
        for url in (reverse("djangom_adjuntos:descargar", args=[adjunto.pk]), f"/media/{adjunto.archivo.name}"):
            with self.subTest(url=url):
                r = self.client.get(url)
                self.assertEqual(r.status_code, 302)
                self.assertIn("/entrar/", r["Location"])
