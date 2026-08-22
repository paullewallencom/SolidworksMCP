"""
SolidWorks MCP tool schemas: connection
---------------------------------------
Connection and installation diagnostics.

Split out of server.py, which had grown past 3800 lines with roughly half of
that a single list literal. The schemas are data, not behaviour: keeping them
beside the dispatch code made both harder to find.
"""

from mcp.types import Tool

TOOLS = [
    Tool(
        name="connect_solidworks",
        description="Connect to SolidWorks (launches it if needed). Disables "
                    "the Freeze Bar and reports any modal dialog. Most other "
                    "tools auto-connect, so calling this is optional.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
    Tool(
        name="get_solidworks_info",
        description="Get SolidWorks installation information.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
    Tool(
        name="get_environment_status",
        description="Diagnostics: connection, active doc, typed makepy "
                    "module availability, freeze-bar state, modal dialog.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
]
