"""Formulario de una regla (fase E): del POST de la pantalla al JSON de `automatizaciones.crear` y `.editar`, y de vuelta.

Nadie escribe JSON: el disparador, las condiciones («campo, operador, valor» con «todas» o «alguna», sin anidar) y
cada paso son campos. Los nombres de los campos no llevan el orden: cada paso y cada condición tiene una clave
(`paso-<clave>-titulo`, `condiciones-<clave>-op`) y el orden es el de los `paso` y `<lista>-fila` en el POST. Así
el JS solo mueve, quita o clona bloques, sin renumerar nombres, y sin JS los botones hacen lo mismo en el servidor.

Lo que valida es la acción: aquí solo se convierte texto (números, listas, JSON de un cuerpo). Un error de la acción
trae su `loc` de pydantic o el campo del ValidationError del servicio; `ubicar` lo lleva al nombre del campo de la
pantalla, que es también el id del elemento (`dm-autom-<nombre>`) al que enlaza el resumen de errores.
"""

import json
import re
import secrets
from dataclasses import dataclass, field

from djangom.acciones import registro

from . import legible

CLAVE = re.compile(r"^[a-z0-9]{1,16}$")
ENTERO = re.compile(r"^-?\d{1,12}$")
NUMERO = re.compile(r"^-?\d{1,15}(\.\d{1,10})?$")
TIPOS_DISPARADOR = ("evento", "programado", "fecha", "webhook", "mensaje")
TIPOS_PASO = tuple(legible.TIPOS_PASO)
CAMPOS = {
    "accion": ("accion",),
    "condicion": ("motivo",),
    "esperar": ("modo", "dias", "horas", "minutos", "hasta"),
    "aprobacion": ("rol", "titulo", "texto", "caduca_horas", "al_caducar"),
    "notificar": ("rol", "titulo", "texto", "enlace"),
    "webhook": ("url", "cuerpo"),
    "ia": ("tarea", "instrucciones", "entrada", "opciones", "campos", "variable", "modelo", "max_tokens"),
}
FILAS_MAX = 50
GENERAL = "__all__"
OMITIR = object()


def nueva_clave() -> str:
    return secrets.token_hex(4)


def _claves(valores: list[str], tope: int) -> list[str]:
    vistas: list[str] = []
    for valor in valores:
        if CLAVE.fullmatch(valor) and valor not in vistas:
            vistas.append(valor)
    return vistas[:tope]


def _texto(valor) -> str:
    """Un valor guardado como texto del campo: listas sencillas con comas, lo demás en JSON."""
    if valor is None:
        return ""
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if isinstance(valor, str):
        return valor
    if isinstance(valor, int | float):
        return str(valor)
    if isinstance(valor, list) and all(isinstance(v, str | int) and "," not in str(v) for v in valor):
        return ", ".join(str(v) for v in valor)
    return json.dumps(valor, ensure_ascii=False)


@dataclass
class Lista:
    """Condiciones de un grupo: las de la regla, el filtro de un disparador o un paso «condicion»."""

    pre: str
    modo: str = "todas"
    filas: list[dict] = field(default_factory=list)
    # Un grupo con grupos anidados (armado por la acción o por un agente) no cabe en la pantalla: viaja tal cual.
    anidado: str = ""
    enviadas: list[str] = field(default_factory=list)

    def agregar(self) -> None:
        if len(self.filas) < FILAS_MAX:
            self.filas.append({"clave": nueva_clave(), "campo": "", "op": "=", "valor": ""})

    def a_json(self, errores: dict) -> dict | None:
        self.enviadas = []
        if self.anidado:
            try:
                grupo = json.loads(self.anidado)
            except ValueError:
                errores.setdefault(f"{self.pre}-anidado", []).append("No es JSON válido.")
                return None
            return grupo or None
        condiciones = []
        for fila in self.filas:
            if not fila["campo"] and not fila["valor"]:
                continue
            condicion = {"campo": fila["campo"], "op": fila["op"]}
            valor = fila["valor"]
            if fila["op"] == "en":
                condicion["valor"] = [v.strip() for v in valor.split(",") if v.strip()]
            elif fila["op"] == "existe":
                si_no = {"sí": True, "si": True, "true": True, "no": False, "false": False}
                if valor:
                    condicion["valor"] = si_no.get(valor.lower(), valor)
            else:
                condicion["valor"] = valor
            condiciones.append(condicion)
            self.enviadas.append(fila["clave"])
        return {self.modo: condiciones} if condiciones else None


