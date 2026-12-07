import json
import time
from core.db import get_conn


def crear_proyecto(nombre: str, descripcion: str, fecha_inicio: str, fecha_fin: str) -> dict:
    with get_conn(dict_cursor=True) as (_, cur):
        cur.execute("SELECT id_organizacion FROM public.organizacion LIMIT 1;")
        id_org = cur.fetchone()["id_organizacion"]
        cur.execute(
            """
            INSERT INTO public.proyecto (id_organizacion, nombre, descripcion, fecha_inicio, fecha_fin)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (nombre) DO UPDATE SET descripcion = EXCLUDED.descripcion, fecha_fin = EXCLUDED.fecha_fin
            RETURNING id_proyecto, nombre, fecha_inicio, fecha_fin, estado;
            """,
            (id_org, nombre, descripcion, fecha_inicio, fecha_fin),
        )
        return dict(cur.fetchone())


def crear_area_estudio(id_proyecto: int, nombre: str, tipo: str = "corredor", geojson_str: str | None = None) -> dict:
    with get_conn(dict_cursor=True) as (_, cur):
        cur.execute("SELECT id_tipo_area FROM public.tipo_area WHERE nombre = %s;", (tipo,))
        row_t = cur.fetchone()
        id_tipo = row_t["id_tipo_area"] if row_t else 1

        if geojson_str:
            cur.execute(
                """
                INSERT INTO public.area_estudio (id_proyecto, id_tipo_area, nombre, tipo, geom, extension_km2)
                VALUES (%s, %s, %s, %s, ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326),
                        ROUND((ST_Area(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)::geography)/1000000.0)::numeric, 2))
                ON CONFLICT (nombre) DO UPDATE SET geom = EXCLUDED.geom
                RETURNING id_area, id_proyecto, nombre, tipo, extension_km2;
                """,
                (id_proyecto, id_tipo, nombre, tipo, geojson_str, geojson_str),
            )
        else:
            cur.execute(
                """
                INSERT INTO public.area_estudio (id_proyecto, id_tipo_area, nombre, tipo)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (nombre) DO UPDATE SET tipo = EXCLUDED.tipo
                RETURNING id_area, id_proyecto, nombre, tipo, extension_km2;
                """,
                (id_proyecto, id_tipo, nombre, tipo),
            )
        return dict(cur.fetchone())


def crear_analisis(id_area: int, nombre: str, objetivo: str, tipo_riesgo: str = "Siniestralidad Vial",
                   resolucion_espacial: str = "Tramos L1", resolucion_temporal: str = "2024-2026") -> dict:
    with get_conn(dict_cursor=True) as (_, cur):
        cur.execute(
            """
            INSERT INTO public.analisis (id_area, nombre, objetivo, tipo_riesgo, resolucion_espacial, resolucion_temporal)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (nombre) DO UPDATE SET objetivo = EXCLUDED.objetivo
            RETURNING id_analisis, id_area, nombre, estado;
            """,
            (id_area, nombre, objetivo, tipo_riesgo, resolucion_espacial, resolucion_temporal),
        )
        return dict(cur.fetchone())


def crear_escenario(id_analisis: int, nombre: str, tipo: str = "base", descripcion: str = "", parametros: dict | None = None) -> dict:
    with get_conn(dict_cursor=True) as (_, cur):
        cur.execute("SELECT id_tipo_escenario FROM public.tipo_escenario WHERE nombre = %s;", (tipo,))
        row_t = cur.fetchone()
        id_te = row_t["id_tipo_escenario"] if row_t else 1
        cur.execute(
            """
            INSERT INTO public.escenario (id_analisis, id_tipo_escenario, nombre, tipo, descripcion, parametros)
            VALUES (%s, %s, %s, %s, %s, %s::jsonb)
            ON CONFLICT (id_analisis, nombre) DO UPDATE SET parametros = EXCLUDED.parametros
            RETURNING id_escenario, id_analisis, nombre, tipo, parametros;
            """,
            (id_analisis, id_te, nombre, tipo, descripcion, json.dumps(parametros or {})),
        )
        return dict(cur.fetchone())


