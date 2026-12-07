"""djangom.sinconexion en Chromium: service worker real, IndexedDB y `context.set_offline`. Instalar y descargar el día,
abrir sin red, capturar con foto sin señal, subir una sola vez al volver, reenvíos de la misma clave, rechazo y
corrección, sesión vencida, salir y versión nueva del SW. Background Sync no se puede disparar desde Playwright: la
subida se cubre con el evento `online`, que es el camino de iPhone. Corren con DJANGOM_NAVEGADOR=1."""

import struct
import time
import zlib

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from djangom.pruebas import navegador
from djangom.sinconexion.models import Envio
from tests.app_prueba.models import Ficha, Linea, Nota
from tests.test_firmas import AJUSTES as AJUSTES_FIRMAS
from tests.test_sinconexion import AJUSTES
from tests.test_ui_navegador import capturar

try:
    from playwright.sync_api import expect
except ImportError:  # sin el extra, EnNavegador se salta antes de usarlo
    expect = None

User = get_user_model()
TEXTO = ".dm-sc-indicador .dm-sc-texto"


def png(ancho: int, alto: int) -> bytes:
    """Una foto «grande» de un solo color, para ver que el cliente la reduce a 1600 px y la pasa a JPEG."""

    def trozo(tipo, datos):
        return struct.pack(">I", len(datos)) + tipo + datos + struct.pack(">I", zlib.crc32(tipo + datos) & 0xFFFFFFFF)

    filas = b"".join(b"\0" + b"\x40\x80\xc0" * ancho for _ in range(alto))
    cabeza = struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + trozo(b"IHDR", cabeza) + trozo(b"IDAT", zlib.compress(filas)) + trozo(b"IEND", b"")


