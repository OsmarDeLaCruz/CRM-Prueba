import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.urls import reverse
from djangom import permisos
from djangom.web.contrasena_temporal import tiene_contrasena_temporal
from PIL import Image

from nucleo.emisor import emisor_de
from nucleo.management.commands.sembrar_demo import logo_real
from nucleo.models import Familia, Parametros, RazonSocial, TerminosCondiciones
from nucleo.tests import fabrica

from .base import Base


def png() -> SimpleUploadedFile:
    salida = io.BytesIO()
    Image.new("RGB", (20, 10), "#888888").save(salida, format="PNG")
    return SimpleUploadedFile("logo.png", salida.getvalue(), content_type="image/png")


class RazonesSociales(Base):
    def setUp(self):
        self.entrar("direccion")

    def test_administracion_no_ve_razones_sociales(self):
        self.client.force_login(self.usuario("administracion"))
        self.assertEqual(self.client.get(reverse("configuracion:razones")).status_code, 403)
        self.assertNotContains(self.client.get(reverse("configuracion:inicio")), reverse("configuracion:razones"))

    def test_alta_con_logo_y_edicion(self):
        datos = {"nombre": "Conexiones, Equipos y Bombas, S.A. de C.V.", "nombre_corto": "COEBSA", "rfc": "ceb010402lw9",
                 "regimen_fiscal": "601", "codigo_postal": "44440", "prefijo_folios": "coe", "activo": "on",
                 "logo": png()}
        respuesta = self.client.post(reverse("configuracion:razon_nueva"), datos)
        self.assertRedirects(respuesta, reverse("configuracion:razones"))
        razon = RazonSocial.objects.get()
        self.assertEqual((razon.rfc, razon.prefijo_folios), ("CEB010402LW9", "COE"))
        self.assertTrue(razon.logo.name.startswith("razones/"))
        listado = self.client.get(reverse("configuracion:razones"))
        self.assertContains(listado, razon.logo.url)
        datos.update(nombre_corto="COEBSA GDL", logo="")
        self.client.post(reverse("configuracion:razon_editar", args=[razon.pk]), datos)
        razon.refresh_from_db()
        self.assertEqual(razon.nombre_corto, "COEBSA GDL")
        self.assertTrue(razon.logo)

    def test_color_de_la_marca(self):
        datos = {"nombre": "CDM Pumps", "nombre_corto": "CDM Pumps", "prefijo_folios": "CDM", "activo": "on",
                 "color_primario": " #9a3412 "}
        respuesta = self.client.post(reverse("configuracion:razon_nueva"), datos)
        self.assertRedirects(respuesta, reverse("configuracion:razones"))
        razon = RazonSocial.objects.get()
        self.assertEqual(razon.color_primario, "#9A3412")
        pantalla = self.client.get(reverse("configuracion:razon_editar", args=[razon.pk]))
        self.assertContains(pantalla, 'type="color" value="#9a3412"')
        self.assertContains(pantalla, "Color de la marca; se usa en botones, menú y PDF.")
        self.assertContains(pantalla, "data-co-color-muestra style=\"--dm-primario: #9a3412;")
        mala = self.client.post(reverse("configuracion:razon_editar", args=[razon.pk]), {**datos, "color_primario": "rojo"})
        self.assertEqual(mala.status_code, 200)
        self.assertContains(mala, 'type="color" value="#1d4ed8"')
        razon.refresh_from_db()
        self.assertEqual(razon.color_primario, "#9A3412")
        self.assertEqual(emisor_de(razon)["color"], "#9A3412")

    def test_rfc_invalido(self):
        respuesta = self.client.post(reverse("configuracion:razon_nueva"),
                                     {"nombre": "X", "nombre_corto": "X", "rfc": "ABC", "prefijo_folios": "XX"})
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(RazonSocial.objects.exists())

    def test_emisor_desde_razon_social(self):
        razon = RazonSocial.objects.create(nombre="IFB FlowTech PHE", nombre_corto="IFB", prefijo_folios="IFB",
                                           rfc="CEB010402LW9", codigo_postal="44440")
        razon.logo.save("ifb.png", png())
        emisor = emisor_de(razon)
        self.assertEqual(emisor["razon_social"], "IFB FlowTech PHE")
        self.assertEqual(emisor["cp"], "44440")
        self.assertTrue(emisor["logo"].startswith("data:image/png;base64,"))
        self.assertEqual(emisor_de(None)["nombre"], "")


