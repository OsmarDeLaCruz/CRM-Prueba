"""Cuántos segmentos cobra un SMS: GSM-7 cabe 160 en uno y 153 por parte si se parte; UCS-2 (cualquier carácter fuera
de GSM, un emoji por ejemplo), 70 y 67."""

import math

GSM = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
GSM_EXTENDIDO = set("^{}\\[~]|€")


def contar(texto: str) -> dict:
    """{"codificacion": "gsm7" | "ucs2", "unidades": int, "segmentos": int}; texto vacío, 0 segmentos."""
    if not texto:
        return {"codificacion": "gsm7", "unidades": 0, "segmentos": 0}
    if all(c in GSM or c in GSM_EXTENDIDO for c in texto):
        unidades = sum(2 if c in GSM_EXTENDIDO else 1 for c in texto)
        solo, parte, codificacion = 160, 153, "gsm7"
    else:
        unidades = len(texto.encode("utf-16-le")) // 2
        solo, parte, codificacion = 70, 67, "ucs2"
    segmentos = 1 if unidades <= solo else math.ceil(unidades / parte)
    return {"codificacion": codificacion, "unidades": unidades, "segmentos": segmentos}