def listar_indicadores(dimension: str | None = None) -> list[dict]:
    with get_conn(dict_cursor=True) as (_, cur):
        if dimension:
            cur.execute(
                """
                SELECT i.id_indicador, d.codigo AS dimension, i.codigo, i.nombre, i.unidad
                FROM public.indicador i
                JOIN public.dimension d ON d.id_dimension = i.id_dimension
                WHERE d.codigo = %s ORDER BY i.id_indicador;
                """,
                (dimension.upper(),),
            )
        else:
            cur.execute(
                """
                SELECT i.id_indicador, d.codigo AS dimension, i.codigo, i.nombre, i.unidad
                FROM public.indicador i
                JOIN public.dimension d ON d.id_dimension = i.id_dimension
                ORDER BY i.id_indicador;
                """
            )
        return [dict(r) for r in cur.fetchall()]


def crear_modelo_riesgo(nombre: str, version: str = "1.0", pesos: dict | None = None, descripcion: str = "") -> dict:
    pesos = pesos or {"H": 0.4, "E": 0.3, "V": 0.3}
    with get_conn(dict_cursor=True) as (_, cur):
        cur.execute(
            """
            INSERT INTO public.modelo_riesgo (nombre, version, formula, descripcion)
            VALUES (%s, %s, 'R = wH*H + wE*E + wV*V', %s)
            ON CONFLICT (nombre, version) DO UPDATE SET descripcion = EXCLUDED.descripcion
            RETURNING id_modelo, nombre, version, estado;
            """,
            (nombre, version, descripcion or "Modelo H-E-V adaptativo"),
        )
        modelo = dict(cur.fetchone())
        for cod_dim, w in pesos.items():
            cur.execute(
                """
                INSERT INTO public.modelo_dimension (id_modelo, id_dimension, peso)
                SELECT %s, id_dimension, %s FROM public.dimension WHERE codigo = %s
                ON CONFLICT (id_modelo, id_dimension) DO UPDATE SET peso = EXCLUDED.peso;
                """,
                (modelo["id_modelo"], float(w), cod_dim.upper()),
            )
        return modelo


