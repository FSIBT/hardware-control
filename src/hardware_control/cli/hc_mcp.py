"""MCP server for hardware-control Apps.

Provides LLM access to hardware-control Apps via the Model Context Protocol (MCP).

The App decides what is allowed: remote access needs to be turned on in the App
and its token, if it has one, needs to be set in the HC_TOKEN environment variable.

Usage:
  hc-mcp [--app=<name>] [--pid=<pid>]
  hc-mcp (-h | --help)
  hc-mcp --version

Options:
  --app=<name>      Name of the App to connect to
  --pid=<pid>       Process ID of the App to connect to
  -h --help         Show this help message
  --version         Show version
"""

import asyncio
import json
import sys
import threading
import traceback
from importlib.metadata import version
from typing import Any

from docopt import docopt

try:
    from mcp import types
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
except ImportError:
    print(
        "Error: MCP package not installed. Install with: pip install 'hardware-control[mcp]'",
        file=sys.stderr,
    )
    sys.exit(1)

from ..remote import HardwareControlClient, discover_app
from ..remote.formatters import describe_arrays

VALUE_SCHEMA = {"type": ["string", "number", "boolean"]}
INSTRUMENT_SCHEMA = {"type": "string", "description": "Instrument name"}


def schema(properties: dict | None = None, optional: dict | None = None) -> dict:
    """Create the input schema of a tool."""
    properties = properties or {}
    return {
        "type": "object",
        "properties": {**properties, **(optional or {})},
        "required": list(properties),
    }


def list_schema(
    name: str, description: str, properties: dict, optional: dict | None = None
) -> dict:
    """Create the input schema of a tool that takes a list of objects."""
    items = schema(properties, optional)
    return schema({name: {"type": "array", "description": description, "items": items}})


READ_ANNOTATIONS = types.ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITE_ANNOTATIONS = types.ToolAnnotations(
    read_only_hint=False, destructive_hint=True, open_world_hint=True
)

STATUS_TOOL = types.Tool(
    name="get_access_status",
    description=(
        "Show the access mode of the App: off, read-only or full, and whether it "
        "runs in dummy mode (simulated instruments). Only a person at the App can "
        "change the access mode."
    ),
    input_schema=schema(),
    annotations=READ_ANNOTATIONS,
)
READ_TOOLS = [
    types.Tool(
        name="list_instruments",
        description="List all instruments in the App.",
        input_schema=schema(),
        annotations=READ_ANNOTATIONS,
    ),
    types.Tool(
        name="list_parameters",
        description=(
            "List the parameters and commands of an instrument, with the type, unit, "
            "limits and choices of each parameter and the arguments of each command."
        ),
        input_schema=schema({"instrument": INSTRUMENT_SCHEMA}),
        annotations=READ_ANNOTATIONS,
    ),
    types.Tool(
        name="get_parameters",
        description="Get the last values read from instruments. Values can be null if nothing was read yet.",
        input_schema=list_schema(
            "queries",
            "Parameters to read",
            {
                "instrument": INSTRUMENT_SCHEMA,
                "parameter": {"type": "string", "description": "Parameter name"},
            },
        ),
        annotations=READ_ANNOTATIONS,
    ),
]
REAL = "real hardware"
SIMULATED = "simulated instruments (the App runs in dummy mode)"


def write_tools(dummy: bool) -> list[types.Tool]:
    """The tools that change values, which say whether the hardware is real."""
    target = SIMULATED if dummy else REAL
    return [
        types.Tool(
            name="set_parameters",
            description=(
                f"Set parameters on {target}. Each entry reports success (the "
                "instrument driver sent it without an error; most instruments don't "
                "confirm a value, so read it back), deferred (e.g. ramping), replaced "
                "(by a newer value) or error with the reason."
            ),
            input_schema=list_schema(
                "updates",
                "Parameters to set",
                {
                    "instrument": INSTRUMENT_SCHEMA,
                    "parameter": {"type": "string", "description": "Parameter name"},
                    "value": VALUE_SCHEMA,
                },
            ),
            annotations=WRITE_ANNOTATIONS,
        ),
        types.Tool(
            name="call_commands",
            description=(
                f"Call commands on {target}. Each entry reports success or error."
            ),
            input_schema=list_schema(
                "commands",
                "Commands to call",
                {
                    "instrument": INSTRUMENT_SCHEMA,
                    "command": {"type": "string", "description": "Command name"},
                },
                {
                    "args": {
                        "type": "array",
                        "description": "The arguments, for a command that has some",
                        "items": VALUE_SCHEMA,
                    }
                },
            ),
            annotations=WRITE_ANNOTATIONS,
        ),
    ]