def lista_del_post(post, pre: str) -> Lista:
    filas = [
        {"clave": c, "campo": post.get(f"{pre}-{c}-campo", "").strip(), "op": post.get(f"{pre}-{c}-op", "="),
         "valor": post.get(f"{pre}-{c}-valor", "").strip()}
        for c in _claves(post.getlist(f"{pre}-fila"), FILAS_MAX)
    ]  # fmt: skip
    modo = post.get(f"{pre}-modo")
    return Lista(pre, modo if modo in ("todas", "alguna") else "todas", filas, post.get(f"{pre}-anidado", "").strip())


def lista_de_json(pre: str, grupo: dict | None) -> Lista:
    grupo = grupo or {}
    modo = "alguna" if grupo.get("alguna") is not None else "todas"
    elementos = grupo.get(modo) or []
    if any(not isinstance(e, dict) or "campo" not in e for e in elementos):
        return Lista(pre, modo, anidado=json.dumps(grupo, ensure_ascii=False))
    filas = [
        {"clave": nueva_clave(), "campo": e.get("campo", ""), "op": e.get("op", "="),
         "valor": ("sí" if e["valor"] else "no") if isinstance(e.get("valor"), bool) else _texto(e.get("valor"))}
        for e in elementos
    ]  # fmt: skip
    return Lista(pre, modo, filas)


# --- Datos de un paso «accion», según el esquema JSON de la entrada de la acción ---------------------------------


def _resolver(esquema: dict, defs: dict) -> dict:
    if "$ref" in esquema:
        return {**_resolver(defs.get(esquema["$ref"].rsplit("/", 1)[-1], {}), defs),
                **{k: v for k, v in esquema.items() if k != "$ref"}}  # fmt: skip
    for llave in ("anyOf", "oneOf"):
        if llave in esquema:
            opciones = [o for o in esquema[llave] if o.get("type") != "null"]
            if len(opciones) == 1:
                return {**_resolver(opciones[0], defs), **{k: v for k, v in esquema.items() if k != llave}}
    return esquema


def _clase(esquema: dict, defs: dict) -> str:
    if "enum" in esquema:
        return "opciones"
    tipo = esquema.get("type")
    if tipo == "boolean":
        return "bool"
    if tipo == "integer":
        return "entero"
    if tipo == "number":
        return "numero"
    if tipo == "string":
        if esquema.get("format") in ("date", "date-time"):
            return "fecha"
        return "largo" if (esquema.get("maxLength") or 0) >= 500 else "texto"
    if tipo == "array" and _resolver(esquema.get("items", {}), defs).get("type") in ("string", "integer", "number"):
        return "lista"
    return "json"


def campos_de_accion(nombre: str, valores: dict, pre: str) -> list[dict]:
    """Un campo por propiedad de la entrada de la acción, con lo escrito en `valores` ({propiedad: texto})."""
    definicion = registro.todas_por_nombre().get(nombre)
    if definicion is None:
        return []
    esquema = definicion.esquema()
    defs, requeridos = esquema.get("$defs", {}), set(esquema.get("required", []))
    campos = []
    for prop, crudo in esquema.get("properties", {}).items():
        sub = _resolver(crudo, defs)
        clase = _clase(sub, defs)
        items = _resolver(sub.get("items", {}), defs) if clase == "lista" else {}
        campos.append({
            "nombre": f"{pre}-d-{prop}", "prop": prop, "etiqueta": sub.get("title") or prop, "clase": clase,
            "opciones": [str(o) for o in sub.get("enum", [])], "enum": sub.get("enum", []),
            "requerido": prop in requeridos, "valor": valores.get(prop, ""), "ayuda": sub.get("description", ""),
            "items": items.get("type", ""), "variable": "{{" in str(valores.get(prop, "")),
        })  # fmt: skip
    return campos


