"""
SolidworksMCP Desktop
---------------------
A desktop chat application that drives SOLIDWORKS by talking to the
SolidworksMCP server.

The server in solidworks_mcp/ is an MCP stdio server, which means the only
thing it can talk to is an MCP client. This package is that client, plus the
agent loop and the window around it: the user types, Claude plans, the tools
run against the live SOLIDWORKS session, and every change to the model is
approved before it happens.

Nothing here reimplements CAD logic. The application owns the conversation,
the approval gate and the window; the MCP server owns SOLIDWORKS.
"""

__version__ = "0.1.0"
APP_NAME = "SolidworksMCP Desktop"
