import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))

from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.schemas import ConsultaRequest, ConsultaResponse
from app.session import session_manager


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: la sesión se inicia lazy (en la primera petición)
    yield
    # Shutdown: cerrar la sesión 3270 limpiamente
    session_manager.cerrar()


app = FastAPI(
    title="Bot Telefonos API",
    version="1.0.0",
    lifespan=lifespan
)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/consulta", response_model=ConsultaResponse)
async def consultar(req: ConsultaRequest):
    resultado = await session_manager.ejecutar(req.usuario, req.password, req.telefono)

    return ConsultaResponse(
        id=req.id,
        telefono=req.telefono,
        telefonos_encontrados=resultado.get("telefonos", []),
        estado=resultado["status"],
        descripcion=resultado["mensaje"]
    )
