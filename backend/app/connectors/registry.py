"""Finds connectors automatically: every package in app/connectors with a connector.py
exposing CONNECTOR is registered. Packages starting with "_" (like _template) are skipped.
"""

import importlib
import pkgutil

import app.connectors as connectors_pkg
from app.connectors.base import Connector

_registry: dict[str, Connector] = {}
_discovered = False


class UnknownConnectorError(KeyError):
    pass


def register(connector: Connector) -> None:
    _registry[connector.manifest.id] = connector


def _discover() -> None:
    global _discovered
    if _discovered:
        return
    _discovered = True
    for info in pkgutil.iter_modules(connectors_pkg.__path__):
        if not info.ispkg or info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{connectors_pkg.__name__}.{info.name}.connector")
        register(module.CONNECTOR)


def get(connector_id: str) -> Connector:
    _discover()
    try:
        return _registry[connector_id]
    except KeyError:
        raise UnknownConnectorError(connector_id) from None


def find(connector_id: str) -> Connector | None:
    _discover()
    return _registry.get(connector_id)


def all_connectors() -> list[Connector]:
    _discover()
    return sorted(_registry.values(), key=lambda c: c.manifest.name)
