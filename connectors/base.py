"""Contrato común. Una fuente nueva es una clase con estos métodos, registrada en connectors/__init__.py."""
from dataclasses import dataclass, field


@dataclass
class Documento:
    """Un original descargado, listo para archivarse e interpretarse."""
    tipo: str
    nombre: str
    url: str
    contenido: bytes
    extension: str
    parametros: dict = field(default_factory=dict)


@dataclass
class Fallo:
    """Un documento que no se pudo obtener; el resto de la entidad continúa."""
    mensaje: str


class Conector:
    fuente = ""
    metodo = ""

    def entidades(self, con):
        """Lista de (nombre legible, objeto) sobre los que se trabaja."""
        raise NotImplementedError

    def extraer(self, con, entidad, historico):
        """Genera Documento o Fallo. Solo pide lo nuevo, salvo que historico sea True."""
        raise NotImplementedError

    def interpretar(self, tipo, parametros, contenido):
        """Convierte un original en [(tabla, fila)]. No usa internet: permite reprocesar."""
        raise NotImplementedError

    def antes_de_publicar(self, con, documento):
        """Se ejecuta en la misma transacción, justo antes de publicar un documento."""

    def al_terminar(self, con):
        """Ajustes posteriores a la publicación."""
