"""Alcance del agente: qué puede ver y qué puede mover cualquier vía que no sea la pantalla de una persona.

    DJANGOM = {
        "ACCIONES_AGENTES": {
            "ver": ["*"],                              # acciones de lectura permitidas (patrones fnmatch)
            "mover": ["contactos.*", "ventas.*"],      # acciones que escriben
            "efectos": ["lee", "escribe"],             # efectos admitidos; sin la llave, todos
            "negar": ["pagos.revertir*"],              # gana siempre sobre ver y mover
            "confirmar": ["pagos.*"],                  # una persona aprueba cada llamada (Confirmacion)
            "topes": {                                 # por patrón; cada llave es opcional
                "pagos.*": {"monto_operacion": "5000", "monto_dia": "20000", "operaciones_dia": 30,
                            "por_minuto": 10},
            },
            "contaminado": {"mover": ["bandeja.*"], "confirmar": ["exportar.*"]},  # además, con texto de terceros
            "por_via": {"automatizacion": {"mover": ["actividades.*"]}},  # reemplaza llaves para esa vía
        },
    }

Sin `ACCIONES_AGENTES` el alcance queda abierto: es el modo de construcción y `verificar_produccion` lo marca como
falla. Con el ajuste puesto, lo que no aparece en `ver` o `mover` queda negado. El alcance nunca amplía el rol: un
agente actúa como su usuario y además pasa por aquí.

Sin `confirmar` ni `topes` no hay confirmaciones ni topes: el núcleo no trae límites de fábrica (decisión del usuario,
docs/plataforma.md). Los topes de monto solo aplican a acciones de efecto `dinero`, que declaran su monto con
`@accion(monto=...)`; ver `compuertas`.

Un alcance propio (el de un token, `contexto.usar(alcance=...)`) tiene el mismo formato y se intersecta con este: se
niega lo que niegue cualquiera, y las confirmaciones y los topes de los dos se suman. Como en el global, lo que no
aparece en `ver` o `mover` queda negado, así que un alcance propio los lleva explícitos (`validar_propio`).

`contaminado` es un sub-alcance con las mismas llaves (sin `por_via` ni `contaminado`) que se aplica además del suyo
cuando el contexto trae texto de terceros (`contexto.actual().contaminado`: un mensaje de la bandeja, un PDF). Se
intersecta como un alcance propio: `ver`, `mover` y `efectos` solo recortan (una llave ausente no recorta nada),
`negar` y `confirmar` se suman, y cada tope se cumple aparte, así que manda el más estricto. Puede ir en el global, en
cada `por_via` (reemplaza al general, como las demás llaves) y en un alcance propio. Sirve para dejar que un agente
responda en la misma conversación y pedir confirmación para exportar o mover dinero.
"""

from decimal import Decimal, InvalidOperation
from fnmatch import fnmatchcase

from django.core.exceptions import ImproperlyConfigured

from djangom.conf import ajuste
from djangom.contexto import VIAS, Contexto

from .registro import Accion, Efecto

LLAVES = {"ver", "mover", "efectos", "negar", "confirmar", "topes", "por_via", "contaminado"}
ANIDADAS = {"por_via", "contaminado"}  # no van dentro de un sub-alcance de contaminado
LISTAS = ("ver", "mover", "negar", "efectos", "confirmar")
TOPES_MONTO = ("monto_operacion", "monto_dia")
TOPES_CUENTA = ("operaciones_dia", "por_minuto")


def configuracion() -> dict | None:
    cfg = ajuste("ACCIONES_AGENTES", None)
    if cfg is None:
        return None
    validar(cfg, "ACCIONES_AGENTES")
    return cfg


def validar(cfg, donde: str) -> None:
    """Lanza ImproperlyConfigured si `cfg` no es un alcance válido (el global o uno propio, con su `por_via`)."""
    _validar(cfg, donde)
    for via, propia in cfg.get("por_via", {}).items():
        if via not in VIAS or via == "web":
            raise ImproperlyConfigured(f"{donde}['por_via']: vía inválida {via!r}.")
        _validar(propia, f"{donde}['por_via'][{via!r}]", LLAVES - {"por_via"})


