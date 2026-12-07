"""RESPALDO_ARCHIVOS de respaldar.sh y restaurar.sh --archivos (herramientas/respaldo-vps).

Origen: decisión del usuario del 2026-11-26 (docs/respaldos.md, «Pendiente»): los archivos dejan de copiarse en claro
y van como tar cifrado con age por corrida, completo semanal e incremental diario. Corre los scripts de verdad con
rclone (origen y remoto son directorios), age y Postgres reales, como test_respaldo_vps.py.
"""

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import time

from django.test import SimpleTestCase

from tests.test_respaldo_vps import HERRAMIENTA, PATH, BaseRespaldoVps

HACE_DOS_DIAS = time.time() - 2 * 86400


class RespaldoArchivos(BaseRespaldoVps):
    def setUp(self):
        super().setUp()
        self.origen = self.dir / "storage"
        self.origen.mkdir()
        self.conf = self._config(RESPALDO_ARCHIVOS=f"storage={self.origen}")

    def _escribir(self, ruta, texto, mtime=None):
        destino = self.origen / ruta
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(texto)
        if mtime is not None:
            os.utime(destino, (mtime, mtime))

    def _envejecer(self, *rutas, segundos=2 * 3600):
        """Un archivo que ya entró en un incremental: más viejo que el margen de una hora de la siguiente corrida."""
        for ruta in rutas:
            t = time.time() - segundos
            os.utime(self.origen / ruta, (t, t))

    def _correr_bien(self, conf=None, **env):
        time.sleep(1.1)  # el nombre lleva la hora al segundo
        r = self._correr(conf, **env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def _piezas(self):
        carpeta = self.remoto / "archivos" / "storage"
        return sorted(carpeta.glob("cliente-*.json")) if carpeta.is_dir() else []

    def _manifiesto(self, pieza):
        return json.loads(pieza.read_text())

    def _cifrado(self, pieza, extension=".tar.age"):
        return pieza.with_name(pieza.name.removesuffix(".json") + extension)

    def _rutas(self, pieza):
        claro = self._descifrar(self._cifrado(pieza, ".rutas.age"))
        self.assertEqual(claro.returncode, 0, claro.stderr)
        return {r["Path"]: r["Size"] for r in json.loads(claro.stdout)}

    def _cifrar(self, datos, destino):
        subprocess.run(
            ["age", "-r", self.llave_publica, "-o", str(destino)], input=datos, env={"PATH": PATH}, check=True
        )

    def _contenido(self, pieza):
        claro = self._descifrar(self._cifrado(pieza))
        self.assertEqual(claro.returncode, 0, claro.stderr)
        with tarfile.open(fileobj=io.BytesIO(claro.stdout)) as t:
            return {os.path.normpath(m.name): t.extractfile(m).read().decode() for m in t.getmembers() if m.isfile()}

    def _arbol(self, raiz):
        return {str(p.relative_to(raiz)): p.read_text() for p in sorted(raiz.rglob("*")) if p.is_file()}

    def _estado(self, cual):
        return (self.estado / f"archivos-storage.{cual}").read_text().strip()

    def _marca(self, pieza):
        return pieza.name.removeprefix("cliente-").split("-")[0]

    def test_el_primer_respaldo_es_completo_y_va_cifrado_con_su_manifiesto(self):
        self._escribir("a.txt", "secreto-unico-de-a")
        self._escribir("sub/b.txt", "secreto-unico-de-b")
        self._correr_bien()

        (pieza,) = self._piezas()
        self.assertRegex(pieza.name, r"^cliente-\d{8}T\d{6}Z-completo\.json$")
        cifrado = self._cifrado(pieza)
        self.assertNotIn(b"secreto-unico", cifrado.read_bytes(), "el tar va cifrado")
        lista = self._cifrado(pieza, ".rutas.age")
        self.assertEqual(sorted(p.name for p in pieza.parent.iterdir()), sorted([pieza.name, cifrado.name, lista.name]))
        self.assertNotEqual(self._descifrar(cifrado, self._llave("otra")[0]).returncode, 0, "sin la llave no se lee")
        self.assertEqual(self._contenido(pieza), {"a.txt": "secreto-unico-de-a", "sub/b.txt": "secreto-unico-de-b"})

        m = self._manifiesto(pieza)
        self.assertEqual((m["tipo"], m["desde"], m["archivos"], m["nombre"]), ("completo", None, 2, "storage"))
        self.assertEqual(m["archivo"], cifrado.name)
        self.assertEqual(m["tamano_bytes"], cifrado.stat().st_size)
        self.assertEqual(m["sha256"], hashlib.sha256(cifrado.read_bytes()).hexdigest())
        self.assertNotIn("rutas", m)
        self.assertEqual(m["rutas_archivo"], lista.name)
        self.assertEqual(m["rutas_tamano_bytes"], lista.stat().st_size)
        self.assertEqual(m["rutas_sha256"], hashlib.sha256(lista.read_bytes()).hexdigest())
        self.assertEqual(self._rutas(pieza), {"a.txt": 18, "sub/b.txt": 18})
        self.assertEqual(self._estado("completo"), self._estado("ultima"))
        self.assertEqual(self.hc.rutas(), ["/start", "/"])

    def test_el_segundo_es_incremental_con_solo_lo_nuevo_y_lo_modificado(self):
        self._escribir("a.txt", "uno", mtime=HACE_DOS_DIAS)
        self._escribir("b.txt", "dos", mtime=HACE_DOS_DIAS)
        self._correr_bien()
        self._escribir("a.txt", "uno cambiado")
        self._escribir("c.txt", "tres")
        self._correr_bien()

        completo, incremental = self._piezas()
        self.assertTrue(incremental.name.endswith("-incremental.json"), incremental.name)
        self.assertEqual(self._contenido(incremental), {"a.txt": "uno cambiado", "c.txt": "tres"})
        m = self._manifiesto(incremental)
        self.assertEqual((m["tipo"], m["archivos"]), ("incremental", 2))
        self.assertIsNotNone(m["desde"])

        self._envejecer("a.txt", "c.txt")
        self._correr_bien()
        self.assertEqual(len(self._piezas()), 2, "un incremental sin cambios no sube nada")
        self.assertEqual(self.hc.rutas()[-2:], ["/start", "/"], "y cuenta como corrida buena")

    def test_pasados_los_dias_del_completo_vuelve_a_ser_completo(self):
        self._escribir("a.txt", "uno", mtime=HACE_DOS_DIAS)
        self._correr_bien()
        (self.estado / "archivos-storage.completo").write_text(str(int(time.time()) - 8 * 86400))
        self._escribir("b.txt", "dos")

        self._correr_bien(
            self._config(RESPALDO_ARCHIVOS=f"storage={self.origen}", RESPALDO_ARCHIVOS_COMPLETO_DIAS="10")
        )
        self.assertTrue(self._piezas()[-1].name.endswith("-incremental.json"), "10 días aún no se cumplen")

        self._correr_bien(self._config(RESPALDO_ARCHIVOS=f"storage={self.origen}"))
        ultima = self._piezas()[-1]
        self.assertTrue(ultima.name.endswith("-completo.json"), ultima.name)
        self.assertEqual(self._contenido(ultima), {"a.txt": "uno", "b.txt": "dos"})
        self.assertGreater(int(self._estado("completo")), time.time() - 60)

    def test_una_subida_que_falla_no_avanza_el_estado_y_la_siguiente_trae_los_cambios(self):
        self._escribir("a.txt", "uno", mtime=time.time() - 5 * 86400)
        self._correr_bien()
        # La última corrida buena fue hace tres días y el archivo nuevo es de hace dos: si una corrida fallida moviera
        # el estado a hoy, el margen de una hora ya no lo alcanzaría.
        hace_tres = str(int(time.time()) - 3 * 86400)
        (self.estado / "archivos-storage.ultima").write_text(hace_tres)
        self._escribir("d.txt", "nuevo", mtime=HACE_DOS_DIAS)

        real = shutil.which("rclone", path=PATH)
        env = self._falso("rclone", f'case "$*" in copyto*-incremental*) exit 1 ;; esac\nexec "{real}" "$@"\n')
        time.sleep(1.1)
        r = self._correr(**env)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.hc.rutas()[-2:], ["/start", "/fail"])
        self.assertIn("subida", self.hc.pings[-1]["cuerpo"])
        self.assertEqual(self._estado("ultima"), hace_tres)
        self.assertEqual(list(self.estado.glob("tmp.*")), [], "no queda nada en claro")

        self._correr_bien()
        self.assertEqual(self._contenido(self._piezas()[-1]), {"d.txt": "nuevo"})

    def test_sin_espacio_para_bajar_los_archivos_falla_con_fail(self):
        self._escribir("a.txt", "uno")
        df = "echo 'Filesystem 1024-blocks Used Available Capacity Mounted on'\necho '/dev/x 100 99 1 99% /'\n"
        r = self._correr(**self._falso("df", df))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.hc.rutas(), ["/start", "/fail"])
        self.assertIn("sin espacio", self.hc.pings[-1]["cuerpo"])
        self.assertEqual(self._piezas(), [])
        self.assertFalse((self.estado / "archivos-storage.ultima").exists())

    def test_un_borrado_en_el_origen_no_llega_al_respaldo_y_los_volumenes_van_cifrados(self):
        volumen = self.dir / "volumen"
        volumen.mkdir()
        (volumen / "datos.txt").write_text("contenido del volumen")
        conf = self._config(RESPALDO_ARCHIVOS=f"storage={self.origen}", RESPALDO_VOLUMENES=f"n8n={volumen}")
        self._escribir("a.txt", "uno", mtime=HACE_DOS_DIAS)
        self._correr_bien(conf)
        (self.origen / "a.txt").unlink()
        self._escribir("b.txt", "dos")
        self._correr_bien(conf)

        completo, incremental = self._piezas()
        self.assertEqual(self._contenido(completo), {"a.txt": "uno"}, "el completo anterior conserva lo borrado")
        self.assertEqual(self._contenido(incremental), {"b.txt": "dos"})
        tars = sorted((self.remoto / "archivos" / "volumenes").glob("cliente-vol-n8n-*.tar.age"))
        self.assertEqual(len(tars), 2)
        claro = self._descifrar(tars[0])
        self.assertEqual(claro.returncode, 0)
        listado = subprocess.run(["tar", "-tf", "-"], input=claro.stdout, capture_output=True)
        self.assertIn(b"datos.txt", listado.stdout)

    def test_un_nombre_de_archivos_o_dias_invalidos_salen_con_2(self):
        for cambios in (
            {"RESPALDO_ARCHIVOS": f"st.orage={self.origen}"},
            {"RESPALDO_ARCHIVOS": f"volumenes={self.origen}"},
            {"RESPALDO_ARCHIVOS": f"storage={self.origen}", "RESPALDO_ARCHIVOS_COMPLETO_DIAS": "0"},
        ):
            with self.subTest(cambios):
                self.assertEqual(self._correr(self._config(**cambios)).returncode, 2)

    # --- restaurar.sh --archivos ------------------------------------------------------------------------------------

    def _tres_piezas(self):
        """Completo con a y b; incremental con a cambiado y c; incremental con b cambiado. Da el árbol tras el primero."""
        self._escribir("a.txt", "uno", mtime=HACE_DOS_DIAS)
        self._escribir("sub/b.txt", "dos", mtime=HACE_DOS_DIAS)
        self._correr_bien()
        self._escribir("a.txt", "uno cambiado")
        self._escribir("c.txt", "tres")
        self._correr_bien()
        intermedio = self._arbol(self.origen)
        self._envejecer("a.txt", "c.txt")
        self._escribir("sub/b.txt", "dos cambiado")
        self._correr_bien()
        self.assertEqual(
            [p.name.rsplit("-", 1)[1] for p in self._piezas()],
            ["completo.json", "incremental.json", "incremental.json"],
        )
        return intermedio

    def test_restaurar_archivos_reconstruye_el_arbol_al_momento_pedido(self):
        intermedio = self._tres_piezas()
        _, inc1, _ = self._piezas()

        destino = self.dir / "a-la-mitad"
        r = self._restaurar("--archivos", "storage", "--hasta", self._marca(inc1), "--destino", str(destino))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._arbol(destino), intermedio)
        self.assertEqual(intermedio, {"a.txt": "uno cambiado", "sub/b.txt": "dos", "c.txt": "tres"})

        final = self.dir / "al-final"
        r = self._restaurar("--archivos", "storage", "--destino", str(final))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._arbol(final), self._arbol(self.origen))
        self.assertIn("3 archivos", r.stdout)

        r = self._restaurar("--archivos", "storage", "--destino", str(final))
        self.assertEqual(r.returncode, 2, "solo en una carpeta nueva")
        r = self._restaurar("--archivos", "storage", "--hasta", "20000101T000000Z", "--destino", str(self.dir / "x"))
        self.assertEqual(r.returncode, 1, "no hay completo antes de esa fecha")

    def test_restaurar_archivos_falla_si_un_manifiesto_no_cuadra_y_deja_hueco(self):
        self._tres_piezas()
        _, inc1, _ = self._piezas()
        original = inc1.read_text()
        m = json.loads(original)
        lista = self._cifrado(inc1, ".rutas.age")
        rutas_original = lista.read_bytes()
        rutas = [{"Path": p, "Size": 999 if i == 0 else n} for i, (p, n) in enumerate(self._rutas(inc1).items())]
        self._cifrar(json.dumps(rutas).encode(), lista)
        rutas_mal = lista.read_bytes()
        lista.write_bytes(rutas_original)
        casos = {
            "sha256": ({**m, "sha256": "0" * 64}, rutas_original),
            "archivos": ({**m, "archivos": m["archivos"] + 1}, rutas_original),
            "tar no cuadra": (
                {**m, "rutas_tamano_bytes": len(rutas_mal), "rutas_sha256": hashlib.sha256(rutas_mal).hexdigest()},
                rutas_mal,
            ),
        }
        for i, (motivo, (alterado, bytes_rutas)) in enumerate(casos.items()):
            with self.subTest(motivo):
                inc1.write_text(json.dumps(alterado))
                lista.write_bytes(bytes_rutas)
                r = self._restaurar("--archivos", "storage", "--destino", str(self.dir / f"mal{i}"))
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn(motivo, r.stderr)
                self.assertIn("se salta", r.stderr)
                self.assertIn("hueco", r.stderr, "el incremental siguiente no cubre al roto")
        inc1.write_text(original)
        lista.write_bytes(rutas_original)
        r = self._restaurar("--archivos", "storage", "--destino", str(self.dir / "bien"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_ningun_manifiesto_en_claro_lleva_nombres_de_archivo(self):
        self._escribir("clientes-maria-lopez/contrato-juan-perez.pdf", "x", mtime=HACE_DOS_DIAS)
        self._correr_bien()
        self._escribir("recibo-ana-gomez.pdf", "y")
        self._correr_bien()

        jsons = sorted(self.remoto.rglob("*.json"))
        self.assertEqual(len(jsons), 4, "dos volcados, el completo y el incremental")
        for j in jsons:
            for nombre in ("maria-lopez", "juan-perez", "ana-gomez", ".pdf"):
                self.assertNotIn(nombre, j.read_text(), f"{j.name} trae {nombre} en claro")
        completo, incremental = self._piezas()
        self.assertEqual(self._rutas(completo), {"clientes-maria-lopez/contrato-juan-perez.pdf": 1})
        self.assertEqual(self._rutas(incremental), {"recibo-ana-gomez.pdf": 1})

    def test_restaurar_salta_una_pieza_rota_que_la_siguiente_cubre(self):
        self._escribir("a.txt", "uno", mtime=HACE_DOS_DIAS)
        self._correr_bien()
        del_completo = self._estado("ultima")
        self._escribir("b.txt", "dos")
        self._correr_bien()
        # Como si la verificación de esa subida hubiera fallado: el estado no avanzó y el siguiente trae lo mismo.
        (self.estado / "archivos-storage.ultima").write_text(del_completo)
        self._escribir("c.txt", "tres")
        self._correr_bien()
        _, inc1, inc2 = self._piezas()
        self.assertEqual(self._rutas(inc2), {"b.txt": 3, "c.txt": 4})
        inc1.write_text(inc1.read_text()[:40])

        destino = self.dir / "saltando"
        r = self._restaurar("--archivos", "storage", "--destino", str(destino))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"se salta {inc1.name}", r.stderr)
        self.assertEqual(self._arbol(destino), self._arbol(self.origen))

    def test_restaurar_falla_si_una_pieza_rota_deja_un_hueco(self):
        self._escribir("a.txt", "uno", mtime=HACE_DOS_DIAS)
        self._correr_bien()
        self._escribir("b.txt", "dos")
        self._correr_bien()
        self._envejecer("b.txt")
        self._escribir("c.txt", "tres")
        self._correr_bien()
        _, inc1, _ = self._piezas()
        inc1.write_text(inc1.read_text()[:40])

        r = self._restaurar("--archivos", "storage", "--destino", str(self.dir / "hueco"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"se salta {inc1.name}", r.stderr)
        self.assertIn("hueco", r.stderr)

    def test_restaurar_no_da_por_bueno_un_arbol_si_las_ultimas_piezas_estan_rotas(self):
        """Consejo 0.15.1: una pieza rota al final no la cubre ninguna; el árbol queda más viejo que lo pedido y la
        restauración no puede salir con 0."""
        self._escribir("a.txt", "uno", mtime=HACE_DOS_DIAS)
        self._correr_bien()
        self._escribir("b.txt", "dos")
        self._correr_bien()
        _, inc = self._piezas()
        inc.write_text(inc.read_text()[:40])

        destino = self.dir / "a-medias"
        r = self._restaurar("--archivos", "storage", "--destino", str(destino))
        self.assertEqual(r.returncode, 6, r.stdout + r.stderr)
        self.assertIn(f"se salta {inc.name}", r.stderr)
        self.assertIn("llega solo hasta", r.stderr)
        self.assertNotIn("LISTO", r.stdout)
        self.assertEqual(self._arbol(destino), {"a.txt": "uno"})

    def test_una_corrida_sin_cambios_no_abre_un_hueco_en_la_cadena(self):
        self._escribir("a.txt", "uno", mtime=HACE_DOS_DIAS)
        self._correr_bien()
        del_completo = self._estado("ultima")
        self._correr_bien()
        self.assertEqual(self._estado("ultima"), del_completo, "sin pieza nueva el estado no se mueve")
        self._escribir("b.txt", "dos")
        self._correr_bien()

        destino = self.dir / "sin-hueco"
        r = self._restaurar("--archivos", "storage", "--destino", str(destino))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._arbol(destino), {"a.txt": "uno", "b.txt": "dos"})

    def _pieza_a_mano(self, miembros, marca="20261126T000000Z"):
        """Un completo forjado con la llave de prueba: miembros son (TarInfo, bytes o None)."""
        carpeta = self.remoto / "archivos" / "storage"
        shutil.rmtree(carpeta, ignore_errors=True)
        carpeta.mkdir(parents=True)
        tar = io.BytesIO()
        with tarfile.open(fileobj=tar, mode="w") as t:
            for info, datos in miembros:
                t.addfile(info, io.BytesIO(datos) if datos is not None else None)
        base = f"cliente-{marca}-completo"
        rutas = [{"Path": os.path.normpath(i.name), "Size": i.size} for i, _ in miembros if i.isfile()]
        self._cifrar(tar.getvalue(), carpeta / f"{base}.tar.age")
        self._cifrar(json.dumps(rutas).encode(), carpeta / f"{base}.rutas.age")
        cifrado, lista = (carpeta / f"{base}.tar.age").read_bytes(), (carpeta / f"{base}.rutas.age").read_bytes()
        d, h = marca[:8], marca[9:15]
        manifiesto = {
            "manifiesto_version": 1, "base": "cliente", "nombre": "storage", "tipo": "completo",
            "creado": f"{d[:4]}-{d[4:6]}-{d[6:]}T{h[:2]}:{h[2:4]}:{h[4:]}Z", "desde": None,
            "archivo": f"{base}.tar.age", "archivos": len(rutas), "tamano_bytes": len(cifrado),
            "sha256": hashlib.sha256(cifrado).hexdigest(), "rutas_archivo": f"{base}.rutas.age",
            "rutas_tamano_bytes": len(lista), "rutas_sha256": hashlib.sha256(lista).hexdigest(),
        }  # fmt: skip
        (carpeta / f"{base}.json").write_text(json.dumps(manifiesto))

    def _archivo_tar(self, nombre, datos=b"x", modo=0o644):
        info = tarfile.TarInfo(nombre)
        info.size, info.mode = len(datos), modo
        return info, datos

    def test_restaurar_rechaza_un_tar_con_entradas_fuera_del_destino(self):
        fuera = self.dir / "fuera"
        enlace = tarfile.TarInfo("enlace")
        enlace.type, enlace.linkname = tarfile.SYMTYPE, str(fuera)
        casos = {
            "punto punto": self._archivo_tar("../fuera"),
            "ruta absoluta": self._archivo_tar(str(fuera)),
            "enlace": (enlace, None),
        }
        for i, (motivo, miembro) in enumerate(casos.items()):
            with self.subTest(motivo):
                self._pieza_a_mano([self._archivo_tar("bien.txt"), miembro])
                destino = self.dir / f"forjado{i}" / "destino"
                r = self._restaurar("--archivos", "storage", "--destino", str(destino))
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("entrada no permitida", r.stderr)
                self.assertFalse(fuera.exists() or fuera.is_symlink(), "nada fuera del destino")
                self.assertFalse((destino.parent / "fuera").exists())
                self.assertEqual(list(destino.iterdir()), [], "ni siquiera lo bueno del mismo tar")

    def test_restaurar_sanea_los_permisos_del_tar(self):
        pythons = {"python3 del PATH": {}}
        if os.path.exists("/usr/bin/python3"):
            pythons["/usr/bin/python3"] = self._falso("python3", 'exec /usr/bin/python3 "$@"\n')
        directorio = tarfile.TarInfo("sub")
        directorio.type, directorio.mode = tarfile.DIRTYPE, 0o7000
        self._pieza_a_mano(
            [(directorio, None), self._archivo_tar("sub/cero.txt", modo=0), self._archivo_tar("suid.sh", modo=0o6755)]
        )
        for i, (cual, env) in enumerate(pythons.items()):
            with self.subTest(cual):
                destino = self.dir / f"modos{i}"
                r = self._restaurar("--archivos", "storage", "--destino", str(destino), **env)
                self.assertEqual(r.returncode, 0, r.stderr)
                modos = {p: (destino / p).stat().st_mode & 0o7777 for p in ("sub", "sub/cero.txt", "suid.sh")}
                self.assertEqual(modos, {"sub": 0o755, "sub/cero.txt": 0o644, "suid.sh": 0o644})

    def test_el_arbol_en_claro_se_borra_antes_de_subir(self):
        self._escribir("a.txt", "uno")
        real = shutil.which("rclone", path=PATH)
        aviso = self.dir / "arbol-vivo"
        cuerpo = (
            f'case "$*" in copyto*.tar.age*|copyto*.rutas.age*|copyto*storage/*.json*)\n'
            f'  for d in "{self.estado}"/tmp.*/arch-*; do [ -e "$d" ] && echo "$d" >>"{aviso}"; done ;;\nesac\n'
            f'exec "{real}" "$@"\n'
        )
        self._correr_bien(**self._falso("rclone", cuerpo))
        self.assertEqual(len(self._piezas()), 1)
        self.assertFalse(aviso.exists(), aviso.read_text() if aviso.exists() else "")

    def test_un_estado_en_el_futuro_hace_un_completo(self):
        self._escribir("a.txt", "uno", mtime=HACE_DOS_DIAS)
        self._correr_bien()
        (self.estado / "archivos-storage.ultima").write_text(str(int(time.time()) + 86400))
        self._escribir("b.txt", "dos", mtime=HACE_DOS_DIAS)
        self._correr_bien()
        ultima = self._piezas()[-1]
        self.assertTrue(ultima.name.endswith("-completo.json"), ultima.name)
        self.assertEqual(self._contenido(ultima), {"a.txt": "uno", "b.txt": "dos"})

    def test_un_par_sin_nombre_o_sin_llaves_sale_con_2_sin_correr_age(self):
        for par in (f"={self.origen}", "storage", "storage=", f"storage={self.origen} ={self.origen}"):
            with self.subTest(par):
                r = self._correr(self._config(RESPALDO_ARCHIVOS=par))
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("nombre=origen", r.stderr)
                self.assertEqual(self.hc.rutas()[-1], "/fail")

        marca = self.dir / "age-corrio"
        env = self._falso("age", f'echo "$*" >>"{marca}"\nexit 1\n')
        r = self._correr(self._config(RESPALDO_AGE_LLAVES=""), **env)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("falta RESPALDO_AGE_LLAVES", r.stderr)
        self.assertEqual(self.hc.rutas()[-1], "/fail")
        self.assertFalse(marca.exists(), "age no corre sin destinatarios")
        self.assertEqual(self._respaldos(), [])

    def test_una_ruta_que_fue_archivo_y_luego_carpeta_falla_cerrado(self):
        self._escribir("x", "archivo", mtime=HACE_DOS_DIAS)
        self._correr_bien()
        (self.origen / "x").unlink()
        self._escribir("x/y.txt", "dentro")
        self._correr_bien()

        r = self._restaurar("--archivos", "storage", "--destino", str(self.dir / "choca"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("no se pudo extraer", r.stderr)
        self.assertNotIn("se salta", r.stderr, "una pieza a medio extraer no se salta")


class MargenCompartido(SimpleTestCase):
    def test_respaldar_y_restaurar_usan_el_mismo_margen(self):
        """Consejo 0.15.1: el margen por relojes vive en los dos scripts; si cambia en uno solo, restaurar ve huecos
        falsos en la cadena o deja pasar uno real."""
        patron = re.compile(r"^MARGEN_ARCHIVOS_SEG=(\d+)$", re.M)
        valores = [patron.findall((HERRAMIENTA / s).read_text()) for s in ("respaldar.sh", "restaurar.sh")]
        self.assertTrue(all(len(v) == 1 for v in valores), valores)
        self.assertEqual(valores[0], valores[1])
