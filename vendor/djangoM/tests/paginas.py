"""Ayuda de las pruebas de paginación de las acciones de lista."""

from djangom import acciones


def recorrer(caso, nombre, usuario, datos, llave, limite=1, total="total"):
    """Pide página por página con `limite` y revisa el contrato: la 2 trae lo que sigue y `siguiente` es None en la
    última. Devuelve las filas juntas, para compararlas con la lista pedida de una vez."""
    todas = acciones.ejecutar(nombre, usuario, {**datos, "limite": 200}, via="mcp").salida
    caso.assertGreater(todas[total], limite, "la prueba necesita más filas que una página")
    juntas, pagina = [], 1
    while True:
        salida = acciones.ejecutar(nombre, usuario, {**datos, "limite": limite, "pagina": pagina}, via="mcp").salida
        caso.assertEqual((salida["pagina"], salida[total]), (pagina, todas[total]))
        caso.assertLessEqual(len(salida[llave]), limite)
        juntas += salida[llave]
        if salida["siguiente"] is None:
            break
        caso.assertEqual(salida["siguiente"], pagina + 1)
        caso.assertEqual(salida["ocultas"], todas[total] - len(juntas))
        pagina += 1
    caso.assertEqual(juntas, todas[llave])
    return juntas