def validar_propio(cfg, donde: str) -> None:
    """Como `validar`, y además exige `ver` y `mover`: en un alcance propio, como en el global, lo que no aparece ahí
    queda negado, así que `{"negar": [...]}` solo negaría todo en silencio. Una lista vacía es «nada» a propósito.
    (El sub-alcance `contaminado` es otra cosa: ahí una llave ausente no recorta.)"""
    validar(cfg, donde)
    faltan = [llave for llave in ("ver", "mover") if llave not in cfg]
    if faltan:
        raise ImproperlyConfigured(
            f"{donde}: un alcance propio lleva explícitas las llaves {' y '.join(map(repr, faltan))} (lista "
            "vacía si no va nada): sin la llave se negaría todo lo de ese lado."
        )


def _validar(cfg, donde: str, permitidas: set[str] = LLAVES) -> None:
    if not isinstance(cfg, dict):
        raise ImproperlyConfigured(f"{donde} debe ser un diccionario.")
    sobran = set(cfg) - permitidas
    if sobran:
        raise ImproperlyConfigured(f"{donde}: llaves desconocidas {sorted(sobran)}.")
    if not isinstance(cfg.get("por_via", {}), dict):
        raise ImproperlyConfigured(f"{donde}['por_via'] debe ser un diccionario.")
    if "contaminado" in cfg:
        _validar(cfg["contaminado"], f"{donde}['contaminado']", LLAVES - ANIDADAS)
    for llave in LISTAS:
        valor = cfg.get(llave, [])
        if not isinstance(valor, list | tuple) or not all(isinstance(p, str) for p in valor):
            raise ImproperlyConfigured(f"{donde}[{llave!r}] debe ser una lista de textos.")
    invalidos = set(cfg.get("efectos", [])) - {e.value for e in Efecto}
    if invalidos:
        raise ImproperlyConfigured(f"{donde}['efectos']: efectos desconocidos {sorted(invalidos)}.")
    topes = cfg.get("topes", {})
    if not isinstance(topes, dict):
        raise ImproperlyConfigured(f"{donde}['topes'] debe ser un diccionario {{patrón: {{tope: valor}}}}.")
    for patron, tope in topes.items():
        _validar_tope(patron, tope, f"{donde}['topes'][{patron!r}]")


def _validar_tope(patron, tope, donde: str) -> None:
    if not isinstance(patron, str) or not isinstance(tope, dict) or not tope:
        raise ImproperlyConfigured(f"{donde}: cada tope es {{patrón: {{tope: valor}}}} con al menos un tope.")
    sobran = set(tope) - set(TOPES_MONTO) - set(TOPES_CUENTA)
    if sobran:
        raise ImproperlyConfigured(f"{donde}: topes desconocidos {sorted(sobran)}.")
    for llave in TOPES_MONTO:
        if llave in tope and monto_de(tope[llave]) is None:
            raise ImproperlyConfigured(f'{donde}[{llave!r}] debe ser un monto positivo, como "5000".')
    for llave in TOPES_CUENTA:
        valor = tope.get(llave, 1)
        if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
            raise ImproperlyConfigured(f"{donde}[{llave!r}] debe ser un entero de 1 en adelante.")


def monto_de(valor) -> Decimal | None:
    """Un monto positivo como Decimal, o None. Un float pasa por su texto para no arrastrar 0.1 + 0.2."""
    if isinstance(valor, bool) or not isinstance(valor, int | float | str | Decimal):
        return None
    try:
        monto = Decimal(str(valor))
    except InvalidOperation:
        return None
    return monto if monto.is_finite() and monto > 0 else None


def abierto() -> bool:
    return configuracion() is None


def reglas(cfg: dict, via: str) -> dict:
    """Las llaves que rigen en esa vía: las de `por_via` reemplazan a las generales."""
    return {**cfg, **cfg.get("por_via", {}).get(via, {})}


CONTAMINADO = "_contaminado"  # marca interna de las reglas que vienen del sub-alcance, para el motivo


def _de_contaminado(sub: dict) -> dict:
    """El sub-alcance de `contaminado` como reglas que se cumplen aparte: sin `ver` o `mover`, no recorta."""
    return {"ver": ["*"], "mover": ["*"], **sub, CONTAMINADO: True}


def vigentes(ctx: Contexto) -> list[tuple[str, dict]]:
    """[(origen, reglas)] que aplican a la operación: "global" (si está puesto) y "propio" por cada alcance propio,
    cada uno seguido de su sub-alcance `contaminado` si el contexto lo está. Vacío en la pantalla de una persona."""
    if not ctx.es_agente:
        return []
    cfg = configuracion()
    fuentes = ([] if cfg is None else [("global", cfg)]) + [("propio", propio) for propio in ctx.alcances]
    todas = []
    for origen, fuente in fuentes:
        reglas_via = reglas(fuente, ctx.via)
        todas.append((origen, reglas_via))
        if ctx.contaminado and "contaminado" in reglas_via:
            todas.append((origen, _de_contaminado(reglas_via["contaminado"])))
    return todas