def ejecutar_escenario(id_escenario: int, id_modelo: int | None = None) -> dict:
    """Calcula H-E-V adaptándose solo a las variables cargadas en el área de estudio."""
    t0 = time.time()
    with get_conn(dict_cursor=True) as (_, cur):
        if not id_modelo:
            cur.execute("SELECT id_modelo, version FROM public.modelo_riesgo WHERE estado = 'activo' ORDER BY id_modelo LIMIT 1;")
            m = cur.fetchone()
            if not m:
                m = crear_modelo_riesgo("RISKTWIN H-E-V Adaptativo", "1.0")
            id_modelo = m["id_modelo"]

        cur.execute("SELECT version FROM public.modelo_riesgo WHERE id_modelo = %s;", (id_modelo,))
        version_mod = cur.fetchone()["version"]

        cur.execute(
            """
            INSERT INTO public.ejecucion (id_escenario, id_modelo, version_modelo, estado)
            VALUES (%s, %s, %s, 'en_ejecucion')
            RETURNING id_ejecucion;
            """,
            (id_escenario, id_modelo, version_mod),
        )
        id_ejecucion = cur.fetchone()["id_ejecucion"]

        # Obtener área de estudio y pesos del modelo
        cur.execute(
            """
            SELECT an.id_area FROM public.escenario e
            JOIN public.analisis an ON an.id_analisis = e.id_analisis
            WHERE e.id_escenario = %s;
            """,
            (id_escenario,),
        )
        id_area = cur.fetchone()["id_area"]

        cur.execute(
            """
            SELECT d.codigo, d.id_dimension, md.peso
            FROM public.modelo_dimension md
            JOIN public.dimension d ON d.id_dimension = md.id_dimension
            WHERE md.id_modelo = %s;
            """,
            (id_modelo,),
        )
        dims_info = {r["codigo"]: (r["id_dimension"], float(r["peso"])) for r in cur.fetchall()}

        # Normalización min-max por indicador disponible en el área (si falta una dimensión, se omite sin error)
        cur.execute(
            """
            WITH stats AS (
                SELECT m.id_indicador, MIN(m.valor) AS v_min, MAX(m.valor) AS v_max
                FROM public.medicion m
                JOIN public.unidad_espacial u ON u.id_unidad_espacial = m.id_unidad_espacial
                WHERE u.id_area = %s
                GROUP BY m.id_indicador
            )
            SELECT u.id_unidad_espacial, d.codigo AS dim,
                   AVG(CASE WHEN s.v_max > s.v_min THEN (m.valor - s.v_min) / (s.v_max - s.v_min) ELSE 0.5 END) AS score
            FROM public.unidad_espacial u
            LEFT JOIN public.medicion m ON m.id_unidad_espacial = u.id_unidad_espacial
            LEFT JOIN public.indicador i ON i.id_indicador = m.id_indicador
            LEFT JOIN public.dimension d ON d.id_dimension = i.id_dimension
            LEFT JOIN stats s ON s.id_indicador = m.id_indicador
            WHERE u.id_area = %s AND u.nivel IN ('L1', 'L0')
            GROUP BY u.id_unidad_espacial, d.codigo;
            """,
            (id_area, id_area),
        )
        scores_por_unidad = {}
        for r in cur.fetchall():
            uid = r["id_unidad_espacial"]
            scores_por_unidad.setdefault(uid, {})
            if r["dim"]:
                scores_por_unidad[uid][r["dim"]] = float(r["score"])

        for uid, dim_scores in scores_por_unidad.items():
            # Re-normalizar pesos solo entre las dimensiones presentes en el dataset
            dims_presentes = [c for c in ("H", "E", "V") if c in dim_scores and c in dims_info]
            suma_w = sum(dims_info[c][1] for c in dims_presentes) or 1.0

            riesgo_total = 0.0
            for c in dims_presentes:
                w_norm = dims_info[c][1] / suma_w
                riesgo_total += dim_scores[c] * w_norm

            nivel = "Sin registros" if not dims_presentes else (
                "Bajo" if riesgo_total < 0.33 else ("Medio" if riesgo_total < 0.66 else ("Alto" if riesgo_total < 0.85 else "Muy Alto"))
            )

            cur.execute(
                """
                INSERT INTO public.evaluacion_riesgo (id_ejecucion, id_unidad_espacial, id_modelo, riesgo_total, nivel_riesgo, incertidumbre)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (id_ejecucion, id_unidad_espacial, id_modelo) DO UPDATE SET
                    riesgo_total = EXCLUDED.riesgo_total, nivel_riesgo = EXCLUDED.nivel_riesgo
                RETURNING id_evaluacion;
                """,
                (id_ejecucion, uid, id_modelo, round(riesgo_total, 4), nivel, round(1.0 / (len(dims_presentes) + 1), 4)),
            )
            id_eval = cur.fetchone()["id_evaluacion"]

            for c in ("H", "E", "V"):
                if c not in dims_info:
                    continue
                id_dim, w_orig = dims_info[c]
                presente = c in dims_presentes
                val = round(dim_scores[c], 4) if presente else 0.0
                contrib = round(val * (w_orig / suma_w), 4) if presente else 0.0
                desc = f"Dimensión {c} calculada" if presente else f"Dimensión {c} omitida (sin variables en dataset)"
                cur.execute(
                    """
                    INSERT INTO public.componente_evaluacion (id_evaluacion, id_dimension, valor, contribucion, descripcion)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (id_evaluacion, id_dimension) DO UPDATE SET
                        valor = EXCLUDED.valor, contribucion = EXCLUDED.contribucion, descripcion = EXCLUDED.descripcion;
                    """,
                    (id_eval, id_dim, val, contrib, desc),
                )

        duracion = round(time.time() - t0, 3)
        cur.execute(
            "UPDATE public.ejecucion SET estado = 'finalizada', tiempo_segundos = %s WHERE id_ejecucion = %s RETURNING *;",
            (duracion, id_ejecucion),
        )
        return dict(cur.fetchone())


