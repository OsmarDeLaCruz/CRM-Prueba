"""Importación de los datos de la base anterior (Supabase) al esquema de ahora.

Lee los `.jsonl` del respaldo (`Supa_respaldo/datos/`), así que no necesita red ni toca Supabase. Va por bloques
(`bloque1.py`…); cada uno es idempotente: lo que ya llegó (`EquivalenciaSupabase`) se salta, no se pisa, porque
desde el corte lo vivo es esta base. Detalle de cada bloque en su módulo.
"""
