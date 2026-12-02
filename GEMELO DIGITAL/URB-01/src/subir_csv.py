import csv
import os
import re
import sys
from pathlib import Path
from dotenv import load_dotenv, find_dotenv
import psycopg2
from psycopg2 import sql

load_dotenv(find_dotenv(), override=True)
CARPETA_DATOS = Path(__file__).parent / "datasets"

# Orden de carga respetando llaves foráneas (prediccion depende de modelo_riesgo)
LOTE_BASE = [
    ("modelo_riesgo", "modelo_riesgo_rows.csv"),
    ("clima_diario",  "clima_diario_rows.csv"),
    ("feriado",       "feriado_rows.csv"),
    ("prediccion",    "prediccion_rows.csv"),
]

CARGAR_STAGING_VISTAS = False
LOTE_STAGING = [
    ("stg_v_panel_semanal_zona", "v_panel_semanal_zona_rows.csv"),
    ("stg_v_prediccion_zona",    "v_prediccion_zona_rows.csv"),
]


def _inferir_tipo_pg(valores: list[str]) -> str:
    """Infiere el tipo de dato PostgreSQL más adecuado a partir de los valores del CSV."""
    no_vacios = [v.strip() for v in valores if v is not None and v.strip() != ""]
    if not no_vacios:
        return "TEXT"
    if all(v.lower() in ("true", "false", "t", "f") for v in no_vacios):
        return "BOOLEAN"
    if all(re.fullmatch(r"-?\d+", v) for v in no_vacios):
        max_abs = max(abs(int(v)) for v in no_vacios)
        return "INTEGER" if max_abs < 2_000_000_000 else "BIGINT"
    if all(re.fullmatch(r"-?\d+(\.\d+)?([eE][+-]?\d+)?", v) for v in no_vacios):
        return "DOUBLE PRECISION"
    if all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) for v in no_vacios):
        return "DATE"
    if all(re.fullmatch(r"\d{2}:\d{2}(:\d{2})?", v) for v in no_vacios):
        return "TIME"
    return "TEXT"


def _tabla_existe(cur, nombre_tabla: str) -> bool:
    cur.execute(
        """
        SELECT EXISTS (
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = current_schema()
              AND table_name = %s
        );
        """,
        (nombre_tabla,),
    )
    return bool(cur.fetchone()[0])