def _convertir(campo: dict, errores: dict):
    crudo = (campo["valor"] or "").strip()
    clase, nombre = campo["clase"], campo["nombre"]
    if crudo == "":
        return OMITIR
    if "{{" in crudo and clase != "json":
        return crudo
    if clase == "entero":
        if ENTERO.fullmatch(crudo):
            return int(crudo)
        errores.setdefault(nombre, []).append("Escribe un número entero o una variable {{...}}.")
        return OMITIR
    if clase == "numero":
        if NUMERO.fullmatch(crudo):
            return crudo  # como texto: pydantic lo lleva a Decimal o float sin perder decimales
        errores.setdefault(nombre, []).append("Escribe un número (con punto decimal) o una variable {{...}}.")
        return OMITIR
    if clase == "bool":
        return {"true": True, "false": False}.get(crudo, crudo)
    if clase == "opciones":
        return next((o for o in campo["enum"] if str(o) == crudo), crudo)
    if clase == "lista" and not crudo.startswith("["):
        partes = [p.strip() for p in crudo.split(",") if p.strip()]
        return [int(p) if campo["items"] == "integer" and ENTERO.fullmatch(p) else p for p in partes]
    if clase in ("lista", "json"):
        try:
            return json.loads(crudo)
        except ValueError:
            errores.setdefault(nombre, []).append("No es JSON válido.")
            return OMITIR
    return crudo


# --- Pasos -------------------------------------------------------------------------------------------------------


def paso_nuevo(tipo: str, clave: str | None = None) -> dict:
    clave = clave or nueva_clave()
    paso = {"clave": clave, "tipo": tipo, "pre": f"paso-{clave}", "etiqueta": legible.TIPOS_PASO.get(tipo, tipo)}
    paso.update(dict.fromkeys(CAMPOS[tipo], ""))
    if tipo == "accion":
        paso["datos"] = {}
    if tipo == "condicion":
        paso["lista"] = Lista(f"paso-{clave}-c")
        paso["lista"].agregar()
    if tipo == "esperar":
        paso["modo"] = "duracion"
    if tipo in ("aprobacion", "notificar"):
        paso["usuarios"] = []
    if tipo == "aprobacion":
        paso.update(caduca_horas="72", al_caducar="rechazar")
    if tipo == "notificar":
        paso["correo"] = False
    if tipo == "ia":
        paso.update(tarea="clasificar", modelo="rapido")
    return paso


def paso_del_post(post, clave: str) -> dict | None:
    tipo = post.get(f"paso-{clave}-tipo")
    if tipo not in CAMPOS:
        return None
    paso = paso_nuevo(tipo, clave)
    pre = paso["pre"]
    for nombre in CAMPOS[tipo]:
        paso[nombre] = post.get(f"{pre}-{nombre}", "").strip()
    if tipo in ("aprobacion", "notificar"):
        paso["usuarios"] = [u for u in post.getlist(f"{pre}-usuarios") if u.isdigit()]
    if tipo == "notificar":
        paso["correo"] = bool(post.get(f"{pre}-correo"))
    if tipo == "accion":
        largo = len(f"{pre}-d-")
        paso["datos"] = {llave[largo:]: post.get(llave, "") for llave in post if llave.startswith(f"{pre}-d-")}
    if tipo == "condicion":
        paso["lista"] = lista_del_post(post, f"{pre}-c")
    return paso


def paso_de_json(datos: dict) -> dict:
    tipo = datos.get("tipo") if datos.get("tipo") in CAMPOS else "accion"
    paso = paso_nuevo(tipo)
    for nombre in CAMPOS[tipo]:
        if nombre in datos:
            paso[nombre] = _texto(datos[nombre])
    if tipo == "accion":
        paso["datos"] = {p: _texto(v) for p, v in (datos.get("datos") or {}).items()}
    elif tipo == "condicion":
        paso["lista"] = lista_de_json(f"{paso['pre']}-c", {k: datos[k] for k in ("todas", "alguna") if k in datos})
    elif tipo == "esperar":
        paso["modo"] = "hasta" if datos.get("hasta") else "duracion"
        for nombre in ("dias", "horas", "minutos"):
            valor = (datos.get("duracion") or {}).get(nombre)
            paso[nombre] = str(valor) if valor else ""
    elif tipo in ("aprobacion", "notificar"):
        paso["usuarios"] = [str(u) for u in datos.get("usuarios") or []]
        paso["correo"] = bool(datos.get("correo"))
    elif tipo == "webhook":
        paso["cuerpo"] = json.dumps(datos.get("cuerpo"), ensure_ascii=False, indent=2) if datos.get("cuerpo") else ""
    elif tipo == "ia":
        paso["opciones"] = "\n".join(datos.get("opciones") or [])
        paso["campos"] = "\n".join(f"{n}: {t}" for n, t in (datos.get("campos") or {}).items())
    return paso