@override_settings(ROOT_URLCONF="tests.sinconexion_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES)
class SinConexionTests(navegador.EnNavegador):
    # Sin red, Chromium anota cada recurso que no pudo pedir; eso es lo que se prueba, no un error de la página.
    # La página de entrada de prueba no trae ui.css: Chromium aborta la transición de vista entre documentos al llegar.
    tolerar = (
        r"ERR_INTERNET_DISCONNECTED",
        r"Failed to load resource",
        r"ERR_FAILED",
        r"ViewTransition opt-in disabled",
    )

    def setUp(self):
        super().setUp()
        self.ana = User.objects.create_user("ana", password="x")

    def instalar(self, ruta="/sc/captura/"):
        p = self.abrir(ruta, self.ana)
        p.wait_for_function("() => !!navigator.serviceWorker.controller", timeout=15000)
        return p

    def ir(self, ruta):
        self.pagina.goto(self.live_server_url + ruta)
        problemas = self.esperar_arranque()
        self.assertEqual(problemas, [])
        return self.pagina

    def capturar(self, titulo, foto=True):
        p = self.pagina
        p.fill("#id_titulo", titulo)
        if foto:
            p.set_input_files("#id_foto", {"name": "evidencia.png", "mimeType": "image/png", "buffer": png(2400, 1800)})
        p.click("#captura button[type=submit]")

    def cola(self):
        return self.pagina.evaluate(
            "() => djangomCola.todas().then((l) => l.map((e) => ({clave: e.clave, estado: e.estado, n: e.campos.length})))"
        )

    def test_descargar_el_dia_y_abrir_sin_red(self):
        p = self.instalar()
        p.click("[data-dm-sc-descargar]")
        expect(p.locator(".dm-toast-texto").filter(has_text="páginas guardadas")).to_contain_text("Listo: 3 páginas")
        # Un servidor de producción (gunicorn, nginx) manda Content-Length; el de pruebas no, así que se le pone.
        p.evaluate("""async () => {
          const url = location.origin + "/sc/ficha/1/";
          const cache = await caches.open("dm-sc-paginas-1");
          const r = await cache.match(url);
          const cuerpo = await r.arrayBuffer();
          const cabeceras = new Headers(r.headers);
          cabeceras.set("Content-Length", String(cuerpo.byteLength));
          await cache.put(url, new Response(cuerpo, { status: 200, headers: cabeceras }));
        }""")
        self.contexto.set_offline(True)
        expect(p.locator(TEXTO)).to_have_text("Sin señal")
        respuesta = p.goto(self.live_server_url + "/sc/ficha/1/")
        self.esperar_arranque()
        # La copia con su aviso es más larga que la original: no puede llevar el Content-Length de aquella.
        self.assertNotIn("content-length", respuesta.all_headers())
        expect(p.locator("[data-ficha]")).to_have_text("Detalle de la ficha 1.")
        expect(p.locator("[data-dm-sc-copia]")).to_contain_text("copia guardada de las")
        self.ir("/sc/ficha/9/")  # no se descargó: la página del cascarón
        expect(p.locator("h1")).to_have_text("Sin señal")
        self.ir("/sinconexion/pendientes/")
        expect(p.locator("[data-dm-sc-vacio]")).to_be_visible()

    def test_no_guarda_no_store_ni_post(self):
        p = self.instalar()
        p.evaluate("() => fetch('/sc/secreta/')")
        claves = p.evaluate("""async () => {
          const urls = [];
          for (const n of await caches.keys()) for (const r of await (await caches.open(n)).keys()) urls.push(r.url);
          return urls;
        }""")
        self.assertFalse([u for u in claves if "/sc/" in u], claves)

    def test_sin_red_queda_pendiente_y_sube_una_sola_vez(self):
        p = self.instalar()
        self.contexto.set_offline(True)
        self.capturar("Servicio uno")
        expect(p.locator(TEXTO)).to_have_text("Sin señal · 1 pendiente")
        self.assertEqual(Nota.objects.count(), 0)
        entrada = p.evaluate("() => djangomCola.todas().then((l) => l[0])")
        self.assertEqual(entrada["estado"], "pendiente")
        self.contexto.set_offline(False)
        expect(p.locator(TEXTO)).to_have_text("En línea", timeout=10000)
        nota = Nota.objects.get()
        nombre, tamano, tipo = nota.detalle.split("|")
        self.assertEqual((nota.texto, nombre, tipo), ("Servicio uno", "evidencia.jpg", "image/jpeg"))
        self.assertEqual(Envio.objects.get().clave, entrada["clave"])
        self.assertEqual(self.cola(), [])

    def test_el_indicador_solo_se_ve_si_hay_algo_que_decir(self):
        """MaxiFum, 2026-11-15: el indicador fijo tapaba botones y títulos en el teléfono. En línea y sin pendientes no
        se ve (ni deja el hueco de abajo); sin señal y con pendientes, sí."""
        p = self.instalar()
        enlace = p.locator(".dm-sc-indicador a")
        expect(p.locator(TEXTO)).to_have_text("En línea")
        expect(enlace).to_be_hidden()
        self.assertEqual(p.evaluate("() => getComputedStyle(document.body).paddingBottom"), "0px")
        self.contexto.set_offline(True)
        expect(enlace).to_be_visible()
        expect(p.locator(TEXTO)).to_have_text("Sin señal")
        self.capturar("Servicio uno", foto=False)
        expect(p.locator(TEXTO)).to_have_text("Sin señal · 1 pendiente")
        self.assertEqual(p.evaluate("() => getComputedStyle(document.body).paddingBottom"), "56px")
        for ancho in (320, 390, 1200):
            p.set_viewport_size({"width": ancho, "height": 800})
            capturar(p, f"indicador-sin-senal-{ancho}")
        self.contexto.set_offline(False)
        expect(p.locator(TEXTO)).to_have_text("En línea", timeout=10000)
        expect(enlace).to_be_hidden()

    def test_dos_reenvios_de_la_misma_clave_dejan_un_registro(self):
        p = self.instalar()
        self.contexto.set_offline(True)
        self.capturar("Repetido", foto=False)
        expect(p.locator(TEXTO)).to_have_text("Sin señal · 1 pendiente")
        p.evaluate("() => djangomCola.todas().then((l) => { window.copiaDelEnvio = l[0]; })")
        self.contexto.set_offline(False)
        expect(p.locator(TEXTO)).to_have_text("En línea", timeout=10000)
        tipos = p.evaluate("""async () => {
          const op = { csrf: djangomUi.csrf() };
          const a = await djangomCola.enviar(window.copiaDelEnvio, op);
          const b = await djangomCola.enviar(window.copiaDelEnvio, op);
          return [a.tipo, b.tipo];
        }""")
        self.assertEqual(tipos, ["hecho", "hecho"])
        self.assertEqual(Nota.objects.filter(texto="Repetido").count(), 1)

    def test_un_400_queda_por_corregir_y_se_corrige(self):
        p = self.instalar()
        self.contexto.set_offline(True)
        self.capturar("malo")
        expect(p.locator(TEXTO)).to_have_text("Sin señal · 1 pendiente")
        self.contexto.set_offline(False)
        expect(p.locator(TEXTO)).to_have_text("1 por corregir", timeout=10000)
        self.assertEqual(self.cola()[0]["estado"], "rechazado")
        self.ir("/sinconexion/pendientes/")
        renglon = p.locator(".dm-sc-pendiente[data-estado=rechazado]")
        expect(renglon).to_contain_text("Ese título no vale.")
        renglon.get_by_role("link", name="Abrir y corregir").click()
        p.wait_for_url("**/sc/captura/#dm-sc-corregir=*")
        expect(p.locator("#id_titulo")).to_have_attribute("aria-invalid", "true")
        self.assertEqual(p.input_value("#id_titulo"), "malo")
        self.assertEqual(p.evaluate("() => document.querySelector('#id_foto').files.length"), 1)
        p.fill("#id_titulo", "Corregido")
        p.click("#captura button[type=submit]")
        expect(p.locator(".dm-toast-texto").filter(has_text="Guardado")).to_be_visible()
        self.assertEqual(list(Nota.objects.values_list("texto", flat=True)), ["Corregido"])
        self.assertEqual(self.cola(), [])

    def test_sesion_vencida_el_pendiente_sobrevive_y_sube_al_entrar(self):
        p = self.instalar()
        self.contexto.set_offline(True)
        self.capturar("Tras entrar", foto=False)
        expect(p.locator(TEXTO)).to_have_text("Sin señal · 1 pendiente")
        self.contexto.clear_cookies(name="sessionid")
        self.contexto.set_offline(False)
        expect(p.locator(TEXTO)).to_have_text("Entra para subir 1 pendiente", timeout=10000)
        self.assertEqual(self.cola()[0]["estado"], "sesion")
        self.assertEqual(Nota.objects.count(), 0)
        self.entrar(self.ana)
        self.ir("/sc/captura/")
        expect(p.locator(TEXTO)).to_have_text("En línea", timeout=10000)
        self.assertEqual(Nota.objects.get().texto, "Tras entrar")

    def test_al_salir_se_vacia_todo_y_pregunta_si_hay_pendientes(self):
        p = self.instalar()
        p.click("[data-dm-sc-descargar]")
        expect(p.locator(".dm-toast-texto").filter(has_text="Listo")).to_be_visible()
        self.contexto.set_offline(True)
        self.capturar("malo", foto=False)
        expect(p.locator(TEXTO)).to_have_text("Sin señal · 1 pendiente")
        self.contexto.set_offline(False)
        expect(p.locator(TEXTO)).to_have_text("1 por corregir", timeout=10000)
        p.click("form[data-dm-salir] button")
        dialogo = p.locator("dialog.dm-confirmar")
        expect(dialogo).to_contain_text("Tienes 1 pendiente sin subir")
        dialogo.get_by_role("button", name="Volver").click()
        self.assertEqual(len(self.cola()), 1)
        p.click("form[data-dm-salir] button")
        p.locator("dialog.dm-confirmar").get_by_role("button", name="Salir y borrarlos").click()
        p.wait_for_url("**/entrar/")
        estado = p.evaluate("""async () => ({
          caches: await caches.keys(),
          bases: (await indexedDB.databases()).map((d) => d.name),
        })""")
        self.assertNotIn("dm-sc-paginas-1", estado["caches"])
        self.assertNotIn("dm-sinconexion", estado["bases"])

    def test_version_nueva_borra_la_cache_vieja(self):
        p = self.instalar()
        p.click("[data-dm-sc-descargar]")
        expect(p.locator(".dm-toast-texto").filter(has_text="Listo")).to_be_visible()
        self.assertIn("dm-sc-cascaron-1-v1", p.evaluate("() => caches.keys()"))
        with self.settings(DJANGOM={**AJUSTES, "SINCONEXION_VERSION": "v2"}):
            p.evaluate("() => navigator.serviceWorker.getRegistration().then((r) => r.update())")
            p.wait_for_function(
                "() => caches.keys().then((k) => k.includes('dm-sc-cascaron-1-v2') && !k.includes('dm-sc-cascaron-1-v1'))",
                timeout=15000,
            )
        self.assertIn("dm-sc-paginas-1", p.evaluate("() => caches.keys()"))  # el día descargado se queda

    def test_un_200_sin_la_marca_del_servidor_no_borra_el_pendiente(self):
        """Bloqueo de revisión: `enviar` daba por hecho cualquier r.ok y `subir` borraba el pendiente; un portal cautivo
        con 200 en HTML se comía la captura."""
        p = self.instalar()
        pk = str(self.ana.pk)
        r = p.evaluate(
            """async (pk) => {
          const e = { clave: djangomCola.nuevaClave(), usuario: pk, url: "/sc/portal/", campos: [["titulo", "x"]],
                      titulo: "Al portal", origen: "/sc/captura/", creado: Date.now(), estado: "pendiente", intentos: 0 };
          await djangomCola.guardar(e);
          const directo = await djangomCola.enviar(e, { csrf: djangomUi.csrf() });
          const subida = await djangomCola.subir({ usuario: pk, csrf: djangomUi.csrf() });
          return { directo: directo.tipo, subidos: subida.subidos, cola: await djangomCola.todas() };
        }""",
            pk,
        )
        self.assertEqual((r["directo"], r["subidos"]), ("error", 0))
        self.assertEqual([(e["estado"], e["mensaje"]) for e in r["cola"]],
                         [("error", "El servidor no confirmó el envío; se reintenta solo.")])  # fmt: skip
        self.ir("/sinconexion/pendientes/")
        expect(p.locator(".dm-sc-pendiente[data-estado=error]")).to_contain_text("El servidor no confirmó")

    def test_con_contrasena_temporal_el_pendiente_espera_en_vez_de_quedar_rechazado(self):
        """coebsa (2026-11-26): desde la página de cambio, CambioDeContrasenaMiddleware responde 403 con
        X-CRM-Error: contrasena en vez de mandar a esa misma página. Como cualquier 4xx, la cola lo marcaba «por
        corregir» y no lo volvía a intentar: tras cambiar la contraseña, el pendiente se quedaba sin subir."""
        p = self.instalar()
        p.route("**/sc/por-cambiar/", lambda ruta: ruta.fulfill(
            status=403, headers={"X-CRM-Error": "contrasena"}, content_type="application/json",
            body='{"ok": false, "error": "Cambia tu contraseña temporal para seguir."}',
        ))  # fmt: skip
        r = p.evaluate(
            """async (pk) => {
          const e = { clave: djangomCola.nuevaClave(), usuario: pk, url: "/sc/por-cambiar/", campos: [["titulo", "x"]],
                      titulo: "Por cambiar", origen: "/sc/captura/", creado: Date.now(), estado: "pendiente", intentos: 0 };
          await djangomCola.guardar(e);
          const directo = await djangomCola.enviar(e, { csrf: djangomUi.csrf() });
          const subida = await djangomCola.subir({ usuario: pk, csrf: djangomUi.csrf() });
          return { directo: directo.tipo, sesion: subida.sesion, cola: await djangomCola.todas() };
        }""",
            str(self.ana.pk),
        )
        self.assertEqual((r["directo"], r["sesion"]), ("sesion", True))
        self.assertEqual([(e["estado"], e["mensaje"]) for e in r["cola"]],
                         [("sesion", "Cambia tu contraseña temporal para seguir.")])  # fmt: skip

    def test_corregir_devuelve_archivos_multiples_select_multiple_y_avisa_a_los_widgets(self):
        """Hallazgo de revisión: `corregir()` dejaba solo el último archivo de un input multiple, no tocaba el select
        multiple, perdía el nombre de un Blob y no despachaba input/change (firma.js no redibujaba)."""
        self.pagina.add_init_script(
            "window.__cambios = []; window.addEventListener('change', (e) => window.__cambios.push(e.target.name), true);"
        )
        p = self.instalar("/sc/varios/")
        self.contexto.set_offline(True)
        p.fill("#id_titulo", "malo")
        p.set_input_files("#id_fotos", [
            {"name": "uno.txt", "mimeType": "text/plain", "buffer": b"uno"},
            {"name": "dos.txt", "mimeType": "text/plain", "buffer": b"dos"},
        ])  # fmt: skip
        p.select_option("#id_etiquetas", ["a", "c"])
        p.uncheck("input[name=urgente]")
        p.click("#varios button[type=submit]")
        expect(p.locator(TEXTO)).to_have_text("Sin señal · 1 pendiente")
        # Un navegador que guarda el archivo como Blob pierde su nombre: manda el que se anotó al capturar.
        p.evaluate("""async () => {
          const [e] = await djangomCola.todas();
          e.campos = e.campos.map((c) => (c[1] instanceof Blob ? [c[0], new Blob([c[1]], { type: c[1].type }), c[2]] : c));
          await djangomCola.guardar(e);
        }""")
        self.contexto.set_offline(False)
        expect(p.locator(TEXTO)).to_have_text("1 por corregir", timeout=10000)
        self.ir("/sinconexion/pendientes/")
        p.locator(".dm-sc-pendiente[data-estado=rechazado]").get_by_role("link", name="Abrir y corregir").click()
        p.wait_for_url("**/sc/varios/#dm-sc-corregir=*")
        expect(p.locator("#id_titulo")).to_have_attribute("aria-invalid", "true")
        estado = p.evaluate("""() => ({
          fotos: [...document.querySelector('#id_fotos').files].map((f) => f.name),
          etiquetas: [...document.querySelector('#id_etiquetas').selectedOptions].map((o) => o.value),
          urgente: document.querySelector('input[name=urgente]').checked,
          cambios: window.__cambios,
        })""")
        self.assertEqual(estado["fotos"], ["uno.txt", "dos.txt"])
        self.assertEqual(estado["etiquetas"], ["a", "c"])
        self.assertFalse(estado["urgente"])
        self.assertTrue({"titulo", "fotos", "etiquetas", "urgente"} <= set(estado["cambios"]), estado["cambios"])
        p.fill("#id_titulo", "Corregido")
        p.click("#varios button[type=submit]")
        expect(p.locator(".dm-toast-texto").filter(has_text="Guardado")).to_be_visible()
        self.assertEqual(Nota.objects.get().detalle, "uno.txt,dos.txt|a,c|")

    def pendiente(self, usuario, titulo):
        """Un pendiente de `usuario` en la cola, como lo dejaría el formulario sin señal."""
        return self.pagina.evaluate("""async ([usuario, titulo]) => {
          const csrf = djangomUi.csrf();
          const e = { clave: djangomCola.nuevaClave(), usuario, url: "/sc/captura/", titulo, origen: "/sc/captura/",
                      campos: [["csrfmiddlewaretoken", csrf], ["titulo", titulo]], creado: Date.now(),
                      estado: "pendiente", intentos: 0 };
          await djangomCola.guardar(e);
          return e.clave;
        }""", [usuario, titulo])  # fmt: skip

    def esperar_js(self, js, arg=None, segundos=10):
        """wait_for_function no espera promesas (una Promise es «verdadera»): se sondea con evaluate."""
        limite = time.monotonic() + segundos
        while not self.pagina.evaluate(js, arg):
            self.assertLess(time.monotonic(), limite, js)
            self.pagina.wait_for_timeout(100)

    def paginas_guardadas(self):
        return self.pagina.evaluate("""async () => {
          if (!(await caches.has("dm-sc-paginas-1"))) return [];
          return (await (await caches.open("dm-sc-paginas-1")).keys()).map((r) => new URL(r.url).pathname);
        }""")

    def cortar(self, ruta, despues=False):
        """fetch hacia `ruta` falla como sin red; con `despues`, tras llegar al servidor (la respuesta se pierde)."""
        self.pagina.evaluate("""([ruta, despues]) => {
          const original = window.__fetchOriginal || window.fetch;
          window.__fetchOriginal = original;
          window.__cortar = ruta;
          window.fetch = async (...args) => {
            const url = String(args[0] && args[0].url ? args[0].url : args[0]);
            if (!window.__cortar || !url.includes(window.__cortar)) return original(...args);
            if (despues) await original(...args);
            throw new TypeError("Failed to fetch");
          };
        }""", [ruta, despues])  # fmt: skip

    def estaticos_del_dia(self):
        return self.pagina.evaluate("""async () => {
          if (!(await caches.has("dm-sc-estaticos-1"))) return [];
          const cache = await caches.open("dm-sc-estaticos-1");
          const lista = [];
          for (const r of await cache.keys()) {
            lista.push([new URL(r.url).pathname, (await cache.match(r)).headers.get("X-DM-Copia-De")]);
          }
          return lista;
        }""")

    def test_una_redireccion_de_la_vista_confirma_y_el_formulario_navega(self):
        """Bloqueo 1 del consejo: fetch seguía el 3xx de una vista @idempotente, la respuesta final ya no traía
        X-DM-Envio y el pendiente se reintentaba para siempre."""
        p = self.instalar()
        p.evaluate("() => { document.querySelector('#captura').action = '/sc/redirige/'; }")
        self.capturar("Directo", foto=False)
        p.wait_for_url("**/sc/ficha/7/")
        self.assertEqual(list(Nota.objects.values_list("texto", flat=True)), ["Directo"])
        self.assertEqual(self.cola(), [])
        self.ir("/sc/captura/")
        p.evaluate("() => { document.querySelector('#captura').action = '/sc/redirige/'; }")
        self.contexto.set_offline(True)
        self.capturar("En cola", foto=False)
        expect(p.locator(TEXTO)).to_have_text("Sin señal · 1 pendiente")
        self.contexto.set_offline(False)
        self.esperar_js("() => djangomCola.todas().then((l) => l.length === 0)")
        self.assertEqual(Nota.objects.filter(texto="En cola").count(), 1)
        self.assertEqual(Envio.objects.filter(estado=Envio.Estado.HECHO).count(), 2)

    def test_sin_sesion_no_se_sirve_la_copia_del_dia_y_vuelve_con_su_duena(self):
        """Bloqueo 3 del consejo: una página sin usuario no limpiaba el usuario del SW, y sin red se seguían sirviendo
        las copias del día de la persona anterior."""
        p = self.instalar()
        p.click("[data-dm-sc-descargar]")
        expect(p.locator(".dm-toast-texto").filter(has_text="Listo")).to_be_visible()
        self.assertTrue(self.estaticos_del_dia())
        self.assertEqual({d for _, d in self.estaticos_del_dia()}, {str(self.ana.pk)})
        self.contexto.clear_cookies(name="sessionid")
        self.ir("/sc/publica/")
        self.esperar_js("() => djangomCola.usuarioActual().then((u) => u === '')")
        self.contexto.set_offline(True)
        self.ir("/sc/ficha/1/")
        expect(p.locator("h1")).to_have_text("Sin señal")
        self.contexto.set_offline(False)
        # Ana vuelve a entrar: su día sigue ahí. Beto entra después: lo de Ana se borra, estáticos incluidos.
        self.entrar(self.ana)
        self.ir("/sc/captura/")
        self.esperar_js("(a) => djangomCola.usuarioActual().then((u) => u === a)", str(self.ana.pk))
        self.assertEqual(len(self.paginas_guardadas()), 3)
        self.contexto.clear_cookies(name="sessionid")
        self.ir("/sc/publica/")
        self.esperar_js("() => djangomCola.usuarioActual().then((u) => u === '')")
        beto = User.objects.create_user("beto", password="x")
        self.abrir("/sc/captura/", beto)
        self.esperar_js("(b) => djangomCola.usuarioActual().then((u) => u === b)", str(beto.pk))
        self.assertEqual(self.paginas_guardadas(), [])
        self.assertEqual(self.estaticos_del_dia(), [])

    def test_corregir_y_contar_solo_lo_del_usuario_y_sin_usuario_nada(self):
        """Bloqueo 4 del consejo: `corregir()` cargaba cualquier envío de IndexedDB y `mias()` devolvía todos sin
        usuario: otra persona veía y abría lo capturado por la anterior."""
        p = self.instalar()
        clave = self.pendiente("999999", "Ajeno")
        p.evaluate("""async (k) => {
          const e = await djangomCola.leer(k);
          await djangomCola.guardar({ ...e, estado: "rechazado", mensaje: "no", errores: { titulo: ["no"] } });
        }""", clave)  # fmt: skip
        self.ir("/sinconexion/pendientes/")
        self.ir(f"/sc/captura/#dm-sc-corregir={clave}")
        p.wait_for_timeout(800)
        self.assertEqual(p.input_value("#id_titulo"), "")
        self.assertIsNone(p.get_attribute("#id_titulo", "aria-invalid"))
        self.assertEqual(p.inner_text(TEXTO), "En línea")
        self.contexto.clear_cookies(name="sessionid")
        self.ir("/sc/publica/")
        p.wait_for_timeout(800)
        self.assertEqual(p.inner_text(TEXTO), "En línea")
        self.assertEqual(len(self.cola()), 1)  # no se toca: espera a su autor

    def test_vaciar_espera_a_la_subida_en_curso_y_no_deja_nada(self):
        """Bloqueo 5 del consejo: `vaciar()` no tomaba el candado de la cola, así que un `subir()` en curso volvía a
        guardar el pendiente después de salir."""
        p = self.instalar()
        ana = str(self.ana.pk)
        self.pendiente(ana, "Al salir")
        r = p.evaluate("""async (u) => {
          const original = window.fetch;
          window.fetch = () => new Promise((ok) => setTimeout(() => ok(new Response("x", { status: 500 })), 800));
          const subida = djangomCola.subir({ usuario: u, csrf: djangomUi.csrf(), esperar: true });
          await new Promise((ok) => setTimeout(ok, 150));
          await djangomCola.vaciar(u);
          await subida;
          window.fetch = original;
          return (await djangomCola.todas()).length;
        }""", ana)  # fmt: skip
        self.assertEqual(r, 0)
        self.assertEqual(Nota.objects.count(), 0)

    def test_otros_datos_estrenan_clave_y_los_mismos_la_conservan(self):
        """Bloqueo 6 del consejo: la clave del formulario no se soltaba si el envío no se pudo ni dejar en Pendientes,
        y cambiar los datos daba 409 de huella para siempre."""
        p = self.instalar()
        p.evaluate("() => { navigator.storage.estimate = async () => ({ quota: 1, usage: 1 }); }")
        self.cortar("/sc/captura/", despues=True)  # el servidor guarda, la respuesta se pierde y no cabe en la cola
        self.capturar("Tres", foto=False)
        expect(p.locator("#captura [data-dm-resumen-errores]")).to_contain_text("no tiene espacio")
        self.assertEqual(list(Nota.objects.values_list("texto", flat=True)), ["Tres"])
        clave = p.evaluate("() => document.querySelector('#captura').dataset.dmScClave")
        self.capturar("Tres", foto=False)  # el mismo cuerpo: la misma clave, el servidor lo repite
        p.wait_for_timeout(500)
        self.assertEqual(p.evaluate("() => document.querySelector('#captura').dataset.dmScClave"), clave)
        self.assertEqual(Nota.objects.count(), 1)
        p.evaluate("() => { window.__cortar = ''; }")
        self.capturar("Cuatro", foto=False)
        expect(p.locator(".dm-toast-texto").filter(has_text="Guardado")).to_be_visible()
        self.assertEqual(sorted(Nota.objects.values_list("texto", flat=True)), ["Cuatro", "Tres"])

    def test_una_descarga_parcial_no_borra_los_estaticos_ya_guardados(self):
        """Bloqueo 7 del consejo: con una página caída, los estáticos de esa página se borraban del día."""
        p = self.instalar()
        p.click("[data-dm-sc-descargar]")
        expect(p.locator(".dm-toast-texto").filter(has_text="Listo")).to_be_visible()
        icono = "/static/djangom/sinconexion/icono-192.png"
        self.assertIn(icono, [u for u, _ in self.estaticos_del_dia()])
        self.cortar("/sc/ficha/2/")
        p.click("[data-dm-sc-descargar]")
        expect(p.locator(".dm-toast-texto").filter(has_text="Se guardaron 2 de 3")).to_be_visible()
        self.assertIn(icono, [u for u, _ in self.estaticos_del_dia()])

    def test_otra_persona_en_el_telefono_no_ve_las_paginas_del_dia_de_la_anterior(self):
        """Hallazgo de revisión: la caché del día no tenía dueño; otra persona en el mismo teléfono veía, sin señal,
        las páginas que descargó la anterior."""
        p = self.instalar()
        p.click("[data-dm-sc-descargar]")
        expect(p.locator(".dm-toast-texto").filter(has_text="Listo")).to_be_visible()
        self.assertEqual(len(self.paginas_guardadas()), 3)
        # El SW cree que la sesión es de otra persona (su ventana aún no carga): no sirve la copia de Ana.
        p.evaluate("() => djangomCola.fijarUsuario('999999')")
        self.contexto.set_offline(True)
        self.ir("/sc/ficha/1/")
        expect(p.locator("h1")).to_have_text("Sin señal")
        self.contexto.set_offline(False)
        # Beto abre una página: lo de Ana se borra del teléfono.
        beto = User.objects.create_user("beto", password="x")
        self.abrir("/sc/captura/", beto)
        self.esperar_js("(b) => djangomCola.usuarioActual().then((u) => u === b)", str(beto.pk))
        self.assertEqual(self.paginas_guardadas(), [])

    def test_subir_solo_los_del_usuario_y_otra_persona_no_corta_la_cola(self):
        """Hallazgo de revisión: `subir` sin usuario subía todo y un pendiente «de otra persona» hacía break."""
        p = self.instalar()
        ana = str(self.ana.pk)
        self.pendiente("999999", "Ajeno uno")
        self.pendiente("999999", "Ajeno dos")
        self.pendiente(ana, "Mío")
        self.assertEqual(p.evaluate("() => djangomCola.subir({ csrf: djangomUi.csrf() })")["subidos"], 0)
        r = p.evaluate("(u) => djangomCola.subir({ usuario: u, csrf: djangomUi.csrf() })", ana)
        self.assertEqual(r["subidos"], 1)
        self.assertEqual(list(Nota.objects.values_list("texto", flat=True)), ["Mío"])
        self.assertEqual([e["estado"] for e in self.cola()], ["pendiente", "pendiente"])
        # La sesión es de Ana: los dos de la otra persona se intentan y quedan esperando a su autor, sin cortar.
        r = p.evaluate("() => djangomCola.subir({ usuario: '999999', csrf: djangomUi.csrf() })")
        self.assertTrue(r["sesion"])
        self.assertEqual([e["estado"] for e in self.cola()], ["sesion", "sesion"])
        self.assertEqual(Nota.objects.count(), 1)

    def test_reintentar_durante_una_subida_espera_y_corre_al_soltar_el_candado(self):
        """Hallazgo de revisión: con `ifAvailable`, un «Reintentar» mientras corría la subida automática regresaba
        `ocupado` y se perdía."""
        p = self.instalar()
        clave = self.pendiente(str(self.ana.pk), "En espera")
        p.evaluate("""async (k) => {
          const e = await djangomCola.leer(k);
          await djangomCola.guardar({ ...e, estado: "error", intentos: 3, siguiente: Date.now() + 3600000 });
        }""", clave)  # fmt: skip
        self.ir("/sinconexion/pendientes/")
        p.evaluate(
            """() => { navigator.locks.request("dm-sinconexion-cola", () => new Promise((r) => { window.__soltar = r; })); }"""
        )
        self.esperar_js("() => typeof window.__soltar === 'function'")
        p.locator(f".dm-sc-pendiente[data-clave='{clave}']").get_by_role("button", name="Reintentar").click()
        p.wait_for_timeout(500)
        self.assertEqual(Nota.objects.count(), 0)
        p.evaluate("() => window.__soltar()")
        self.esperar_js("() => djangomCola.todas().then((l) => l.length === 0)")
        self.assertEqual(Nota.objects.get().texto, "En espera")

    def test_background_sync_sube_solo_los_del_ultimo_usuario_de_la_ventana(self):
        """Hallazgo de revisión: `subirSinVentana` del SW subía sin filtrar por usuario. Se dispara el evento `sync`
        por CDP (Playwright no lo expone)."""
        p = self.instalar()
        ana = str(self.ana.pk)
        cdp = self.contexto.new_cdp_session(p)
        registros = []
        cdp.on("ServiceWorker.workerRegistrationUpdated", lambda ev: registros.extend(ev["registrations"]))
        cdp.send("ServiceWorker.enable")
        p.wait_for_timeout(300)
        rid = next(r["registrationId"] for r in registros if not r.get("isDeleted"))

        def sync():
            cdp.send("ServiceWorker.dispatchSyncEvent", {"origin": self.live_server_url, "registrationId": rid,
                                                         "tag": "dm-sinconexion", "lastChance": False})  # fmt: skip

        self.pendiente("999999", "Ajeno")
        self.pendiente(ana, "Mío")
        sync()
        self.esperar_js("() => djangomCola.todas().then((l) => l.length === 1)")
        self.assertEqual(list(Nota.objects.values_list("texto", flat=True)), ["Mío"])
        self.assertEqual([e["estado"] for e in self.cola()], ["pendiente"])
        # Sin el último usuario (salió y nadie ha vuelto a abrir), el SW no sube nada.
        p.evaluate("() => djangomCola.fijarUsuario('')")
        self.pendiente(ana, "Sin ventana")
        sync()
        p.wait_for_timeout(1500)
        self.assertEqual(Nota.objects.count(), 1)
        self.assertEqual(len(self.cola()), 2)


def paginas_firma(usuario):
    return [f"/sc/firma/{ficha.pk}/" for ficha in Ficha.objects.order_by("pk")]


@override_settings(
    ROOT_URLCONF="tests.firmas_sinconexion_urls",
    LOGIN_URL="/entrar/",
    DJANGOM={
        **AJUSTES,
        **AJUSTES_FIRMAS,
        "SINCONEXION_PAGINAS": "tests.test_sinconexion_navegador.paginas_firma",
        # El cascarón viejo, sin djangom/firmas/: firma.js y firmas.css solo pueden venir de «descargar mi día».
        "SINCONEXION_ESTATICOS": ("djangom/ui/", "djangom/sinconexion/"),
    },
)
class DiaConEstaticosTests(navegador.EnNavegador):
    tolerar = SinConexionTests.tolerar

    def test_una_pagina_con_firma_descargada_abre_sin_red_con_su_js(self):
        """Bloqueo de revisión: el cascarón no llevaba djangom/firmas/ ni los estáticos del CRM, y una página del día
        abierta sin señal se quedaba sin su JS y su CSS."""
        ana = User.objects.create_user("ana", password="x")
        ficha = Ficha.objects.create(titulo="Servicio 1", linea=Linea.objects.create(nombre="L"), responsable=ana)
        p = self.abrir("/sinconexion/pendientes/", ana)
        p.wait_for_function("() => !!navigator.serviceWorker.controller", timeout=15000)
        p.evaluate("() => { const b = document.createElement('button'); b.dataset.dmScDescargar = ''; "
                   "b.textContent = 'Descargar'; document.body.append(b); }")  # fmt: skip
        p.click("[data-dm-sc-descargar]")
        expect(p.locator(".dm-toast-texto").filter(has_text="Listo")).to_contain_text("2 páginas")
        self.contexto.set_offline(True)
        p.goto(self.live_server_url + f"/sc/firma/{ficha.pk}/")
        expect(p.locator("[data-dm-sc-copia]")).to_contain_text("copia guardada")
        self.esperar_listo("[data-dm-firma]", "firmas/firma")
        self.assertTrue(
            p.evaluate("() => [...document.styleSheets].some((h) => (h.href || '').includes('firmas.css'))")
        )


class CascaronTests(TestCase):
    def test_el_cascaron_por_defecto_trae_todo_djangom(self):
        from djangom.sinconexion import ajustes

        with self.settings(DJANGOM={}):
            lista = ajustes.cascaron()
        self.assertIn("/static/djangom/firmas/firma.js", lista)
        self.assertIn("/static/djangom/ui/nucleo.js", lista)
