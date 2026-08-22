"""
SolidWorks MCP tool schemas
---------------------------
The full tool list, grouped by family. Each module holds a plain list of
mcp.types.Tool objects and nothing else, so a schema can be found and edited
without reading the dispatch code in server.py.

MCP clients present tools in the order they are listed, so this grouping is
also the order a model sees. That order is unchanged from the single list
this replaced except for close_sketch and get_sketch_status, which now sit
with the other sketch tools instead of near the session tools at the end.
"""

from mcp.types import Tool

from .connection import TOOLS as CONNECTION_TOOLS
from .documents import TOOLS as DOCUMENTS_TOOLS
from .sketches import TOOLS as SKETCHES_TOOLS
from .features import TOOLS as FEATURES_TOOLS
from .bodies import TOOLS as BODIES_TOOLS
from .metadata import TOOLS as METADATA_TOOLS
from .solid_features import TOOLS as SOLID_FEATURES_TOOLS
from .assembly import TOOLS as ASSEMBLY_TOOLS
from .drawings import TOOLS as DRAWINGS_TOOLS
from .sheet_metal import TOOLS as SHEET_METAL_TOOLS
from .manufacturing import TOOLS as MANUFACTURING_TOOLS
from .references import TOOLS as REFERENCE_TOOLS
from .probing import TOOLS as PROBING_TOOLS
from .view import TOOLS as VIEW_TOOLS
from .session import TOOLS as SESSION_TOOLS

TOOL_SCHEMAS: list[Tool] = (
    CONNECTION_TOOLS +
    DOCUMENTS_TOOLS +
    SKETCHES_TOOLS +
    FEATURES_TOOLS +
    BODIES_TOOLS +
    METADATA_TOOLS +
    SOLID_FEATURES_TOOLS +
    ASSEMBLY_TOOLS +
    DRAWINGS_TOOLS +
    SHEET_METAL_TOOLS +
    MANUFACTURING_TOOLS +
    REFERENCE_TOOLS +
    PROBING_TOOLS +
    VIEW_TOOLS +
    SESSION_TOOLS
)

__all__ = ["TOOL_SCHEMAS"] + [
    "CONNECTION_TOOLS",
    "DOCUMENTS_TOOLS",
    "SKETCHES_TOOLS",
    "FEATURES_TOOLS",
    "BODIES_TOOLS",
    "METADATA_TOOLS",
    "SOLID_FEATURES_TOOLS",
    "ASSEMBLY_TOOLS",
    "DRAWINGS_TOOLS",
    "SHEET_METAL_TOOLS",
    "MANUFACTURING_TOOLS",
    "REFERENCE_TOOLS",
    "PROBING_TOOLS",
    "VIEW_TOOLS",
    "SESSION_TOOLS",
]