def _entero(texto: str, nombre: str, errores: dict):
    if ENTERO.fullmatch(texto):
        return int(texto)
    errores.setdefault(nombre, []).append("Escribe un número entero.")
    return OMITIR


def _con(destino: dict, llave: str, valor) -> None:
    if valor is not OMITIR:
        destino[llave] = valor


def paso_a_json(paso: dict, errores: dict) -> dict:
    tipo, pre = paso["tipo"], paso["pre"]
    datos: dict = {"tipo": tipo}
    if tipo == "accion":
        datos["accion"] = paso["accion"]
        datos["datos"] = {}
        for campo in campos_de_accion(paso["accion"], paso["datos"], pre):
            _con(datos["datos"], campo["prop"], _convertir(campo, errores))
    elif tipo == "condicion":
        datos.update(paso["lista"].a_json(errores) or {})
        if paso["motivo"]:
            datos["motivo"] = paso["motivo"]
    elif tipo == "esperar":
        if paso["modo"] == "hasta":
            datos["hasta"] = paso["hasta"]
        else:
            datos["duracion"] = {}
            for nombre in ("dias", "horas", "minutos"):
                if paso[nombre]:
                    _con(datos["duracion"], nombre, _entero(paso[nombre], f"{pre}-{nombre}", errores))
    elif tipo in ("aprobacion", "notificar"):
        datos["usuarios"] = [int(u) for u in paso["usuarios"]]
        if paso["rol"]:
            datos["rol"] = paso["rol"]
        datos["titulo"] = paso["titulo"]
        for nombre in ("texto", "enlace"):
            if paso.get(nombre):
                datos[nombre] = paso[nombre]
        if tipo == "aprobacion":
            if paso["caduca_horas"]:
                _con(datos, "caduca_horas", _entero(paso["caduca_horas"], f"{pre}-caduca_horas", errores))
            datos["al_caducar"] = paso["al_caducar"] or "rechazar"
        else:
            datos["correo"] = paso["correo"]
    elif tipo == "webhook":
        datos["url"] = paso["url"]
        datos["cuerpo"] = _cuerpo(paso["cuerpo"], f"{pre}-cuerpo", errores)
    elif tipo == "ia":
        for nombre in ("tarea", "instrucciones", "entrada", "variable", "modelo"):
            datos[nombre] = paso[nombre]
        if paso["max_tokens"]:
            _con(datos, "max_tokens", _entero(paso["max_tokens"], f"{pre}-max_tokens", errores))
        if paso["tarea"] == "clasificar":
            datos["opciones"] = [o.strip() for o in paso["opciones"].splitlines() if o.strip()]
        if paso["tarea"] == "extraer":
            datos["campos"] = _campos_ia(paso["campos"], f"{pre}-campos", errores)
    return datos


def _cuerpo(texto: str, nombre: str, errores: dict) -> dict:
    if not texto:
        return {}
    try:
        valor = json.loads(texto)
    except ValueError:
        valor = None
    if not isinstance(valor, dict):
        errores.setdefault(nombre, []).append('Un objeto JSON, como {"id": "{{evento.object_id}}"}.')
        return {}
    return valor


def _campos_ia(texto: str, nombre: str, errores: dict) -> dict:
    campos = {}
    for numero, linea in enumerate(texto.splitlines(), start=1):
        if not linea.strip():
            continue
        clave, _, tipo = linea.partition(":")
        campos[clave.strip()] = tipo.strip()
        if not tipo.strip():
            errores.setdefault(nombre, []).append(f"Renglón {numero}: escribe «nombre: texto», «numero» o «fecha».")
    return campos


# --- La regla entera ---------------------------------------------------------------------------------------------


@dataclass
class Estado:
    """Lo que muestra el formulario, escrito o leído de la regla."""

    nombre: str = ""
    cuenta: str = ""
    activa: bool = False
    propio: bool = False
    disparador: dict = field(default_factory=dict)
    condiciones: Lista = field(default_factory=lambda: Lista("condiciones"))
    pasos: list[dict] = field(default_factory=list)
    flujo: str = ""

    def listas(self) -> dict[str, Lista]:
        filtros = [self.disparador[f"filtro_{t}"] for t in ("evento", "fecha", "mensaje")]
        todas = {lista.pre: lista for lista in (self.condiciones, *filtros)}
        todas.update({p["lista"].pre: p["lista"] for p in self.pasos if p["tipo"] == "condicion"})
        return todas


