import json
from pathlib import Path
import pandas as pd
from psycopg2.extras import execute_values
from core.db import get_conn

# Diccionario de sinónimos: detecta automáticamente columnas sin importar el nombre exacto
SINONIMOS = {
    "id_unidad": ["id_tramo", "id_arista", "tramo", "codigo", "id_siniestro", "id"],
    "nombre": ["nombre_via", "referencia", "nombre", "via", "calle"],
    "lat": ["latitud", "lat", "latitud_inicio", "lat_media", "y"],
    "lon": ["longitud", "lon", "lng", "longitud_inicio", "lon_media", "x"],
    "geometry": ["geometry", "geom", "wkt", "geometria"],
    "longitud_m": ["longitud_tramo_m", "longitud_m", "longitud", "length"],
    "fecha": ["fecha", "fecha_evento", "date"],
    "hora": ["hora", "hora_evento", "time"],
    "fallecidos": ["fallecidos", "muertos", "victimas_fatales"],
    "lesionados": ["lesionados", "heridos"],
    "tipo_evento": ["tipo_siniestro", "tipo_evento", "clase"],
    "sector": ["sector_principal", "parroquia", "sector", "sec"],
    # Variables candidatas para indicadores H, E, V (se omiten si no existen en el archivo)
    "velocidad_kmh": ["velocidad_media_kmh", "velocidad", "speed"],
    "flujo_vehicular": ["flujo_vehicular_diario", "vehiculos", "tpda"],
    "flujo_peatonal": ["flujo_peatonal_diario", "peatones"],
    "indice_exp_veh": ["indice_exposicion_vehicular"],
    "indice_exp_peat": ["indice_exposicion_peatonal"],
    "poblacion_expuesta": ["poblacion_expuesta", "poblacion_expuesta_estimada"],
    "vulnerables": ["vulnerables"],
    "pct_vulnerabilidad": ["porcentaje_vulnerabilidad"],
}

# Mapeo de variable detectada -> (Dimensión, Código Indicador, Unidad, Nombre)
REGLAS_INDICADORES = {
    "velocidad_kmh": ("H", "H_VELOCIDAD_MEDIA", "km/h", "Velocidad media (km/h)"),
    "flujo_vehicular": ("E", "E_FLUJO_VEHICULAR", "veh/dia", "Flujo vehicular diario"),
    "flujo_peatonal": ("E", "E_FLUJO_PEATONAL", "pax/dia", "Flujo peatonal diario"),
    "indice_exp_veh": ("E", "E_INDICE_EXP_VEH", "idx", "Índice exposición vehicular"),
    "indice_exp_peat": ("E", "E_INDICE_EXP_PEAT", "idx", "Índice exposición peatonal"),
    "poblacion_expuesta": ("E", "E_POBLACION_EXPUESTA", "hab", "Población expuesta"),
    "vulnerables": ("V", "V_VULNERABLES", "hab", "Población vulnerable"),
    "pct_vulnerabilidad": ("V", "V_PCT_VULNERABILIDAD", "%", "Porcentaje vulnerabilidad"),
}


def detectar_columnas(df: pd.DataFrame) -> tuple[dict[str, str], list[str]]:
    """Mapea columnas reales del DataFrame y lista variables ausentes sin lanzar error."""
    cols_lower = {c.strip().lower().replace("ñ", "n"): c for c in df.columns}
    detectadas = {}
    omitidas = []
    for clave_canonica, candidatos in SINONIMOS.items():
        encontrada = next((cols_lower[cand] for cand in candidatos if cand in cols_lower), None)
        if encontrada:
            detectadas[clave_canonica] = encontrada
        else:
            omitidas.append(clave_canonica)
    return detectadas, omitidas


