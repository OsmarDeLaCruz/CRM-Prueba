"""Acuerdos de la reunión del 13 de noviembre en usuarios y permisos: los permisos se ven al moverlos, solo Dirección y
Administración tienen todos los accesos y operan las tres empresas."""

from django.contrib.auth import get_user_model
from django.urls import reverse

from nucleo import ajustes, roles
from nucleo.models import RazonSocial
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class PermisosAlMomento(Base):
    def setUp(self):
        fabrica.razon("COE")
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.cuenta = self.usuario("ventas", "vende@prueba.mx")
        self.client.force_login(self.dir)

    def test_la_pantalla_trae_lo_que_el_script_necesita(self):
        r = self.client.get(reverse("configuracion:usuario_editar", args=[self.cuenta.pk]))
        self.assertContains(r, "data-co-permisos>")
        self.assertContains(r, "data-co-guardar-permisos")
        self.assertContains(r, "data-co-permisos-aviso")
        self.assertContains(r, "Hay cambios sin guardar.")

    def test_el_servidor_hace_lo_que_la_pantalla_adelanta(self):
        """Crear o editar sin ver no existe: el guardado agrega «Ver», como lo hace el script al mover el interruptor."""
        self.assertEqual(ajustes.normalizar("E"), "VE")
        self.assertEqual(ajustes.normalizar("C"), "VC")
        self.assertEqual(ajustes.normalizar(""), "")


class AccesoTotal(Base):
    def test_solo_direccion_y_administracion_tienen_todos_los_modulos_internos(self):
        con_todo = []
        for rol in roles.MATRIZ:
            modulos = {m for m, _ in roles.MODULOS if m not in roles.MODULOS_EXTERNOS}
            if all("V" in roles.letras(rol, m) for m in modulos):
                con_todo.append(rol)
        self.assertEqual(sorted(con_todo), ["administracion", "direccion"])

    def test_direccion_y_administracion_eligen_cualquiera_de_las_tres_empresas_o_todas(self):
        for prefijo in ("COE", "CDM", "IFB"):
            fabrica.razon(prefijo)
        for rol in ("direccion", "administracion"):
            cuenta = get_user_model().objects.create_user(username=f"{rol}@x.mx", password="x-no-importa-123")
            from djangom import permisos

            permisos.asignar_rol(cuenta, rol)
            self.client.force_login(cuenta)
            marco = self.client.get(reverse("inicio")).context["marco"]
            self.assertEqual({e.prefijo_folios for e in marco.empresas}, {"COE", "CDM", "IFB"}, rol)
            self.assertIsNone(marco.empresa, rol)
        self.assertEqual(RazonSocial.objects.count(), 3)


class BarraLateral(Base):
    """El botón que suelta o fija la barra lateral, junto al nombre de la empresa (lo pone nucleo.js; sin JS la barra es
    fija)."""

    def estatico(self, nombre: str) -> str:
        from pathlib import Path

        import nucleo

        return (Path(nucleo.__file__).parent / "static" / "nucleo" / nombre).read_text(encoding="utf-8")

    def test_el_script_pone_el_boton_junto_a_la_marca_y_recuerda_la_eleccion(self):
        js = self.estatico("nucleo.js")
        self.assertIn("co-riel-fijar", js)
        self.assertIn("coebsa:riel-suelto", js)
        self.assertIn("Soltar la barra lateral", js)
        self.assertIn("tope.insertBefore(fijar, marca ? marca.nextSibling", js)

    def test_la_barra_es_fija_salvo_que_se_suelte(self):
        css = self.estatico("nucleo.css")
        self.assertIn("html:not(.co-riel-suelto) .dm-cuerpo:has(> .dm-riel)", css)
        self.assertIn(".co-riel-fijar { display: none; }", css)

    def test_el_marco_carga_el_script_con_version(self):
        fabrica.razon("COE")
        self.entrar("direccion")
        self.assertContains(self.client.get(reverse("inicio")), "nucleo/nucleo.js?v=")