class ParametrosYTerminos(Base):
    def test_parametros_singleton(self):
        self.entrar("direccion")
        self.assertEqual(Parametros.actuales().iva_tasa, Decimal("16"))
        datos = {"iva_tasa": "16", "tc_usd": "18.68", "tc_eur": "21", "umbral_forecast": "5000",
                 "vigencia_cotizacion_dias": "7", "dias_credito": "0", "moneda": "MXN"}
        self.assertRedirects(self.client.post(reverse("configuracion:parametros"), datos),
                             reverse("configuracion:parametros"))
        self.assertEqual(Parametros.objects.count(), 1)
        self.assertEqual(Parametros.actuales().tc_usd, Decimal("18.68"))

    def test_un_solo_por_defecto(self):
        a = TerminosCondiciones.objects.create(nombre="A", texto="a", por_defecto=True)
        b = TerminosCondiciones.objects.create(nombre="B", texto="b", por_defecto=True)
        a.refresh_from_db()
        self.assertFalse(a.por_defecto)
        self.assertEqual(TerminosCondiciones.de(), b)
        razon = RazonSocial.objects.create(nombre="CDM", nombre_corto="CDM", prefijo_folios="CDM")
        self.assertEqual(TerminosCondiciones.de(razon), b)
        propios = TerminosCondiciones.objects.create(nombre="C", texto="c", razon_social=razon, por_defecto=True)
        self.assertEqual(TerminosCondiciones.de(razon), propios)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TerminosCondiciones.objects.filter(pk=a.pk).update(por_defecto=True)

    def test_ventas_no_entra_a_configuracion(self):
        self.entrar("ventas")
        self.assertEqual(self.client.get(reverse("configuracion:inicio")).status_code, 403)
        self.assertEqual(self.client.post(reverse("configuracion:parametros"), {}).status_code, 403)


class Usuarios(Base):
    def setUp(self):
        self.yo = self.entrar("direccion")

    def test_alta_con_contrasena_temporal(self):
        respuesta = self.client.post(reverse("configuracion:usuario_nuevo"),
                                     {"nombre": "Ana", "apellidos": "Ruiz", "correo": "Ana@Coebsa.com", "rol": "ventas"})
        self.assertEqual(respuesta.status_code, 200)
        cuenta = get_user_model().objects.get(username="ana@coebsa.com")
        contrasena = respuesta.context["contrasena"]
        self.assertGreaterEqual(len(contrasena), 16)
        self.assertTrue(cuenta.check_password(contrasena))
        self.assertTrue(tiene_contrasena_temporal(cuenta))
        self.assertEqual(permisos.rol_de_cuenta(cuenta).clave, "ventas")
        # Al entrar, la contraseña temporal obliga a cambiarla antes de usar el sistema.
        self.client.logout()
        self.client.post(reverse("login"), {"username": "ana@coebsa.com", "password": contrasena})
        self.assertRedirects(self.client.get(reverse("comercial:cotizaciones")),
                             reverse("cambiar_contrasena") + "?next=/comercial/cotizaciones/",
                             fetch_redirect_response=False)
        # La página de cambio no pide nada al cargar: la campanita (htmx, al cargar) recibía un HX-Redirect a esta
        # misma página y la recargaba sin fin, con el next anidado (cuenta de TI en producción, 2026-11-26).
        pagina = self.client.get(reverse("cambiar_contrasena"))
        self.assertEqual(pagina.status_code, 200)
        self.assertNotContains(pagina, reverse("avisos"))
        self.assertNotContains(pagina, 'hx-trigger="load')

    def test_correo_repetido(self):
        respuesta = self.client.post(reverse("configuracion:usuario_nuevo"),
                                     {"nombre": "Otro", "correo": self.yo.username.upper(), "rol": "ventas"})
        self.assertContains(respuesta, "Ya hay una cuenta con ese correo.")

    def test_activar_y_desactivar(self):
        otra = self.usuario("taller")
        self.client.post(reverse("configuracion:usuario_activo", args=[otra.pk]), {"activo": "0"})
        otra.refresh_from_db()
        self.assertFalse(otra.is_active)
        self.client.post(reverse("configuracion:usuario_activo", args=[otra.pk]), {"activo": "1"})
        otra.refresh_from_db()
        self.assertTrue(otra.is_active)

    def test_no_se_desactiva_a_si_mismo(self):
        self.client.post(reverse("configuracion:usuario_activo", args=[self.yo.pk]), {"activo": "0"})
        self.yo.refresh_from_db()
        self.assertTrue(self.yo.is_active)

    def test_editar_rol(self):
        otra = self.usuario("taller")
        self.client.post(reverse("configuracion:usuario_editar", args=[otra.pk]),
                         {"nombre": "Luis", "correo": otra.username, "rol": "almacen"})
        self.assertEqual(permisos.rol_de_cuenta(otra).clave, "almacen")

    def test_ventas_no_administra_usuarios(self):
        self.client.force_login(self.usuario("ventas"))
        self.assertEqual(self.client.get(reverse("configuracion:usuarios")).status_code, 403)