def ingestar_dataset_adaptativo(
    id_area: int,
    ruta_archivo: str | Path,
    nombre_fuente: str = "Carga Adaptativa SDK",
    tipo_fuente: str = "registro",
) -> dict:
    """Lee CSV/XLSX/GeoJSON, inserta geometrías (L0/L1/L2), eventos y mediciones disponibles."""
    ruta = Path(ruta_archivo)
    if not ruta.exists():
        raise FileNotFoundError(f"Archivo no encontrado: {ruta}")

    ext = ruta.suffix.lower()
    if ext == ".csv":
        df = pd.read_csv(ruta, encoding="utf-8-sig")
    elif ext in (".xlsx", ".xls"):
        df = pd.read_excel(ruta)
    elif ext in (".geojson", ".json") or not ext:
        data = json.loads(ruta.read_text(encoding="utf-8"))
        filas = []
        for feat in data.get("features", []):
            row = dict(feat.get("properties", {}))
            row["geometry"] = json.dumps(feat.get("geometry"))
            filas.append(row)
        df = pd.DataFrame(filas)
    else:
        raise ValueError(f"Formato no soportado: {ext}")

    df.columns = [c.strip().lstrip("\ufeff") for c in df.columns]
    mapa, omitidas = detectar_columnas(df)

    fecha_defecto = pd.Timestamp.now().strftime("%Y-%m-%d")
    if "fecha" in mapa:
        fechas_validas = pd.to_datetime(df[mapa["fecha"]], errors="coerce").dropna()
        if not fechas_validas.empty:
            fecha_defecto = fechas_validas.max().strftime("%Y-%m-%d")

    with get_conn() as (_, cur):
        cur.execute(
            """
            INSERT INTO public.fuente_carga (id_tipo_fuente, nombre, tipo, institucion, url, calidad_dato)
            SELECT id_tipo_fuente, %s, %s, 'RISKTWIN Adaptativo', 'local://dataset', 'alta'
            FROM public.tipo_fuente WHERE nombre = %s
            ON CONFLICT (nombre) DO UPDATE SET calidad_dato = EXCLUDED.calidad_dato
            RETURNING id_fuente;
            """,
            (nombre_fuente, tipo_fuente, tipo_fuente),
        )
        id_fuente = cur.fetchone()[0]

        # 1. Insertar unidades espaciales según variables disponibles (L1 tramo, L2 sector o L0 punto)
        es_poligono = "geometry" in mapa and df[mapa["geometry"]].astype(str).str.contains("Polygon", case=False).any()
        es_linea = "geometry" in mapa and df[mapa["geometry"]].astype(str).str.contains("LINESTRING", case=False).any()
        nivel = "L2" if es_poligono else ("L1" if (es_linea or "longitud_m" in mapa) else "L0")
        tipo_u = "sector_censal" if nivel == "L2" else ("tramo" if nivel == "L1" else "punto")

        col_id = mapa.get("id_unidad") or mapa.get("sector")
        unidades_rows = []
        for idx, row in df.iterrows():
            cod = str(row[col_id]).strip() if col_id and pd.notna(row[col_id]) else f"U_{idx+1}"
            nom = str(row[mapa["nombre"]])[:240] if "nombre" in mapa and pd.notna(row[mapa["nombre"]]) else f"{tipo_u}_{cod}"
            long_m = float(row[mapa["longitud_m"]]) if "longitud_m" in mapa and pd.notna(row[mapa["longitud_m"]]) else 0.0

            geom_raw = str(row[mapa["geometry"]]) if "geometry" in mapa and pd.notna(row[mapa["geometry"]]) else None
            lat = float(row[mapa["lat"]]) if "lat" in mapa and pd.notna(row[mapa["lat"]]) else None
            lon = float(row[mapa["lon"]]) if "lon" in mapa and pd.notna(row[mapa["lon"]]) else None
            unidades_rows.append((id_area, cod, nom, tipo_u, nivel, geom_raw, lon, lat, long_m))

        # Deduplicar por código
        vistos = {}
        for u in unidades_rows:
            vistos[u[1]] = u
        unidades_unicas = list(vistos.values())

        for id_a, cod, nom, t_u, niv, g_raw, lon, lat, l_m in unidades_unicas:
            if g_raw and g_raw.startswith("{"):
                geom_sql = "ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)"
                params = (id_a, cod, nom, t_u, niv, g_raw, l_m)
            elif g_raw and "(" in g_raw:
                geom_sql = "ST_SetSRID(ST_GeomFromText(%s), 4326)"
                params = (id_a, cod, nom, t_u, niv, g_raw, l_m)
            elif lon is not None and lat is not None:
                geom_sql = "ST_SetSRID(ST_MakePoint(%s, %s), 4326)"
                params = (id_a, cod, nom, t_u, niv, lon, lat, l_m)
            else:
                geom_sql = "NULL"
                params = (id_a, cod, nom, t_u, niv, l_m)

            cur.execute(
                f"""
                INSERT INTO public.unidad_espacial (id_area, codigo, nombre, tipo, nivel, geom, longitud_m)
                VALUES (%s, %s, %s, %s, %s, {geom_sql}, %s)
                ON CONFLICT (id_area, nivel, tipo, codigo) DO UPDATE SET
                    geom = COALESCE(EXCLUDED.geom, public.unidad_espacial.geom),
                    longitud_m = GREATEST(EXCLUDED.longitud_m, public.unidad_espacial.longitud_m);
                """,
                params,
            )

        cur.execute(
            "SELECT codigo, id_unidad_espacial FROM public.unidad_espacial WHERE id_area = %s AND nivel = %s;",
            (id_area, nivel),
        )
        mapa_ue = dict(cur.fetchall())

        # 2. Si el dataset trae eventos (siniestros), cargarlos omitiendo columnas ausentes
        eventos_cargados = 0
        if nivel == "L0" or "fallecidos" in mapa or "lesionados" in mapa or "tipo_evento" in mapa:
            cur.execute("SELECT nombre, id_tipo_evento FROM public.tipo_evento;")
            tipos_ev = dict(cur.fetchall())
            for idx, row in df.iterrows():
                cod = str(row[col_id]).strip() if col_id and pd.notna(row[col_id]) else f"U_{idx+1}"
                id_ue = mapa_ue.get(cod)
                if not id_ue:
                    continue
                fall = int(row[mapa["fallecidos"]]) if "fallecidos" in mapa and pd.notna(row[mapa["fallecidos"]]) else 0
                les = int(row[mapa["lesionados"]]) if "lesionados" in mapa and pd.notna(row[mapa["lesionados"]]) else 0
                if fall > 0:
                    t_ev, sev = "Siniestro con fallecidos", 1.0
                elif les > 0:
                    t_ev, sev = "Siniestro con lesionados", 0.6
                else:
                    t_ev, sev = "Siniestro solo daños", 0.2

                f_ev = str(pd.to_datetime(row[mapa["fecha"]], errors="coerce").date()) if "fecha" in mapa and pd.notna(row[mapa["fecha"]]) else fecha_defecto
                h_ev = str(row[mapa["hora"]]) if "hora" in mapa and pd.notna(row[mapa["hora"]]) else "00:00:00"
                desc = str(row[mapa["tipo_evento"]])[:200] if "tipo_evento" in mapa and pd.notna(row[mapa["tipo_evento"]]) else t_ev

                cur.execute(
                    """
                    INSERT INTO public.evento (codigo_externo, id_tipo_evento, id_unidad_espacial, fecha_evento, hora_evento, descripcion, severidad_observada, fuente_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (codigo_externo) DO UPDATE SET severidad_observada = EXCLUDED.severidad_observada;
                    """,
                    (f"area_{id_area}:{cod}", tipos_ev[t_ev], id_ue, f_ev, h_ev, desc, sev, id_fuente),
                )
                eventos_cargados += 1

        # 3. Insertar mediciones solo para las variables numéricas que SÍ existen en el dataset
        mediciones_rows = []
        indicadores_activos = []
        for var_canonica, (dim_cod, cod_ind, unid, nom_ind) in REGLAS_INDICADORES.items():
            if var_canonica not in mapa:
                continue  # Omite limpiamente la variable si no está en el dataset
            indicadores_activos.append(cod_ind)
            cur.execute(
                """
                INSERT INTO public.indicador (id_dimension, id_unidad, codigo, nombre, descripcion, unidad)
                SELECT d.id_dimension, u.id_unidad, %s, %s, %s, %s
                FROM public.dimension d, public.unidad_medida u
                WHERE d.codigo = %s AND u.simbolo = %s
                ON CONFLICT (codigo) DO NOTHING;
                """,
                (cod_ind, nom_ind, nom_ind, unid, dim_cod, unid),
            )
            cur.execute("SELECT id_indicador FROM public.indicador WHERE codigo = %s;", (cod_ind,))
            id_ind = cur.fetchone()[0]

            col_real = mapa[var_canonica]
            df_valid = df[[col_id, col_real]].dropna() if col_id else pd.DataFrame()
            if not df_valid.empty:
                agg = df_valid.groupby(col_id, as_index=False)[col_real].mean()
                for r in agg.itertuples():
                    id_ue = mapa_ue.get(str(getattr(r, col_id)).strip())
                    if id_ue:
                        mediciones_rows.append((id_ind, id_ue, fecha_defecto, round(float(getattr(r, col_real)), 4), unid, "adaptativo", id_fuente))

        if mediciones_rows:
            execute_values(
                cur,
                """
                INSERT INTO public.medicion (id_indicador, id_unidad_espacial, fecha_medicion, valor, unidad, calidad, id_fuente)
                VALUES %s
                ON CONFLICT (id_indicador, id_unidad_espacial, fecha_medicion) DO UPDATE SET valor = EXCLUDED.valor;
                """,
                mediciones_rows,
                page_size=500,
            )

    return {
        "archivo": ruta.name,
        "filas_leidas": len(df),
        "nivel_espacial": nivel,
        "unidades_cargadas": len(unidades_unicas),
        "eventos_cargados": eventos_cargados,
        "indicadores_activos": indicadores_activos,
        "mediciones_cargadas": len(mediciones_rows),
        "variables_omitidas_sin_error": omitidas,
    }