def _disparador(tipo="evento", config=None) -> dict:
    config = config or {}
    dias = int(config.get("dias") or 0) if isinstance(config.get("dias"), int) else 0
    return {
        "tipo": tipo if tipo in TIPOS_DISPARADOR else "evento", "evento": config.get("evento", ""),
        "cron": config.get("cron", ""), "modelo": config.get("modelo", ""), "campo": config.get("campo", ""),
        "bot": str(config.get("bot") or ""), "bandeja": str(config.get("bandeja") or ""),
        "canal": str(config.get("canal") or ""),
        "dias": str(abs(dias)) if dias else "", "sentido": "antes" if dias < 0 else "despues",
        "filtro_evento": lista_de_json("filtro_evento", config.get("filtro") if tipo == "evento" else None),
        "filtro_fecha": lista_de_json("filtro_fecha", config.get("filtro") if tipo == "fecha" else None),
        "filtro_mensaje": lista_de_json("filtro_mensaje", config.get("filtro") if tipo == "mensaje" else None),
    }  # fmt: skip


def nuevo() -> Estado:
    estado = Estado(disparador=_disparador(), pasos=[paso_nuevo("accion")])
    estado.condiciones.agregar()
    return estado


def de_regla(regla) -> Estado:
    estado = Estado(
        nombre=regla.nombre, cuenta=str(regla.cuenta_id or ""), activa=regla.activa,
        propio=regla.se_dispara_con_lo_propio, disparador=_disparador(regla.disparador_tipo, regla.disparador_config),
        condiciones=lista_de_json("condiciones", regla.condiciones), pasos=[paso_de_json(p) for p in regla.pasos or []],
        flujo=regla.flujo,
    )  # fmt: skip
    if not estado.condiciones.filas and not estado.condiciones.anidado:
        estado.condiciones.agregar()
    return estado


def del_post(post, regla=None) -> Estado:
    disparador = {
        nombre: post.get(f"disparador-{nombre}", "").strip()
        for nombre in ("tipo", "evento", "cron", "modelo", "campo", "dias", "sentido", "bot", "bandeja", "canal")
    }
    if disparador["tipo"] not in TIPOS_DISPARADOR:
        disparador["tipo"] = "evento"
    disparador["filtro_evento"] = lista_del_post(post, "filtro_evento")
    disparador["filtro_fecha"] = lista_del_post(post, "filtro_fecha")
    disparador["filtro_mensaje"] = lista_del_post(post, "filtro_mensaje")
    pasos = [p for c in _claves(post.getlist("paso"), 100) if (p := paso_del_post(post, c)) is not None]
    return Estado(
        nombre=post.get("nombre", "").strip(), cuenta=post.get("cuenta", "").strip(), activa=bool(post.get("activa")),
        propio=bool(post.get("propio")), disparador=disparador, condiciones=lista_del_post(post, "condiciones"),
        pasos=pasos, flujo=regla.flujo if regla is not None else "",
    )  # fmt: skip


def aplicar(estado: Estado, op: str, post) -> bool:
    """Los botones que no guardan (agregar, quitar y mover pasos o condiciones, actualizar los campos). True si `op`
    era uno de esos: la vista vuelve a pintar el formulario sin llamar a la acción."""
    verbo, _, resto = (op or "").partition(":")
    claves = [p["clave"] for p in estado.pasos]
    if verbo == "refrescar":
        return True
    if verbo == "agregar":
        tipo = post.get("nuevo_tipo")
        if tipo in CAMPOS:
            estado.pasos.append(paso_nuevo(tipo))
        return True
    if verbo in ("subir", "bajar", "quitar") and resto in claves:
        i = claves.index(resto)
        if verbo == "quitar":
            estado.pasos.pop(i)
        else:
            j = i - 1 if verbo == "subir" else i + 1
            if 0 <= j < len(estado.pasos):
                estado.pasos[i], estado.pasos[j] = estado.pasos[j], estado.pasos[i]
        return True
    if verbo in ("fila", "quitar_fila"):
        pre, _, clave = resto.partition(":")
        lista = estado.listas().get(pre)
        if lista is not None and verbo == "fila":
            lista.agregar()
        elif lista is not None:
            lista.filas = [f for f in lista.filas if f["clave"] != clave]
        return True
    return False