class SembrarDemo(Base):
    """Siete usuarios por rol más los tres vendedores de la demo de negocio."""

    def test_idempotente_y_sin_contrasenas_fijas(self):
        salida = io.StringIO()
        call_command("sembrar_demo", stdout=salida)
        primera = salida.getvalue()
        Usuario = get_user_model()
        self.assertEqual(RazonSocial.objects.count(), 3)
        self.assertEqual(Usuario.objects.count(), 10)
        coebsa = RazonSocial.objects.get(prefijo_folios="COE")
        self.assertEqual(coebsa.rfc, "CEB010402LW9")
        self.assertTrue(all(r.logo for r in RazonSocial.objects.all()))
        self.assertEqual(coebsa.color_primario, "#004156")
        self.assertTrue(coebsa.direccion.startswith("Calle 8-A No. 1580, Col. Ferrocarril"))
        self.assertEqual((coebsa.telefono, coebsa.sitio), ("(33) 3162 1511", "coebsa.com"))
        ifb = RazonSocial.objects.get(prefijo_folios="IFB")
        self.assertEqual(ifb.color_primario, "#00C6AD")
        for razon, prefijo in ((coebsa, "COE"), (ifb, "IFB")):
            with razon.logo.open("rb") as archivo:
                self.assertEqual(archivo.read(), logo_real(prefijo))
        RazonSocial.objects.filter(prefijo_folios="IFB").update(color_primario="#000000")
        self.assertTrue(TerminosCondiciones.de())
        hashes = dict(Usuario.objects.values_list("username", "password"))
        for cuenta in Usuario.objects.all():
            linea = next(linea for linea in primera.splitlines() if cuenta.username in linea)
            contrasena = linea.split()[-1]
            self.assertGreaterEqual(len(contrasena), 20)
            self.assertTrue(cuenta.check_password(contrasena))
        self.assertEqual(len({linea.split()[-1] for linea in primera.splitlines() if "@" in linea}), 10)
        call_command("sembrar_demo", stdout=io.StringIO())
        self.assertEqual(RazonSocial.objects.count(), 3)
        self.assertEqual(Usuario.objects.count(), 10)
        self.assertEqual(dict(Usuario.objects.values_list("username", "password")), hashes)
        self.assertEqual(RazonSocial.objects.get(prefijo_folios="IFB").color_primario, "#000000")  # no lo pisa


class UmbralesPorMarca(Base):
    def datos(self, *filas, iniciales=0):
        datos = {"umbrales-TOTAL_FORMS": str(len(filas)), "umbrales-INITIAL_FORMS": str(iniciales)}
        for i, fila in enumerate(filas):
            datos |= {f"umbrales-{i}-{k}": v for k, v in fila.items()}
        return datos

    def test_solo_direccion(self):
        from nucleo.models import UmbralMarca

        url = reverse("configuracion:umbrales_marca")
        for rol in ("administracion", "ventas"):
            self.client.force_login(self.usuario(rol, f"{rol}-u@prueba.mx"))
            self.assertIn(self.client.get(url).status_code, (403, 302))
            self.client.post(url, self.datos({"marca": "Grundfos", "umbral": "3000"}))
        self.assertFalse(UmbralMarca.objects.exists())

    def test_alta_duplicado_y_quitar(self):
        from nucleo.models import UmbralMarca

        self.entrar("direccion")
        url = reverse("configuracion:umbrales_marca")
        self.assertContains(self.client.get(reverse("configuracion:parametros")), url)
        r = self.client.post(url, self.datos({"marca": "Grundfos", "umbral": "3000"}, {"marca": "grundfos ", "umbral": "1"}))
        self.assertContains(r, "Esa marca ya tiene umbral.", status_code=422)
        r = self.client.post(url, self.datos({"marca": " Grundfos ", "umbral": "3000"}, {"marca": "Siemens", "umbral": "8000"}))
        self.assertRedirects(r, reverse("configuracion:parametros"))
        self.assertEqual(UmbralMarca.vigentes(), {"grundfos": Decimal("3000.00"), "siemens": Decimal("8000.00")})
        g = UmbralMarca.objects.get(marca="Grundfos")
        r = self.client.post(url, self.datos({"id": g.pk, "marca": "Grundfos", "umbral": "3000", "DELETE": "on"},
                                             iniciales=1))
        self.assertRedirects(r, reverse("configuracion:parametros"))
        self.assertEqual(list(UmbralMarca.objects.values_list("marca", flat=True)), ["Siemens"])


