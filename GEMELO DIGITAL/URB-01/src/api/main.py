from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from sdk.client import RiskTwinSDK

app = FastAPI(title="RISKTWIN RESTful API", version="1.0.0")
sdk = RiskTwinSDK(auto_init_db=True)


class ProjectIn(BaseModel):
    nombre: str
    descripcion: str
    fecha_inicio: str
    fecha_fin: str


class StudyAreaIn(BaseModel):
    id_proyecto: int
    nombre: str
    tipo: str = "corredor"
    geojson_str: str | None = None


class AnalysisIn(BaseModel):
    id_area: int
    nombre: str
    objetivo: str
    tipo_riesgo: str = "Siniestralidad Vial"


class ScenarioIn(BaseModel):
    id_analisis: int
    nombre: str
    tipo: str = "base"
    descripcion: str = ""
    parametros: dict | None = None


class RiskModelIn(BaseModel):
    nombre: str
    version: str = "1.0"
    pesos: dict | None = {"H": 0.4, "E": 0.3, "V": 0.3}
    descripcion: str = ""


class ExecutionIn(BaseModel):
    id_escenario: int
    id_modelo: int | None = None


@app.post("/projects")
def create_project(body: ProjectIn):
    return sdk.projects.create(**body.model_dump())


@app.post("/study-areas")
def create_study_area(body: StudyAreaIn):
    return sdk.study_areas.create(**body.model_dump())


@app.post("/analyses")
def create_analysis(body: AnalysisIn):
    return sdk.analyses.create(**body.model_dump())


@app.post("/scenarios")
def create_scenario(body: ScenarioIn):
    return sdk.scenarios.create(**body.model_dump())


@app.get("/indicators")
def list_indicators(dimension: str | None = None):
    return sdk.indicators.list(dimension=dimension)


@app.post("/risk-models")
def create_risk_model(body: RiskModelIn):
    return sdk.risk_models.create(**body.model_dump())


@app.post("/executions")
def run_execution(body: ExecutionIn):
    return sdk.scenario(body.id_escenario).run(id_modelo=body.id_modelo)


@app.get("/executions/{id}")
def get_execution_status(id: int):
    try:
        return sdk.execution(id).status()
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/executions/{id}/results")
def get_execution_results(id: int):
    return sdk.execution(id).results()


@app.get("/risk-evaluations")
def list_risk_evaluations(id_ejecucion: int | None = None, limite: int = 100):
    return sdk.risk_evaluations.list(id_ejecucion=id_ejecucion, limite=limite)


@app.get("/risk-evaluations/{id}/components")
def get_evaluation_components(id: int):
    return sdk.evaluation(id).components()


@app.post("/executions/{id}/cancel")
def cancel_execution(id: int):
    try:
        return sdk.execution(id).cancel()
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))