def _disparador_a_json(d: dict, errores: dict) -> dict:
    tipo = d["tipo"]
    if tipo == "evento":
        datos = {"tipo": "evento", "evento": d["evento"]}
        _con(datos, "filtro", d["filtro_evento"].a_json(errores) or OMITIR)
        return datos
    if tipo == "programado":
        return {"tipo": "programado", "cron": d["cron"]}
    if tipo == "fecha":
        datos = {"tipo": "fecha", "modelo": d["modelo"], "campo": d["campo"]}
        if d["dias"]:
            dias = _entero(d["dias"], "disparador-dias", errores)
            if dias is not OMITIR:
                datos["dias"] = -abs(dias) if d["sentido"] == "antes" else abs(dias)
        _con(datos, "filtro", d["filtro_fecha"].a_json(errores) or OMITIR)
        return datos
    if tipo == "mensaje":
        datos = {"tipo": "mensaje", **({"bot": int(d["bot"])} if d["bot"].isdigit() else {})}
        if d["bandeja"].isdigit():
            datos["bandeja"] = int(d["bandeja"])
        if d["canal"]:
            datos["canal"] = d["canal"]
        _con(datos, "filtro", d["filtro_mensaje"].a_json(errores) or OMITIR)
        return datos
    return {"tipo": "webhook"}


def entrada(estado: Estado, regla=None) -> tuple[dict, dict[str, list[str]]]:
    """(datos de la acción, errores de conversión). Con errores, la vista no llama a la acción."""
    errores: dict[str, list[str]] = {}
    if regla is not None and regla.flujo:
        return {"id": regla.pk, "nombre": estado.nombre}, errores
    if not estado.cuenta.isdigit():
        errores["cuenta"] = ["Elige la cuenta de servicio con la que corre la regla."]
    datos = {
        "nombre": estado.nombre,
        "disparador": _disparador_a_json(estado.disparador, errores),
        "condiciones": estado.condiciones.a_json(errores),
        "pasos": [paso_a_json(p, errores) for p in estado.pasos],
        "cuenta_id": int(estado.cuenta) if estado.cuenta.isdigit() else None,
        "se_dispara_con_lo_propio": estado.propio,
    }
    if regla is None:
        datos["activa"] = estado.activa
        if datos["condiciones"] is None:
            del datos["condiciones"]
    else:
        datos["id"] = regla.pk
    return datos, errores


# --- Errores de la acción en los campos de la pantalla -----------------------------------------------------------

TRADUCCIONES = (
    (re.compile(r"^Field required$"), "Falta este dato."),
    (re.compile(r"^String should have at least 1 character"), "No puede ir vacío."),
    (re.compile(r"^String should have at least (\d+) characters?"), r"Escribe al menos \1 caracteres."),
    (re.compile(r"^String should have at most (\d+) characters?"), r"Máximo \1 caracteres."),
    (re.compile(r"^String should match pattern"), "El formato no es válido."),
    (re.compile(r"^Input should be a valid integer"), "Escribe un número entero."),
    (re.compile(r"^Input should be greater than or equal to (\S+)"), r"El mínimo es \1."),
    (re.compile(r"^Input should be less than or equal to (\S+)"), r"El máximo es \1."),
    (re.compile(r"^Input should be (?:'[^']*'(?:, | or )?)+$"), "Elige una de las opciones."),
    (re.compile(r"^List should have at least (\d+) items?"), r"Lleva al menos \1."),
    (re.compile(r"^List should have at most (\d+) items?"), r"Lleva a lo más \1."),
    (re.compile(r"^Extra inputs are not permitted"), "Este dato no va aquí."),
    (re.compile(r"^Value error, "), ""),
)


def traducir(mensaje: str) -> str:
    for patron, reemplazo in TRADUCCIONES:
        if patron.search(mensaje):
            return patron.sub(reemplazo, mensaje, count=1) if reemplazo == "" else patron.sub(reemplazo, mensaje)
    return mensaje


def _en_lista(resto: list[str], lista: Lista | None, defecto: str) -> str:
    if lista is None:
        return defecto
    if lista.anidado:
        return f"{lista.pre}-anidado"
    if len(resto) >= 2 and resto[1].isdigit() and int(resto[1]) < len(lista.enviadas):
        clave = lista.enviadas[int(resto[1])]
        campo = next((p for p in resto[2:] if p in ("campo", "op", "valor")), "valor")
        return f"{lista.pre}-{clave}-{campo}"
    return lista.pre