class GestionDeCuentasDeAdministrador(Base):
    """Consejo 2026-11-03: Administración (edita usuarios, no es administradora) restablecía la contraseña de Dirección
    y la veía en pantalla, o le daba el rol Dirección a cualquiera: control total."""

    def setUp(self):
        self.admin = self.entrar("administracion")
        self.direccion = self.usuario("direccion", "jefa@prueba.mx")
        self.ventas = self.usuario("ventas", "vende@prueba.mx")

    def test_no_toca_cuentas_de_direccion(self):
        for nombre, metodo in (("usuario_editar", "get"), ("usuario_restablecer", "post"), ("usuario_activo", "post")):
            r = getattr(self.client, metodo)(reverse(f"configuracion:{nombre}", args=[self.direccion.pk]), {"activo": "0"})
            self.assertEqual(r.status_code, 403, nombre)
        self.direccion.refresh_from_db()
        self.assertTrue(self.direccion.is_active)
        self.assertTrue(self.direccion.check_password("x-no-importa-123"))

    def test_no_asigna_el_rol_direccion(self):
        datos = {"nombre": "Otro", "correo": "otro@prueba.mx", "rol": "direccion"}
        r = self.client.post(reverse("configuracion:usuario_nuevo"), datos)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(get_user_model().objects.filter(username="otro@prueba.mx").exists())
        r = self.client.post(reverse("configuracion:usuario_editar", args=[self.ventas.pk]),
                             {"nombre": "Vende", "correo": "vende@prueba.mx", "rol": "direccion"})
        self.assertNotEqual(permisos.rol_de_cuenta(self.ventas).clave, "direccion")

    def test_si_gestiona_a_los_demas(self):
        r = self.client.post(reverse("configuracion:usuario_restablecer", args=[self.ventas.pk]))
        self.assertEqual(r.status_code, 200)

    def test_no_borra_ajustes_de_direccion_cambiando_el_rol(self):
        from nucleo import ajustes
        from nucleo.models import AjustePermisos

        ajustes.guardar(self.ventas, {f["clave"]: f["vigente"] for f in ajustes.filas(self.ventas)} | {"cotizaciones": ""},
                        {}, self.direccion)  # fmt: skip
        r = self.client.post(reverse("configuracion:usuario_editar", args=[self.ventas.pk]),
                             {"nombre": "Vende", "correo": "vende@prueba.mx", "rol": "compras"})
        self.assertContains(r, "su rol lo cambia un administrador", status_code=200)
        self.assertTrue(AjustePermisos.objects.filter(usuario=self.ventas).exclude(modulos={}).exists())


class LogoPesado(Base):
    """Los logos de imprenta (CMYK, miles de píxeles, más de 2 MB) se aceptan y se guardan ligeros y en RGB."""

    def setUp(self):
        self.entrar("direccion")
        self.razon = RazonSocial.objects.create(nombre="CDM Pumps", nombre_corto="CDM", prefijo_folios="CDM")

    def datos(self, **extra):
        return {"nombre": self.razon.nombre, "nombre_corto": "CDM", "prefijo_folios": "CDM", "activo": "on", **extra}

    def jpeg_cmyk(self, lado=1500):
        import os

        salida = io.BytesIO()
        # Ruido: casi no se comprime, así que pasa de 2 MB como los logos de imprenta.
        Image.frombytes("CMYK", (lado, lado), os.urandom(lado * lado * 4)).save(salida, format="JPEG", quality=95)
        return SimpleUploadedFile("logo.jpg", salida.getvalue(), content_type="image/jpeg")

    def test_un_logo_cmyk_de_mas_de_2_mb_se_acepta_y_se_guarda_ligero_en_rgb(self):
        logo = self.jpeg_cmyk()
        self.assertTrue(2 * 1024 * 1024 < logo.size < 10 * 1024 * 1024, logo.size)
        r = self.client.post(reverse("configuracion:razon_editar", args=[self.razon.pk]), self.datos(logo=logo))
        self.assertEqual(r.status_code, 302)
        self.razon.refresh_from_db()
        with Image.open(self.razon.logo.path) as guardado:
            self.assertEqual(guardado.mode, "RGB")
            self.assertLessEqual(max(guardado.size), 1200)
        self.assertLess(self.razon.logo.size, 2 * 1024 * 1024)
        self.razon.logo.delete()

    def test_un_png_sigue_siendo_png_y_uno_chico_no_se_agranda(self):
        self.client.post(reverse("configuracion:razon_editar", args=[self.razon.pk]), self.datos(logo=png()))
        self.razon.refresh_from_db()
        with Image.open(self.razon.logo.path) as guardado:
            self.assertEqual((guardado.format, guardado.size), ("PNG", (20, 10)))
        self.razon.logo.delete()

    def test_mas_de_10_mb_se_rechaza(self):
        grande = SimpleUploadedFile("logo.jpg", b"0" * (11 * 1024 * 1024), content_type="image/jpeg")
        from nucleo.forms import RazonSocialForm

        form = RazonSocialForm(self.datos(), {"logo": grande}, instance=self.razon)
        self.assertFalse(form.is_valid())
        self.assertIn("logo", form.errors)

    def test_sin_subir_nada_el_logo_guardado_no_se_toca(self):
        self.razon.logo.save("antes.png", png())
        antes = self.razon.logo.name
        self.client.post(reverse("configuracion:razon_editar", args=[self.razon.pk]), self.datos())
        self.razon.refresh_from_db()
        self.assertEqual(self.razon.logo.name, antes)
        self.razon.logo.delete()