SIMULATION_ANNOTATIONS = types.ToolAnnotations(
    read_only_hint=False, destructive_hint=False, open_world_hint=False
)
SIMULATION_TOOLS = [
    types.Tool(
        name="list_faults",
        description=(
            "List the faults of the simulated instruments that can be triggered, "
            "with their parameters (the choices, or the type) and descriptions."
        ),
        input_schema=schema(),
        annotations=READ_ANNOTATIONS,
    ),
    types.Tool(
        name="trigger_fault",
        description=(
            "Trigger a fault of a simulated instrument, e.g. to test how the "
            "program reacts. Returns its id; it stays active until cleared."
        ),
        input_schema=schema(
            {
                "instrument": INSTRUMENT_SCHEMA,
                "fault": {"type": "string", "description": "Fault name"},
            },
            {
                "parameters": {
                    "type": "object",
                    "description": 'The parameters of the fault, e.g. {"channel": 0}',
                }
            },
        ),
        annotations=SIMULATION_ANNOTATIONS,
    ),
    types.Tool(
        name="clear_faults",
        description="Clear a fault by its id, or all faults without an id.",
        input_schema=schema(
            optional={"id": {"type": "integer", "description": "Fault id"}}
        ),
        annotations=SIMULATION_ANNOTATIONS,
    ),
    types.Tool(
        name="get_simulation",
        description=(
            "Get the settings and the inner state of the simulator of an "
            "instrument, and its active faults. settings is null without a simulator; "
            "settings_text has each setting as Python text, e.g. {0: 5e6}, which JSON "
            "cannot keep."
        ),
        input_schema=schema({"instrument": INSTRUMENT_SCHEMA}),
        annotations=READ_ANNOTATIONS,
    ),
    types.Tool(
        name="set_simulation",
        description=(
            "Change settings of the simulator of an instrument. A value can be "
            'given as Python text, e.g. {"load": "{0: 5e6}"} for a dict with '
            "number keys."
        ),
        input_schema=schema(
            {
                "instrument": INSTRUMENT_SCHEMA,
                "settings": {"type": "object", "description": "Settings to change"},
            }
        ),
        annotations=SIMULATION_ANNOTATIONS,
    ),
]


def tools_for_mode(mode: str | None, dummy: bool = False) -> list[types.Tool]:
    """List the tools that the access mode allows; the simulation needs dummy mode."""
    if mode == "read-only":
        return [STATUS_TOOL, *READ_TOOLS]
    if mode == "full":
        simulation = SIMULATION_TOOLS if dummy else []
        return [STATUS_TOOL, *READ_TOOLS, *write_tools(dummy), *simulation]
    return [STATUS_TOOL]


def call_client(client: HardwareControlClient, name: str, arguments: dict) -> dict:
    """Run a tool with the client and return the response of the App."""
    if name == "get_access_status":
        return client.get_access_info()
    if name == "list_instruments":
        return client.list_instruments()
    if name == "list_parameters":
        return client.list_parameters(arguments.get("instrument"))
    if name == "get_parameters":
        return client.get_parameters(arguments.get("queries", []))
    if name == "set_parameters":
        return client.set_parameters(arguments.get("updates", []))
    if name == "call_commands":
        return client.call_commands(arguments.get("commands", []))
    if name == "list_faults":
        return client.list_faults()
    if name == "trigger_fault":
        return client.trigger_fault(
            arguments.get("instrument"),
            arguments.get("fault"),
            arguments.get("parameters") or {},
        )
    if name == "clear_faults":
        return client.clear_faults(arguments.get("id"))
    if name == "get_simulation":
        return client.get_simulation(arguments.get("instrument"))
    if name == "set_simulation":
        return client.set_simulation(
            arguments.get("instrument"), arguments.get("settings") or {}
        )
    return {"status": "error", "message": f"Unknown tool: {name}"}


def create_server(client: HardwareControlClient) -> Server:
    """Create the MCP server for a client that is connected to an App.

    The App enforces the access mode for each request, the list of tools only
    keeps the LLM from trying what will be refused.
    """
    # a ZMQ socket cannot be used by two threads at the same time
    lock = threading.Lock()

    def request(function, *args) -> Any:
        with lock:
            return function(*args)

    async def in_thread(function, *args) -> Any:
        return await asyncio.to_thread(request, function, *args)

    async def list_tools(ctx, params) -> types.ListToolsResult:
        """List the available tools, which can change with the access mode."""
        try:
            response = await in_thread(client.get_access_info)
            mode = response["data"]["access_mode"]
            # an App before 5.1 does not say; it has no simulation then
            dummy = response["data"].get("dummy") is True
        except (RuntimeError, KeyError, TypeError, AttributeError):
            mode, dummy = None, False
        return types.ListToolsResult(tools=tools_for_mode(mode, dummy))

    async def call_tool(ctx, params) -> types.CallToolResult:
        """Run a tool and return the response of the App as JSON."""
        try:
            response = await in_thread(
                call_client, client, params.name, params.arguments or {}
            )
            response = describe_arrays(response)
        except RuntimeError as e:
            response = {"status": "error", "message": str(e)}

        entries = response.get("data")
        failed = response.get("status") == "error" or (
            isinstance(entries, list)
            and any(isinstance(e, dict) and "error" in e for e in entries)
        )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(response))],
            structured_content=response,
            is_error=failed,
        )

    return Server(
        "hardware-control",
        version=version("hardware-control"),
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


async def run_server(server: Server) -> None:
    """Run MCP server over stdio."""
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream, write_stream, server.create_initialization_options()
        )


def main() -> int:
    """Main entry point for hc-mcp server."""
    args = docopt(__doc__, version=f"hc-mcp {version('hardware-control')}")

    client = None
    try:
        pid = int(args["--pid"]) if args["--pid"] else None
        app_info = discover_app(args["--app"], pid)

        client = HardwareControlClient(
            ipc_address=app_info["ipc_address"],
            pid=app_info["pid"],
            app_name=app_info["app_name"],
        )

        asyncio.run(run_server(create_server(client)))
        return 0

    except ExceptionGroup as e:
        print("Unexpected error: unhandled errors in a TaskGroup", file=sys.stderr)
        for idx, sub in enumerate(e.exceptions, start=1):
            print(f"\nSub-exception {idx}:", file=sys.stderr)
            traceback.print_exception(sub, file=sys.stderr)
        return 1
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    finally:
        if client:
            client.close()


if __name__ == "__main__":
    sys.exit(main())