def _motivo(definicion: Accion, reglas_via: dict, via: str, propio: bool) -> str:
    motivo = _motivo_sin_marca(definicion, reglas_via, via, propio)
    if motivo and reglas_via.get(CONTAMINADO):
        return f"{motivo[:-1]} con texto de terceros en la conversación (contexto contaminado)."
    return motivo


def _motivo_sin_marca(definicion: Accion, reglas_via: dict, via: str, propio: bool) -> str:
    nombre = definicion.nombre
    if any(fnmatchcase(nombre, p) for p in reglas_via.get("negar", [])):
        return f"{nombre} está negada {'para este token' if propio else 'para agentes en este CRM'}."
    if "efectos" in reglas_via and definicion.efecto.value not in reglas_via["efectos"]:
        quien = "Este token no puede" if propio else "Los agentes de este CRM no pueden"
        return f"{quien} ejecutar acciones de efecto {definicion.efecto.value!r}."
    lista = reglas_via.get("ver", []) if definicion.lee else reglas_via.get("mover", [])
    if not any(fnmatchcase(nombre, p) for p in lista):
        verbo = "ver" if definicion.lee else "mover"
        quien = "este token puede" if propio else "los agentes pueden"
        return f"{nombre} no está en lo que {quien} {verbo} por {via!r}."
    return ""


def motivo_de_negacion(definicion: Accion, ctx: Contexto) -> str:
    """Vacío si la acción se permite; si no, por qué. La pantalla de una persona no pasa por el alcance. Con alcances
    propios en el contexto, la acción tiene que pasar el global y cada uno de ellos. Una acción `solo_personas` se
    niega a toda vía de agente, con el alcance abierto o cerrado."""
    if ctx.es_agente and definicion.solo_personas:
        return definicion.solo_personas
    for origen, reglas_via in vigentes(ctx):
        motivo = _motivo(definicion, reglas_via, ctx.via, propio=origen == "propio")
        if motivo:
            return motivo
    return ""


def exige_confirmacion(definicion: Accion, ctx: Contexto) -> bool:
    return any(
        any(fnmatchcase(definicion.nombre, p) for p in reglas_via.get("confirmar", []))
        for _, reglas_via in vigentes(ctx)
    )


def topes_de(definicion: Accion, ctx: Contexto) -> list[tuple[str, str, dict]]:
    """[(origen, patrón, tope)] de cada tope que alcanza a la acción; cada uno se cumple por separado."""
    return [
        (origen, patron, tope)
        for origen, reglas_via in vigentes(ctx)
        for patron, tope in reglas_via.get("topes", {}).items()
        if fnmatchcase(definicion.nombre, patron)
    ]


def mas_amplio(propio: dict) -> list[str]:
    """Lo que un alcance propio pide de más frente al global, para el aviso de verificar_produccion. No da permisos,
    porque se intersecta, pero suele ser un token mal pensado. Con el global abierto, nada es más amplio.

    shortcut: compara patrón contra patrón con fnmatch ("ventas.*" cubre "ventas.enviar", no al revés); dos patrones
    que se traslapan sin contenerse se reportan como más amplios. Mejorarlo si el aviso da falsos positivos."""
    cfg = configuracion()
    if cfg is None:
        return []
    hallazgos = []
    for via in ["", *sorted(set(cfg.get("por_via", {})) | set(propio.get("por_via", {})))]:
        g = reglas(cfg, via) if via else cfg
        p = reglas(propio, via) if via else propio
        sufijo = f" por {via!r}" if via else ""
        for llave in ("ver", "mover"):
            sobran = [x for x in p.get(llave, []) if not any(fnmatchcase(x, patron) for patron in g.get(llave, []))]
            if sobran:
                hallazgos.append(f"{llave}{sufijo}: {', '.join(sobran)}")
        if "efectos" in g:
            pedidos = set(p.get("efectos", [e.value for e in Efecto]))
            if pedidos - set(g["efectos"]):
                hallazgos.append(f"efectos{sufijo}: {', '.join(sorted(pedidos - set(g['efectos'])))}")
    return hallazgos
