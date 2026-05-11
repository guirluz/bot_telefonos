from pydantic import BaseModel
from typing import List


class ConsultaRequest(BaseModel):
    id: str
    usuario: str
    password: str
    telefono: str


class ConsultaResponse(BaseModel):
    id: str
    telefono: str
    telefonos_encontrados: List[str]
    estado: str
    descripcion: str