def _ubicar_loc(partes: list[str], estado: Estado) -> str:
    if not partes or not partes[0]:
        return GENERAL
    raiz = partes[0]
    if raiz in ("nombre", "cuenta_id", "se_dispara_con_lo_propio", "activa"):
        return {"cuenta_id": "cuenta", "se_dispara_con_lo_propio": "propio"}.get(raiz, raiz)
    if raiz == "condiciones":
        return _en_lista(partes[1:], estado.condiciones, "condiciones")
    if raiz == "disparador":
        resto = partes[2:] if len(partes) > 1 and partes[1] in TIPOS_DISPARADOR else partes[1:]
        if not resto:
            return "disparador-tipo"
        if resto[0] == "filtro":
            return _en_lista(resto[1:], estado.disparador.get(f"filtro_{estado.disparador['tipo']}"), "disparador")
        return f"disparador-{resto[0]}"
    if raiz == "pasos":
        if len(partes) < 2 or not partes[1].isdigit() or int(partes[1]) >= len(estado.pasos):
            return "pasos"
        paso = estado.pasos[int(partes[1])]
        resto = partes[3:] if len(partes) > 2 and partes[2] in CAMPOS else partes[2:]
        if not resto:
            return paso["pre"]
        if paso["tipo"] == "condicion" and resto[0] in ("todas", "alguna"):
            return _en_lista(resto, paso["lista"], paso["pre"])
        if resto[0] == "duracion":
            return f"{paso['pre']}-{resto[1] if len(resto) > 1 else 'dias'}"
        if resto[0] in CAMPOS[paso["tipo"]] or resto[0] in ("usuarios", "correo"):
            return f"{paso['pre']}-{resto[0]}"
        return paso["pre"]
    return GENERAL


def resumen(errores: dict[str, list[str]], estado: Estado) -> list[tuple[str, str]]:
    """(nombre, texto con su sección) por error, en el orden de la pantalla, para el aviso de arriba."""
    pasos = {p["pre"]: (i, p["etiqueta"]) for i, p in enumerate(estado.pasos, start=1)}
    filas = []
    for nombre, mensajes in errores.items():
        seccion = {"nombre": "Nombre", "cuenta": "Cuenta de servicio", "pasos": "Pasos"}.get(nombre, "")
        partes = nombre.split("-")
        if len(partes) > 1 and "-".join(partes[:2]) in pasos:
            numero, etiqueta = pasos["-".join(partes[:2])]
            seccion = f"Paso {numero} ({etiqueta.lower()})"
        elif nombre.startswith(("disparador", "filtro_")):
            seccion = "Disparador"
        elif nombre.startswith("condiciones"):
            seccion = "Condiciones"
        filas.extend((nombre, f"{seccion}: {m}" if seccion else m) for m in mensajes)
    return filas


PASO_N = re.compile(r"^Paso (\d+): ")


def ubicar(error, estado: Estado) -> dict[str, list[str]]:
    """Los errores de un ErrorDeAccion por nombre de campo de la pantalla; lo que no es de un campo, en «__all__».
    De un grupo `Condicion | Grupo` pydantic reporta las dos ramas: la del grupo sobra, la pantalla no anida."""
    errores: dict[str, list[str]] = {}
    for listas in estado.listas().values():
        if not listas.enviadas:
            listas.a_json({})  # para saber qué fila es cada índice del JSON
    for e in getattr(error, "errores", None) or []:
        campo, mensaje = str(e.get("campo") or ""), traducir(str(e.get("mensaje") or ""))
        partes = campo.split(".") if campo else []
        if "Grupo" in partes and not any(lista.anidado for lista in estado.listas().values()):
            continue
        partes = [p for p in partes if p not in ("Condicion", "Grupo")]
        nombre = _ubicar_loc(partes, estado)
        numero = PASO_N.match(mensaje)
        if campo == "pasos" and numero and 0 < int(numero.group(1)) <= len(estado.pasos):
            nombre, mensaje = estado.pasos[int(numero.group(1)) - 1]["pre"], mensaje[numero.end() :]
        elif campo == "disparador" and estado.disparador["tipo"] == "fecha":
            nombre = "disparador-modelo"
        errores.setdefault(nombre, [])
        if mensaje not in errores[nombre]:
            errores[nombre].append(mensaje)
    if not errores:
        errores[GENERAL] = [getattr(error, "mensaje", str(error))]
    return errores