def _crear_tabla_desde_csv(
    cur,
    nombre_tabla: str,
    columnas: list[str],
    filas_datos: list[list[str]],
    pk: list[str] | None = None,
) -> None:
    """Crea la tabla en PostgreSQL/Supabase infiriendo tipos y habilitando lectura en API."""
    definiciones = []
    for idx, col in enumerate(columnas):
        valores_col = [fila[idx] for fila in filas_datos if idx < len(fila)]
        tipo_pg = _inferir_tipo_pg(valores_col)
        definiciones.append(sql.SQL("{} {}").format(sql.Identifier(col), sql.SQL(tipo_pg)))

    if pk:
        faltantes = [c for c in pk if c not in columnas]
        if faltantes:
            raise ValueError(f"Columnas de PK no encontradas en el CSV: {faltantes}")
        pk_ident = sql.SQL(", ").join(map(sql.Identifier, pk))
        definiciones.append(sql.SQL("PRIMARY KEY ({})").format(pk_ident))

    tabla_id = sql.Identifier(nombre_tabla)
    cur.execute(sql.SQL("CREATE TABLE IF NOT EXISTS {} ({});").format(tabla_id, sql.SQL(", ").join(definiciones)))
    cur.execute(sql.SQL("GRANT SELECT ON TABLE {} TO anon, authenticated;").format(tabla_id))
    cur.execute(sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY;").format(tabla_id))
    cur.execute(sql.SQL('DROP POLICY IF EXISTS "Lectura publica" ON {};').format(tabla_id))
    cur.execute(sql.SQL('CREATE POLICY "Lectura publica" ON {} FOR SELECT USING (true);').format(tabla_id))


def obtener_pk(cur, nombre_tabla: str) -> list[str]:
    cur.execute(
        """
        SELECT kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
        WHERE tc.constraint_type = 'PRIMARY KEY'
          AND tc.table_schema = current_schema()
          AND tc.table_name = %s
        ORDER BY kcu.ordinal_position;
        """,
        (nombre_tabla,),
    )
    return [fila[0] for fila in cur.fetchall()]


def tiene_identity_always(cur, nombre_tabla: str) -> bool:
    cur.execute(
        """
        SELECT EXISTS (
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = %s
              AND identity_generation = 'ALWAYS'
        );
        """,
        (nombre_tabla,),
    )
    return bool(cur.fetchone()[0])


def sincronizar_secuencia(cur, nombre_tabla: str, pk_cols: list[str]) -> None:
    if len(pk_cols) != 1:
        return
    pk = pk_cols[0]
    cur.execute("SELECT pg_get_serial_sequence(%s, %s);", (nombre_tabla, pk))
    seq = cur.fetchone()[0]
    if seq:
        cur.execute(
            sql.SQL("SELECT setval(%s, COALESCE((SELECT MAX({}) FROM {}), 1));").format(
                sql.Identifier(pk),
                sql.Identifier(nombre_tabla),
            ),
            (seq,),
        )


def cargar_csv_upsert(
    cur,
    nombre_tabla: str,
    ruta_csv: Path,
    pk: list[str] | None = None,
    crear_si_no_existe: bool = True,
) -> int:
    if not ruta_csv.exists():
        raise FileNotFoundError(f"No se encontró el archivo: {ruta_csv}")

    with ruta_csv.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        columnas = [c.strip().lstrip("\ufeff") for c in next(reader)]

        if not _tabla_existe(cur, nombre_tabla):
            if not crear_si_no_existe:
                raise ValueError(f"La tabla '{nombre_tabla}' no existe en la base de datos.")
            filas_datos = list(reader)
            _crear_tabla_desde_csv(cur, nombre_tabla, columnas, filas_datos, pk=pk)
            print(f"[INFO] Tabla '{nombre_tabla}' creada automáticamente ({len(columnas)} columnas).")

        f.seek(0)
        tabla_id = sql.Identifier(nombre_tabla)
        cols_id = sql.SQL(", ").join(map(sql.Identifier, columnas))

        cur.execute("DROP TABLE IF EXISTS pg_temp.tmp_carga;")
        cur.execute(
            sql.SQL(
                "CREATE TEMP TABLE tmp_carga ON COMMIT DROP AS SELECT {} FROM {} WITH NO DATA;"
            ).format(cols_id, tabla_id)
        )

        copy_sql = sql.SQL(
            "COPY tmp_carga ({}) FROM STDIN WITH (FORMAT csv, HEADER true, NULL '', ENCODING 'UTF8')"
        ).format(cols_id)
        cur.copy_expert(copy_sql.as_string(cur), f)

    pk_cols = obtener_pk(cur, nombre_tabla)
    overriding = sql.SQL("OVERRIDING SYSTEM VALUE ") if tiene_identity_always(cur, nombre_tabla) else sql.SQL("")

    if pk_cols:
        pk_id = sql.SQL(", ").join(map(sql.Identifier, pk_cols))
        update_cols = [c for c in columnas if c not in pk_cols]

        if update_cols:
            set_clause = sql.SQL(", ").join(
                sql.SQL("{} = EXCLUDED.{}").format(sql.Identifier(c), sql.Identifier(c))
                for c in update_cols
            )
            conflict_sql = sql.SQL("ON CONFLICT ({}) DO UPDATE SET {}").format(pk_id, set_clause)
        else:
            conflict_sql = sql.SQL("ON CONFLICT ({}) DO NOTHING").format(pk_id)
    else:
        conflict_sql = sql.SQL("")

    upsert_sql = sql.SQL("INSERT INTO {} ({}) {}SELECT {} FROM tmp_carga {};").format(
        tabla_id, cols_id, overriding, cols_id, conflict_sql
    )
    cur.execute(upsert_sql)
    filas = cur.rowcount

    sincronizar_secuencia(cur, nombre_tabla, pk_cols)
    cur.execute("DROP TABLE IF EXISTS pg_temp.tmp_carga;")
    cur.execute("NOTIFY pgrst, 'reload schema';")

    print(f"[OK] {nombre_tabla} <- {ruta_csv.name} ({filas} filas procesadas)")
    return filas


def subir_csv(
    nombre_tabla: str,
    ruta_archivo: str | Path,
    pk: list[str] | None = None,
    crear_si_no_existe: bool = True,
    database_url: str | None = None,
) -> int:
    """Función genérica para importar cualquier CSV desde otros scripts o notebooks."""
    db_url = database_url or os.getenv("DATABASE_URL")
    if not db_url:
        raise RuntimeError("Falta definir DATABASE_URL en el archivo .env o como parámetro.")

    with psycopg2.connect(db_url) as conn:
        with conn.cursor() as cur:
            return cargar_csv_upsert(
                cur,
                nombre_tabla=nombre_tabla,
                ruta_csv=Path(ruta_archivo),
                pk=pk,
                crear_si_no_existe=crear_si_no_existe,
            )


def ejecutar_lote(crear_tablas: bool = False) -> None:
    db_url = os.getenv("DATABASE_URL")
    if not db_url:
        sys.exit("Error: falta definir DATABASE_URL en el archivo .env")

    lote = LOTE_BASE + (LOTE_STAGING if CARGAR_STAGING_VISTAS else [])
    with psycopg2.connect(db_url) as conn:
        with conn.cursor() as cur:
            ruta_sql = CARPETA_DATOS / "carga_postgresql_supabase.sql"
            if (crear_tablas or CARGAR_STAGING_VISTAS) and ruta_sql.exists():
                cur.execute(ruta_sql.read_text(encoding="utf-8"))
                print(f"[OK] Esquema verificado con {ruta_sql.name}")

            for tabla, archivo in lote:
                cargar_csv_upsert(cur, tabla, CARPETA_DATOS / archivo, crear_si_no_existe=False)

    print("Carga por lote completada correctamente.")


if __name__ == "__main__":
    if len(sys.argv) >= 3:
        pk_cli = sys.argv[3].split(",") if len(sys.argv) == 4 else None
        subir_csv(sys.argv[1], sys.argv[2], pk=pk_cli)
    else:
        ejecutar_lote(crear_tablas=False)