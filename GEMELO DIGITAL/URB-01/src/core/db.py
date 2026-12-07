import os
from contextlib import contextmanager
from dotenv import load_dotenv, find_dotenv
import psycopg2
from psycopg2.extras import RealDictCursor

load_dotenv(find_dotenv(), override=True)


def get_db_url() -> str:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("Falta definir DATABASE_URL en el archivo .env")
    return url


@contextmanager
def get_conn(dict_cursor: bool = False):
    conn = psycopg2.connect(get_db_url())
    try:
        cursor_factory = RealDictCursor if dict_cursor else None
        with conn.cursor(cursor_factory=cursor_factory) as cur:
            yield conn, cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_esquema_er() -> None:
    """Activa PostGIS, crea las 28 tablas E-R si no existen y carga catálogos base."""
    ddl_y_catalogos = """
    CREATE EXTENSION IF NOT EXISTS postgis SCHEMA public;

    CREATE TABLE IF NOT EXISTS public.nivel_riesgo (
        id_nivel SERIAL PRIMARY KEY,
        codigo VARCHAR(20) UNIQUE NOT NULL,
        nombre VARCHAR(50) NOT NULL,
        valor_min NUMERIC(5,4) NOT NULL,
        valor_max NUMERIC(5,4) NOT NULL,
        color_hex VARCHAR(10) NOT NULL,
        descripcion TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS public.tipo_area (
        id_tipo_area SERIAL PRIMARY KEY,
        nombre VARCHAR(50) UNIQUE NOT NULL,
        descripcion TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS public.tipo_escenario (
        id_tipo_escenario SERIAL PRIMARY KEY,
        nombre VARCHAR(50) UNIQUE NOT NULL,
        descripcion TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS public.tipo_fuente (
        id_tipo_fuente SERIAL PRIMARY KEY,
        nombre VARCHAR(50) UNIQUE NOT NULL,
        descripcion TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS public.unidad_medida (
        id_unidad SERIAL PRIMARY KEY,
        simbolo VARCHAR(30) UNIQUE NOT NULL,
        nombre VARCHAR(80) NOT NULL,
        descripcion TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS public.organizacion (
        id_organizacion SERIAL PRIMARY KEY,
        nombre VARCHAR(150) UNIQUE NOT NULL,
        tipo VARCHAR(50) NOT NULL,
        pais VARCHAR(80) NOT NULL,
        descripcion TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS public.proyecto (
        id_proyecto SERIAL PRIMARY KEY,
        id_organizacion INT NOT NULL REFERENCES public.organizacion(id_organizacion),
        nombre VARCHAR(200) UNIQUE NOT NULL,
        descripcion TEXT NOT NULL,
        fecha_inicio DATE NOT NULL,
        fecha_fin DATE NOT NULL,
        estado VARCHAR(30) NOT NULL DEFAULT 'activo',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS public.usuario (
        id_usuario SERIAL PRIMARY KEY,
        nombre VARCHAR(150) NOT NULL,
        email VARCHAR(150) UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        rol_global VARCHAR(40) NOT NULL DEFAULT 'investigador',
        estado VARCHAR(30) NOT NULL DEFAULT 'activo',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS public.miembro_proyecto (
        id_miembro SERIAL PRIMARY KEY,
        id_proyecto INT NOT NULL REFERENCES public.proyecto(id_proyecto) ON DELETE CASCADE,
        id_usuario INT NOT NULL REFERENCES public.usuario(id_usuario) ON DELETE CASCADE,
        rol VARCHAR(40) NOT NULL,
        fecha_asignacion TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE (id_proyecto, id_usuario)
    );
    CREATE TABLE IF NOT EXISTS public.area_estudio (
        id_area SERIAL PRIMARY KEY,
        id_proyecto INT NOT NULL REFERENCES public.proyecto(id_proyecto) ON DELETE CASCADE,
        id_tipo_area INT NOT NULL REFERENCES public.tipo_area(id_tipo_area),
        nombre VARCHAR(200) UNIQUE NOT NULL,
        tipo VARCHAR(50) NOT NULL,
        geom GEOMETRY(Geometry, 4326),
        sistema_referencia VARCHAR(30) NOT NULL DEFAULT 'EPSG:4326',
        extension_km2 NUMERIC(12,2) NOT NULL DEFAULT 0.0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS public.unidad_espacial (
        id_unidad_espacial SERIAL PRIMARY KEY,
        id_area INT NOT NULL REFERENCES public.area_estudio(id_area) ON DELETE CASCADE,
        codigo VARCHAR(100) NOT NULL,
        nombre VARCHAR(250) NOT NULL,
        tipo VARCHAR(40) NOT NULL,
        nivel VARCHAR(10) NOT NULL,
        geom GEOMETRY(Geometry, 4326),
        longitud_m DOUBLE PRECISION NOT NULL DEFAULT 0.0,
        superficie_m2 DOUBLE PRECISION NOT NULL DEFAULT 0.0,
        metadatos JSONB NOT NULL DEFAULT '{}'::jsonb,
        UNIQUE (id_area, nivel, tipo, codigo)
    );
    CREATE TABLE IF NOT EXISTS public.relacion_espacial (
        id_relacion SERIAL PRIMARY KEY,
        id_unidad_origen INT NOT NULL REFERENCES public.unidad_espacial(id_unidad_espacial) ON DELETE CASCADE,
        id_unidad_destino INT NOT NULL REFERENCES public.unidad_espacial(id_unidad_espacial) ON DELETE CASCADE,
        tipo_relacion VARCHAR(40) NOT NULL,
        peso DOUBLE PRECISION NOT NULL DEFAULT 1.0,
        UNIQUE (id_unidad_origen, id_unidad_destino, tipo_relacion)
    );
    CREATE TABLE IF NOT EXISTS public.dimension (
        id_dimension SERIAL PRIMARY KEY,
        codigo VARCHAR(10) UNIQUE NOT NULL,
        nombre VARCHAR(80) NOT NULL,
        descripcion TEXT NOT NULL,
        peso_default NUMERIC(5,4) NOT NULL
    );
    CREATE TABLE IF NOT EXISTS public.indicador (
        id_indicador SERIAL PRIMARY KEY,
        id_dimension INT NOT NULL REFERENCES public.dimension(id_dimension),
        id_unidad INT NOT NULL REFERENCES public.unidad_medida(id_unidad),
        codigo VARCHAR(60) UNIQUE NOT NULL,
        nombre VARCHAR(150) NOT NULL,
        descripcion TEXT NOT NULL,
        unidad VARCHAR(30) NOT NULL,
        sentido_riesgo VARCHAR(20) NOT NULL DEFAULT 'positivo',
        metodo_normalizacion VARCHAR(40) NOT NULL DEFAULT 'min_max'
    );
    CREATE TABLE IF NOT EXISTS public.modelo_riesgo (
        id_modelo SERIAL PRIMARY KEY,
        nombre VARCHAR(150) NOT NULL,
        version VARCHAR(30) NOT NULL,
        formula TEXT NOT NULL,
        descripcion TEXT NOT NULL,
        estado VARCHAR(30) NOT NULL DEFAULT 'activo',
        UNIQUE (nombre, version)
    );
    CREATE TABLE IF NOT EXISTS public.modelo_dimension (
        id_modelo_dimension SERIAL PRIMARY KEY,
        id_modelo INT NOT NULL REFERENCES public.modelo_riesgo(id_modelo) ON DELETE CASCADE,
        id_dimension INT NOT NULL REFERENCES public.dimension(id_dimension),
        peso NUMERIC(5,4) NOT NULL,
        UNIQUE (id_modelo, id_dimension)
    );
    CREATE TABLE IF NOT EXISTS public.tipo_evento (
        id_tipo_evento SERIAL PRIMARY KEY,
        nombre VARCHAR(100) UNIQUE NOT NULL,
        categoria VARCHAR(60) NOT NULL,
        descripcion TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS public.fuente_carga (
        id_fuente SERIAL PRIMARY KEY,
        id_tipo_fuente INT NOT NULL REFERENCES public.tipo_fuente(id_tipo_fuente),
        nombre VARCHAR(200) UNIQUE NOT NULL,
        tipo VARCHAR(50) NOT NULL,
        institucion VARCHAR(150) NOT NULL,
        url TEXT NOT NULL,
        calidad_dato VARCHAR(30) NOT NULL,
        fecha_registro TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS public.evento (
        id_evento SERIAL PRIMARY KEY,
        codigo_externo VARCHAR(120) UNIQUE NOT NULL,
        id_tipo_evento INT NOT NULL REFERENCES public.tipo_evento(id_tipo_evento),
        id_unidad_espacial INT NOT NULL REFERENCES public.unidad_espacial(id_unidad_espacial) ON DELETE CASCADE,
        fecha_evento DATE NOT NULL,
        hora_evento TIME NOT NULL,
        descripcion TEXT NOT NULL,
        severidad_observada NUMERIC(5,2) NOT NULL,
        fuente_id INT NOT NULL REFERENCES public.fuente_carga(id_fuente)
    );
    CREATE TABLE IF NOT EXISTS public.medicion (
        id_medicion SERIAL PRIMARY KEY,
        id_indicador INT NOT NULL REFERENCES public.indicador(id_indicador),
        id_unidad_espacial INT NOT NULL REFERENCES public.unidad_espacial(id_unidad_espacial) ON DELETE CASCADE,
        fecha_medicion DATE NOT NULL,
        valor DOUBLE PRECISION NOT NULL,
        unidad VARCHAR(30) NOT NULL,
        calidad VARCHAR(40) NOT NULL,
        id_fuente INT NOT NULL REFERENCES public.fuente_carga(id_fuente),
        UNIQUE (id_indicador, id_unidad_espacial, fecha_medicion)
    );
    CREATE TABLE IF NOT EXISTS public.analisis (
        id_analisis SERIAL PRIMARY KEY,
        id_area INT NOT NULL REFERENCES public.area_estudio(id_area) ON DELETE CASCADE,
        nombre VARCHAR(200) UNIQUE NOT NULL,
        objetivo TEXT NOT NULL,
        tipo_riesgo VARCHAR(80) NOT NULL,
        resolucion_espacial VARCHAR(80) NOT NULL,
        resolucion_temporal VARCHAR(40) NOT NULL,
        estado VARCHAR(30) NOT NULL DEFAULT 'activo',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS public.escenario (
        id_escenario SERIAL PRIMARY KEY,
        id_analisis INT NOT NULL REFERENCES public.analisis(id_analisis) ON DELETE CASCADE,
        id_tipo_escenario INT NOT NULL REFERENCES public.tipo_escenario(id_tipo_escenario),
        nombre VARCHAR(150) NOT NULL,
        tipo VARCHAR(40) NOT NULL,
        descripcion TEXT NOT NULL,
        parametros JSONB NOT NULL DEFAULT '{}'::jsonb,
        UNIQUE (id_analisis, nombre)
    );
    CREATE TABLE IF NOT EXISTS public.simulacion (
        id_simulacion SERIAL PRIMARY KEY,
        id_escenario INT NOT NULL REFERENCES public.escenario(id_escenario) ON DELETE CASCADE,
        herramienta VARCHAR(80) NOT NULL,
        version VARCHAR(30) NOT NULL,
        configuracion JSONB NOT NULL DEFAULT '{}'::jsonb,
        archivo_red TEXT NOT NULL,
        archivo_demanda TEXT NOT NULL,
        estado VARCHAR(40) NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS public.ejecucion (
        id_ejecucion SERIAL PRIMARY KEY,
        id_escenario INT NOT NULL REFERENCES public.escenario(id_escenario) ON DELETE CASCADE,
        id_modelo INT NOT NULL REFERENCES public.modelo_riesgo(id_modelo),
        id_simulacion INT REFERENCES public.simulacion(id_simulacion),
        version_modelo VARCHAR(30) NOT NULL,
        estado VARCHAR(30) NOT NULL DEFAULT 'finalizada',
        tiempo_segundos DOUBLE PRECISION NOT NULL DEFAULT 0.0,
        fecha_ejecucion TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE TABLE IF NOT EXISTS public.resultado_simulacion (
        id_resultado_sim SERIAL PRIMARY KEY,
        id_simulacion INT NOT NULL REFERENCES public.simulacion(id_simulacion) ON DELETE CASCADE,
        id_escenario INT NOT NULL REFERENCES public.escenario(id_escenario) ON DELETE CASCADE,
        herramienta VARCHAR(80) NOT NULL,
        metrica VARCHAR(100) NOT NULL,
        valor DOUBLE PRECISION NOT NULL,
        unidad VARCHAR(30) NOT NULL,
        id_unidad_espacial INT NOT NULL REFERENCES public.unidad_espacial(id_unidad_espacial) ON DELETE CASCADE,
        periodo_inicio TIMESTAMPTZ NOT NULL,
        periodo_fin TIMESTAMPTZ NOT NULL
    );
    CREATE TABLE IF NOT EXISTS public.resultado (
        id_resultado SERIAL PRIMARY KEY,
        id_ejecucion INT NOT NULL REFERENCES public.ejecucion(id_ejecucion) ON DELETE CASCADE,
        tipo VARCHAR(60) NOT NULL,
        metrica VARCHAR(100) NOT NULL,
        valor NUMERIC(14,4) NOT NULL,
        unidad VARCHAR(30) NOT NULL,
        geom GEOMETRY(Geometry, 4326),
        archivo_url TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS public.evaluacion_riesgo (
        id_evaluacion SERIAL PRIMARY KEY,
        id_ejecucion INT NOT NULL REFERENCES public.ejecucion(id_ejecucion) ON DELETE CASCADE,
        id_unidad_espacial INT NOT NULL REFERENCES public.unidad_espacial(id_unidad_espacial) ON DELETE CASCADE,
        id_modelo INT NOT NULL REFERENCES public.modelo_riesgo(id_modelo),
        riesgo_total NUMERIC(6,4) NOT NULL,
        nivel_riesgo VARCHAR(30) NOT NULL,
        incertidumbre NUMERIC(6,4) NOT NULL,
        UNIQUE (id_ejecucion, id_unidad_espacial, id_modelo)
    );
    CREATE TABLE IF NOT EXISTS public.componente_evaluacion (
        id_componente SERIAL PRIMARY KEY,
        id_evaluacion INT NOT NULL REFERENCES public.evaluacion_riesgo(id_evaluacion) ON DELETE CASCADE,
        id_dimension INT NOT NULL REFERENCES public.dimension(id_dimension),
        valor NUMERIC(6,4) NOT NULL,
        contribucion NUMERIC(6,4) NOT NULL,
        descripcion TEXT NOT NULL,
        UNIQUE (id_evaluacion, id_dimension)
    );

    INSERT INTO public.nivel_riesgo (codigo, nombre, valor_min, valor_max, color_hex, descripcion) VALUES
        ('SIN_REG', 'Sin registros', 0.0000, 0.0000, '#9e9e9e', 'Unidad sin eventos o mediciones'),
        ('BAJO', 'Bajo', 0.0001, 0.3299, '#1a9850', 'Criticidad baja'),
        ('MEDIO', 'Medio', 0.3300, 0.6599, '#fee08b', 'Criticidad moderada'),
        ('ALTO', 'Alto', 0.6600, 0.8499, '#f46d43', 'Criticidad elevada'),
        ('MUY_ALTO', 'Muy Alto', 0.8500, 1.0000, '#d73027', 'Punto crítico severo')
    ON CONFLICT (codigo) DO NOTHING;

    INSERT INTO public.tipo_area (nombre, descripcion) VALUES
        ('corredor', 'Corredor vial principal'),
        ('ciudad', 'Red vial urbana'),
        ('sector', 'Polígono censal o barrial')
    ON CONFLICT (nombre) DO NOTHING;

    INSERT INTO public.tipo_escenario (nombre, descripcion) VALUES
        ('base', 'Línea base histórica'),
        ('intervencion', 'Escenario con medidas de intervención'),
        ('proyeccion', 'Escenario prospectivo')
    ON CONFLICT (nombre) DO NOTHING;

    INSERT INTO public.tipo_fuente (nombre, descripcion) VALUES
        ('registro', 'Registros administrativos'),
        ('simulacion', 'Microsimulación de tráfico'),
        ('censo', 'Variables sociodemográficas')
    ON CONFLICT (nombre) DO NOTHING;

    INSERT INTO public.unidad_medida (simbolo, nombre, descripcion) VALUES
        ('idx', 'Índice [0-1]', 'Valor normalizado entre 0 y 1'),
        ('eventos', 'Eventos', 'Conteo de hechos'),
        ('veh/dia', 'Vehículos/día', 'Flujo vehicular diario'),
        ('pax/dia', 'Peatones/día', 'Flujo peatonal diario'),
        ('km/h', 'km/h', 'Velocidad media'),
        ('hab', 'Habitantes', 'Población expuesta'),
        ('%', 'Porcentaje', 'Proporción porcentual')
    ON CONFLICT (simbolo) DO NOTHING;

    INSERT INTO public.organizacion (nombre, tipo, pais, descripcion) VALUES
        ('Consorcio RISKTWIN', 'Investigación Vial', 'Ecuador', 'Plataforma de gemelos digitales para seguridad vial')
    ON CONFLICT (nombre) DO NOTHING;

    INSERT INTO public.dimension (codigo, nombre, descripcion, peso_default) VALUES
        ('H', 'Peligrosidad (Hazard)', 'Frecuencia, severidad y velocidad', 0.4000),
        ('E', 'Exposición (Exposure)', 'Volumen vehicular, peatonal y población expuesta', 0.3000),
        ('V', 'Vulnerabilidad (Vulnerability)', 'Letalidad y grupos vulnerables', 0.3000)
    ON CONFLICT (codigo) DO NOTHING;

    INSERT INTO public.tipo_evento (nombre, categoria, descripcion) VALUES
        ('Siniestro con fallecidos', 'Siniestralidad', 'Evento con víctimas mortales'),
        ('Siniestro con lesionados', 'Siniestralidad', 'Evento con heridos'),
        ('Siniestro solo daños', 'Siniestralidad', 'Evento solo daños materiales')
    ON CONFLICT (nombre) DO NOTHING;
    """
    with get_conn() as (_, cur):
        cur.execute(ddl_y_catalogos)
        cur.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO anon, authenticated;")
        cur.execute("NOTIFY pgrst, 'reload schema';")