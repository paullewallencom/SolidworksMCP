"""
SolidWorks MCP tool schemas: session
------------------------------------
Session-level tools: freeze bar, scripting, capabilities and jobs.

Split out of server.py, which had grown past 3800 lines with roughly half of
that a single list literal. The schemas are data, not behaviour: keeping them
beside the dispatch code made both harder to find.
"""

from mcp.types import Tool

TOOLS = [
    # ---- Freeze bar ----
    Tool(
        name="fix_freeze_bar",
        description="Disable the Freeze Bar and move it to the top of the "
                    "tree. Freeze Bar silently freezes new API features "
                    "(0 faces, no error). Runs automatically on connect and "
                    "before feature ops; call manually if features come out dead.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),

    # ---- Utility ----
    Tool(
        name="set_units",
        description="Set default unit for dimensions.",
        inputSchema={
            "type": "object",
            "properties": {
                "unit": {"type": "string", "enum": ["mm", "inch", "m", "cm"]}
            },
            "required": ["unit"]
        }
    ),
    Tool(
        name="execute_python",
        description="Execute custom Python synchronously. Context: 'sw' (app), "
                    "'doc' (active doc), 'automation', and helpers "
                    "com_get/typed/select_by_id2/select_by_ray/get_modeler/"
                    "detect_modal_dialog. The SW API is in METERS - convert "
                    "user units yourself (mm*0.001 or automation._units."
                    "to_meters). Use print() for output. For scripts > ~30s "
                    "use execute_python_async.",
        inputSchema={
            "type": "object",
            "properties": {"code": {"type": "string"}},
            "required": ["code"]
        }
    ),
    Tool(
        name="execute_python_async",
        description="Submit Python for BACKGROUND execution (own COM "
                    "apartment + own SW connection). Returns a job_id; poll "
                    "with get_job_result. For long scripts that would exceed "
                    "the MCP request timeout. Submission is not CAD verification. "
                    "Only job/recovery diagnostics are admitted while a worker/watchdog "
                    "is active or its outcome is unreconciled.",
        inputSchema={
            "type": "object",
            "properties": {"code": {"type": "string"}},
            "required": ["code"]
        }
    ),
    Tool(
        name="get_job_result",
        description="Get the status/result of an async job by job_id without "
                    "accessing SOLIDWORKS. Optionally wait up to 'timeout' seconds. "
                    "A timeout/blocked status does not prove the worker stopped. "
                    "Inspect worker_alive, watchdog_alive, blocks_cad_access and "
                    "recovery_required before retrying; an unreconciled outcome "
                    "must not be retried automatically.",
        inputSchema={
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "timeout": {"type": "number", "default": 0,
                            "description": "Seconds to block waiting (0 = return immediately)"}
            },
            "required": ["job_id"]
        }
    ),
    Tool(
        name="list_jobs",
        description="List async jobs, statuses, actual worker/watchdog liveness "
                    "and recovery obligations without accessing SOLIDWORKS.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
    Tool(
        name="get_recovery_inventory",
        description="Inspect durable CAD admission/recovery evidence without "
                    "accessing SolidWorks, retrying, restoring, or clearing "
                    "any outstanding recovery record. A server restart is "
                    "not proof of recovery.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
]
