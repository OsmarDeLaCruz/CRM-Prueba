"""/media/ con sesión (despliegue en hatch-vps, 2026-11-01): Caddy no sirve /media/ y las firmas no son públicas."""

from pathlib import Path

from django.test import override_settings

from .base import MEDIA, Base


@override_settings(MEDIA_ROOT=MEDIA)
class MediaConSesion(Base):
    @classmethod
    def setUpTestData(cls):
        for ruta in ("firmas/remisiones/f.png", "razones/coe.png", "partidas/p.png"):
            archivo = Path(MEDIA) / ruta
            archivo.parent.mkdir(parents=True, exist_ok=True)
            archivo.write_bytes(b"\x89PNG")

    def test_sin_sesion_va_a_entrar(self):
        r = self.client.get("/media/razones/coe.png")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/entrar/", r["Location"])

    def test_interno_ve_firmas_y_logos(self):
        self.entrar("direccion")
        self.assertEqual(self.client.get("/media/firmas/remisiones/f.png").status_code, 200)
        self.assertEqual(self.client.get("/media/razones/coe.png").status_code, 200)

    def test_portal_solo_ve_catalogo_y_logos(self):
        self.entrar("cliente_portal")
        self.assertEqual(self.client.get("/media/firmas/remisiones/f.png").status_code, 404)
        self.assertEqual(self.client.get("/media/razones/coe.png").status_code, 200)
        self.assertEqual(self.client.get("/media/partidas/p.png").status_code, 404)  # fotos de cotizaciones ajenas

    def test_portal_no_sale_del_prefijo_con_puntos(self):
        self.entrar("cliente_portal")
        for ruta in ("razones/../firmas/remisiones/f.png", "razones/./../firmas/remisiones/f.png", "razones//f.png"):
            self.assertEqual(self.client.get(f"/media/{ruta}").status_code, 404, ruta)

    def test_no_sale_de_media_root(self):
        self.entrar("direccion")
        self.assertIn(self.client.get("/media/../config/settings.py").status_code, (400, 404))