def estado_ejecucion(id_ejecucion: int) -> dict:
    with get_conn(dict_cursor=True) as (_, cur):
        cur.execute("SELECT * FROM public.ejecucion WHERE id_ejecucion = %s;", (id_ejecucion,))
        row = cur.fetchone()
        if not row:
            raise ValueError(f"Ejecución {id_ejecucion} no encontrada")
        return dict(row)


def cancelar_ejecucion(id_ejecucion: int) -> dict:
    with get_conn(dict_cursor=True) as (_, cur):
        cur.execute(
            "UPDATE public.ejecucion SET estado = 'cancelada' WHERE id_ejecucion = %s RETURNING id_ejecucion, estado;",
            (id_ejecucion,),
        )
        row = cur.fetchone()
        if not row:
            raise ValueError(f"Ejecución {id_ejecucion} no encontrada")
        return dict(row)


def resultados_ejecucion(id_ejecucion: int) -> dict:
    with get_conn(dict_cursor=True) as (_, cur):
        cur.execute(
            """
            SELECT COUNT(*) AS unidades_evaluadas,
                   ROUND(AVG(riesgo_total)::numeric, 4) AS riesgo_promedio,
                   COUNT(*) FILTER (WHERE nivel_riesgo IN ('Alto', 'Muy Alto')) AS unidades_criticas
            FROM public.evaluacion_riesgo
            WHERE id_ejecucion = %s;
            """,
            (id_ejecucion,),
        )
        return {"id_ejecucion": id_ejecucion, **dict(cur.fetchone())}


def listar_evaluaciones(id_ejecucion: int | None = None, limite: int = 100) -> list[dict]:
    with get_conn(dict_cursor=True) as (_, cur):
        if id_ejecucion:
            cur.execute(
                """
                SELECT ev.id_evaluacion, ev.id_ejecucion, ue.codigo AS unidad_codigo, ue.nombre AS unidad_nombre,
                       ev.riesgo_total, ev.nivel_riesgo, ev.incertidumbre
                FROM public.evaluacion_riesgo ev
                JOIN public.unidad_espacial ue ON ue.id_unidad_espacial = ev.id_unidad_espacial
                WHERE ev.id_ejecucion = %s
                ORDER BY ev.riesgo_total DESC LIMIT %s;
                """,
                (id_ejecucion, limite),
            )
        else:
            cur.execute(
                """
                SELECT ev.id_evaluacion, ev.id_ejecucion, ue.codigo AS unidad_codigo, ue.nombre AS unidad_nombre,
                       ev.riesgo_total, ev.nivel_riesgo, ev.incertidumbre
                FROM public.evaluacion_riesgo ev
                JOIN public.unidad_espacial ue ON ue.id_unidad_espacial = ev.id_unidad_espacial
                ORDER BY ev.riesgo_total DESC LIMIT %s;
                """,
                (limite,),
            )
        return [dict(r) for r in cur.fetchall()]


def componentes_evaluacion(id_evaluacion: int) -> list[dict]:
    with get_conn(dict_cursor=True) as (_, cur):
        cur.execute(
            """
            SELECT d.codigo AS dimension, d.nombre, ce.valor, ce.contribucion, ce.descripcion
            FROM public.componente_evaluacion ce
            JOIN public.dimension d ON d.id_dimension = ce.id_dimension
            WHERE ce.id_evaluacion = %s ORDER BY d.id_dimension;
            """,
            (id_evaluacion,),
        )
        return [dict(r) for r in cur.fetchall()]