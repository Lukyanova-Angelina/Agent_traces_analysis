#!/usr/bin/env python3
"""Recovery-попытка битого part через duckdb (read-only). Ничего не перезаписывает."""
import pathlib

src = "thoughts_v2_parts_corrupt/part_20261214_230439.parquet"
print("file size:", pathlib.Path(src).stat().st_size)

try:
    import duckdb
    con = duckdb.connect()
    n = con.execute(
        f"SELECT count(*) FROM read_parquet('{src}')"
    ).fetchone()
    print("duckdb count:", n)
except Exception as e:
    print("duckdb FAIL:", type(e).__name__, str(e)[:400])

# raw footer probe: parquet files end with magic 'PAR1'
tail = pathlib.Path(src).read_bytes()[-16:]
print("last 16 bytes:", tail)
print("has trailing PAR1 magic:", tail[-4:] == b"PAR1")