class FamiliasDeProductos(Base):
    """Tarea 21 del 30 de noviembre: sin «Servicio»/«Servicios» repetido y con botón para eliminar familias."""

    def setUp(self):
        from almacen.models import FichaProducto

        fabrica.razon("COE")
        self.dir = self.entrar("direccion")
        self.producto = fabrica.producto("SRV-1", precio="10", costo="5")
        FichaProducto.objects.update_or_create(producto=self.producto, defaults={"familia": "otro"})

    def eliminar(self, familia, **datos):
        return self.client.post(reverse("configuracion:familia_eliminar", args=[familia.pk]), datos)

    def test_sin_uso_se_elimina(self):
        familia = Familia.objects.create(nombre="Sobrante")
        self.assertEqual(self.eliminar(familia).status_code, 302)
        self.assertFalse(Familia.objects.filter(pk=familia.pk).exists())

    def test_con_productos_pide_a_cual_pasan_y_los_pasa(self):
        from almacen.models import FichaProducto
        from comercial.models import PartidaCotizacion  # noqa: F401

        otro = Familia.objects.get(clave="otro")
        self.eliminar(otro)
        self.assertTrue(Familia.objects.filter(pk=otro.pk).exists())  # sin destino, no se borra
        self.eliminar(otro, destino="servicio")
        self.assertFalse(Familia.objects.filter(pk=otro.pk).exists())
        self.assertEqual(FichaProducto.objects.get(producto=self.producto).familia, "servicio")

    def test_no_se_puede_pasar_a_si_misma(self):
        otro = Familia.objects.get(clave="otro")
        self.eliminar(otro, destino="otro")
        self.assertTrue(Familia.objects.filter(pk=otro.pk).exists())

    def test_la_pantalla_trae_el_boton_y_solo_para_quien_edita(self):
        r = self.client.get(reverse("configuracion:familias"))
        self.assertContains(r, "Eliminar")
        self.assertContains(r, reverse("configuracion:familia_eliminar", args=[Familia.objects.get(clave="otro").pk]))

    def test_servicio_y_servicios_no_se_repiten(self):
        r = self.client.post(reverse("configuracion:familia_nueva"), {"nombre": "Servicios", "activa": "on"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Familia.objects.filter(nombre="Servicios").exists())
        self.assertEqual(Familia.objects.filter(nombre__istartswith="servicio").count(), 1)

    def test_la_migracion_junta_las_dos_familias_de_servicio(self):
        import importlib

        from django.apps import apps as apps_reales
        from django.db import connection

        from almacen.models import FichaProducto

        Familia.objects.create(nombre="Servicios")  # como la dejó la importación de la plataforma anterior
        FichaProducto.objects.filter(producto=self.producto).update(familia="servicios")
        migracion = importlib.import_module("catalogos.migrations.0004_unir_servicio_y_servicios")
        migracion.unir(apps_reales, connection.schema_editor())
        self.assertEqual(list(Familia.objects.filter(nombre__istartswith="servicio").values_list("nombre", flat=True)),
                         ["Servicio"])
        self.assertEqual(FichaProducto.objects.get(producto=self.producto).familia, "servicio")
