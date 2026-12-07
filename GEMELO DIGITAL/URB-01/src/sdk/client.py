from core import db, engine_hev, adaptive_etl


class _ProjectsResource:
    def create(self, nombre: str, descripcion: str, fecha_inicio: str, fecha_fin: str) -> dict:
        return engine_hev.crear_proyecto(nombre, descripcion, fecha_inicio, fecha_fin)


class _StudyAreasResource:
    def create(self, id_proyecto: int, nombre: str, tipo: str = "corredor", geojson_str: str | None = None) -> dict:
        return engine_hev.crear_area_estudio(id_proyecto, nombre, tipo, geojson_str)

    def ingest_dataset(self, id_area: int, ruta_archivo: str, nombre_fuente: str = "Dataset SDK", tipo_fuente: str = "registro") -> dict:
        return adaptive_etl.ingestar_dataset_adaptativo(id_area, ruta_archivo, nombre_fuente, tipo_fuente)


class _AnalysesResource:
    def create(self, id_area: int, nombre: str, objetivo: str, tipo_riesgo: str = "Siniestralidad Vial") -> dict:
        return engine_hev.crear_analisis(id_area, nombre, objetivo, tipo_riesgo)


class _ScenariosResource:
    def create(self, id_analisis: int, nombre: str, tipo: str = "base", descripcion: str = "", parametros: dict | None = None) -> dict:
        return engine_hev.crear_escenario(id_analisis, nombre, tipo, descripcion, parametros)


class _ScenarioInstance:
    def __init__(self, id_escenario: int):
        self.id_escenario = id_escenario

    def run(self, id_modelo: int | None = None) -> dict:
        return engine_hev.ejecutar_escenario(self.id_escenario, id_modelo)


class _IndicatorsResource:
    def list(self, dimension: str | None = None) -> list[dict]:
        return engine_hev.listar_indicadores(dimension)


class _RiskModelsResource:
    def create(self, nombre: str, version: str = "1.0", pesos: dict | None = None, descripcion: str = "") -> dict:
        return engine_hev.crear_modelo_riesgo(nombre, version, pesos, descripcion)


class _ExecutionInstance:
    def __init__(self, id_ejecucion: int):
        self.id_ejecucion = id_ejecucion

    def status(self) -> dict:
        return engine_hev.estado_ejecucion(self.id_ejecucion)

    def results(self) -> dict:
        return engine_hev.resultados_ejecucion(self.id_ejecucion)

    def cancel(self) -> dict:
        return engine_hev.cancelar_ejecucion(self.id_ejecucion)


class _RiskEvaluationsResource:
    def list(self, id_ejecucion: int | None = None, limite: int = 100) -> list[dict]:
        return engine_hev.listar_evaluaciones(id_ejecucion, limite)


class _EvaluationInstance:
    def __init__(self, id_evaluacion: int):
        self.id_evaluacion = id_evaluacion

    def components(self) -> list[dict]:
        return engine_hev.componentes_evaluacion(self.id_evaluacion)


class RiskTwinSDK:
    """Fachada principal del SDK de RISKTWIN."""

    def __init__(self, auto_init_db: bool = True):
        if auto_init_db:
            db.init_esquema_er()
        self.projects = _ProjectsResource()
        self.study_areas = _StudyAreasResource()
        self.analyses = _AnalysesResource()
        self.scenarios = _ScenariosResource()
        self.indicators = _IndicatorsResource()
        self.risk_models = _RiskModelsResource()
        self.risk_evaluations = _RiskEvaluationsResource()

    def scenario(self, id_escenario: int) -> _ScenarioInstance:
        return _ScenarioInstance(id_escenario)

    def execution(self, id_ejecucion: int) -> _ExecutionInstance:
        return _ExecutionInstance(id_ejecucion)

    def evaluation(self, id_evaluacion: int) -> _EvaluationInstance:
        return _EvaluationInstance(id_evaluacion)