class BarraLateralSuelta(Base):
    """Soltar la barra la reduce al riel de íconos de djangoM (no la oculta ni la encima): al pasar el cursor se abre y
    desde ahí se vuelve a fijar."""

    def test_suelta_no_se_pisa_el_riel_y_el_script_solo_pone_el_boton_de_fijar(self):
        from pathlib import Path

        base = Path(__file__).resolve().parent.parent / "static" / "nucleo"
        css, js = (base / "nucleo.css").read_text(encoding="utf-8"), (base / "nucleo.js").read_text(encoding="utf-8")
        self.assertNotIn("translateX(-100%)", css)
        self.assertNotIn("visibility: hidden", css.split("Barra lateral fija o suelta")[1].split("Foto que se amplía")[0])
        self.assertNotIn("html.co-riel-suelto .dm-cuerpo", css)
        self.assertIn("html:not(.co-riel-suelto) .dm-cuerpo:has(> .dm-riel) { padding-left: var(--dm-riel-ancho); }", css)
        self.assertIn("co-riel-fijar", js)
        for viejo in ("co-riel-abrir", "co-riel-abierto", "Abrir la barra lateral"):
            self.assertNotIn(viejo, js)
            self.assertNotIn(viejo, css)

    def test_el_marco_carga_el_script_de_la_barra(self):
        fabrica.razon("COE")
        self.entrar("direccion")
        self.assertContains(self.client.get("/"), "nucleo/nucleo.js")


class RolAlInstante(Base):
    """Decisión del 16 nov: la columna «Su rol» cambia sus letras en cuanto se mueve un interruptor y los cambios se
    aplican al oprimir «Guardar permisos»."""

    def setUp(self):
        fabrica.razon("COE")
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.cuenta = self.usuario("ventas", "vende@prueba.mx")
        self.client.force_login(self.dir)

    def pantalla(self):
        return self.client.get(reverse("configuracion:usuario_editar", args=[self.cuenta.pk]))

    def test_cada_fila_trae_su_nivel_su_base_y_la_nota_del_rol(self):
        fila = {f["clave"]: f for f in self.pantalla().context["filas_permisos"]}["cotizaciones"]
        self.assertEqual((fila["nivel"], fila["rol"], fila["rol_letras"], fila["ajustado"]),
                         ("Ver, crear y editar", "Ver, crear y editar", "VCE", False))  # fmt: skip
        r = self.pantalla()
        self.assertContains(r, '<td data-etiqueta="Su rol" data-co-rol-celda data-co-base="VCE" data-co-base-texto="Ver, crear y editar">')
        self.assertContains(r, "<strong data-co-nivel>Ver, crear y editar</strong>")
        self.assertContains(r, "data-co-base-nota hidden")

    def test_el_script_pinta_la_columna_con_los_mismos_textos_que_el_servidor(self):
        from pathlib import Path

        js = (Path(ajustes.__file__).parent / "static" / "nucleo" / "nucleo.js").read_text(encoding="utf-8")
        for texto in ("pintarFila", "letrasDe", "data-co-nivel", "data-co-base-nota", '"VE": "Ver y editar"'):
            self.assertIn(texto, js)
        for letras, texto in ajustes.TEXTO_LETRAS.items():
            self.assertIn(f'"{letras}": "{texto}"', js)

    def test_al_guardar_permisos_la_columna_queda_con_el_nivel_nuevo(self):
        datos = {f"m-{m}": roles.letras("ventas", m) for m, _ in ajustes.MODULOS_AJUSTABLES}
        datos["m-cotizaciones"] = ["V", "E"]  # de «Ver, crear y editar» a «Ver y editar»
        r = self.client.post(reverse("configuracion:usuario_permisos", args=[self.cuenta.pk]), datos)
        self.assertEqual(r.status_code, 302)
        fila = {f["clave"]: f for f in self.pantalla().context["filas_permisos"]}["cotizaciones"]
        self.assertEqual((fila["nivel"], fila["rol"], fila["ajustado"]), ("Ver y editar", "Ver, crear y editar", True))
        r = self.pantalla()
        self.assertContains(r, "<strong data-co-nivel>Ver y editar</strong>")
        self.assertContains(r, "Rol: Ver, crear y editar")

    def test_sin_guardar_no_cambia_nada(self):
        self.pantalla()
        fila = {f["clave"]: f for f in self.pantalla().context["filas_permisos"]}["cotizaciones"]
        self.assertEqual(fila["nivel"], "Ver, crear y editar")

