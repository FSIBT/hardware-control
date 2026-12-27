"""CLI tool for querying and controlling hardware-control Apps.

Usage:
  hc-query get <query>... [--app=<name>] [--pid=<pid>] [--format=<fmt>]
  hc-query set <update>... [--app=<name>] [--pid=<pid>] [--format=<fmt>]
  hc-query call <command> [--app=<name>] [--pid=<pid>] [--format=<fmt>] [--] [<argument>...]
  hc-query parameters <instrument> [--app=<name>] [--pid=<pid>] [--format=<fmt>]
  hc-query config <file> [--app=<name>] [--pid=<pid>] [--format=<fmt>]
  hc-query list [--format=<fmt>]
  hc-query info [--app=<name>] [--pid=<pid>] [--format=<fmt>]
  hc-query faults [--app=<name>] [--pid=<pid>] [--format=<fmt>]
  hc-query trigger <instrument> <fault> [<assignment>...] [--app=<name>] [--pid=<pid>] [--format=<fmt>]
  hc-query clear [<id>] [--app=<name>] [--pid=<pid>] [--format=<fmt>]
  hc-query simulation <instrument> [<assignment>...] [--app=<name>] [--pid=<pid>] [--format=<fmt>]
  hc-query (-h | --help)
  hc-query --version

Commands:
  get         Query parameter values (INSTRUMENT.PARAMETER)
  set         Set parameter values (INSTRUMENT.PARAMETER=VALUE)
  call        Call a command (INSTRUMENT.COMMAND), with arguments if it has some
  parameters  List the parameters of an instrument with units and limits
  config      Execute commands from JSON config file
  list        List all running Apps
  info        Show App information

In dummy mode, and with full remote access:
  faults      List the faults that can be triggered
  trigger     Trigger a fault (KEY=VALUE for its parameters)
  clear       Clear a fault by its id, or all faults
  simulation  Show the settings, state and faults of the simulation of an
              instrument, or change settings (KEY=VALUE, as Python values)

Options:
  --app=<name>      Name of the App to connect to
  --pid=<pid>       Process ID of the App to connect to
  --format=<fmt>    Output format: table, json, markdown, csv, sheets, compact [default: table]
  -h --help         Show this help message
  --version         Show version

Examples:
  hc-query list
  hc-query info --app BeamLineControl
  hc-query get PSU1.VOLTAGE PSU2.CURRENT
  hc-query set PSU1.VOLTAGE=42.5 PSU2.CURRENT=1.2
  hc-query get PSU1.VOLTAGE --format json
  hc-query call SCOPE.SINGLE_TRIGGER
  hc-query call MOTOR.MOVE -- -2.5
  hc-query parameters PSU1
  hc-query config commands.json
  hc-query trigger caen over_current channel=0
  hc-query simulation caen "load={0: 5e6}"
  hc-query clear
"""

from collections.abc import Callable
from importlib.metadata import version
import json
import sys

from docopt import docopt

from ..remote import HardwareControlClient, discover_app, list_running_apps
from ..remote.formatters import (
    describe_arrays,
    format_compact,
    format_csv,
    format_json,
    format_markdown,
    format_sheets,
    format_table,
)


def parse_query(query_str: str) -> dict:
    """Parse query string into dict.

    Args:
        query_str: String like "INSTRUMENT.PARAMETER"

    Returns:
        Dict with instrument and parameter keys
    """
    parts = query_str.split(".", 1)
    if len(parts) != 2:
        raise ValueError(
            f"Invalid query format: '{query_str}'. Expected INSTRUMENT.PARAMETER"
        )
    return {"instrument": parts[0], "parameter": parts[1]}


def parse_update(update_str: str) -> dict:
    """Parse update string into dict.

    Args:
        update_str: String like "INSTRUMENT.PARAMETER=VALUE"

    Returns:
        Dict with instrument, parameter, and value keys
    """
    if "=" not in update_str:
        raise ValueError(
            f"Invalid update format: '{update_str}'. Expected INSTRUMENT.PARAMETER=VALUE"
        )

    parts = update_str.split("=", 1)
    query = parse_query(parts[0])
    query["value"] = parts[1]
    return query


def parse_assignments(items: list[str]) -> dict[str, str]:
    """Parse ``KEY=VALUE`` items into a dict of text values.

    Args:
        items: Strings like "channel=0"

    Returns:
        Dict of the keys to the values, as text
    """
    result = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise ValueError(f"Invalid format: '{item}'. Expected KEY=VALUE")
        result[key] = value
    return result


def format_output(data: dict, format_type: str) -> str:
    """Format response data for output.

    Args:
        data: Response dict from HardwareControlClient
        format_type: One of: table, json, markdown, csv, sheets, compact

    Returns:
        Formatted string
    """
    formatters = {
        "table": format_table,
        "json": format_json,
        "markdown": format_markdown,
        "csv": format_csv,
        "sheets": format_sheets,
        "compact": format_compact,
    }

    formatter = formatters.get(format_type)
    if not formatter:
        raise ValueError(
            f"Unknown format: {format_type}. "
            f"Valid formats: {', '.join(formatters.keys())}"
        )

    # JSON is for other programs, which can use all the values
    return formatter(data if format_type == "json" else describe_arrays(data))


def cmd_list(args: dict) -> int:
    """List all running Apps.

    Args:
        args: Parsed command-line arguments

    Returns:
        Exit code (0 for success)
    """
    apps = list_running_apps()

    if not apps:
        print("No running hardware-control Apps found")
        return 0

    # Format as response for consistency
    response = {
        "status": "success",
        "data": [
            {
                "app_name": app["app_name"],
                "pid": app["pid"],
                "birth_time": app["birth_time"],
            }
            for app in apps
        ],
    }

    output = format_output(response, args["--format"])
    print(output)
    return 0


def exit_code(response: dict) -> int:
    """Return 1 if a request, or any of its entries, failed, otherwise 0."""
    if response.get("status") == "error":
        return 1
    # an entry has a status when setting and only an error when reading
    data = response.get("data")
    entries = data if isinstance(data, list) else []
    failed = any(
        isinstance(item, dict) and ("error" in item or item.get("status") == "error")
        for item in entries
    )
    return int(failed)


def run(args: dict, request: Callable[[HardwareControlClient], dict]) -> int:
    """Connect to an App, send a request, and print the response.

    Args:
        args: Parsed command-line arguments
        request: Function that uses the client and returns the response

    Returns:
        Exit code (0 for success, 1 for error)
    """
    client = None
    try:
        pid = int(args["--pid"]) if args["--pid"] else None
        app_info = discover_app(args["--app"], pid)
        client = HardwareControlClient(
            ipc_address=app_info["ipc_address"],
            pid=app_info["pid"],
            app_name=app_info["app_name"],
        )
        response = request(client)
        print(format_output(response, args["--format"]))
        return exit_code(response)
    except (RuntimeError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"Unexpected error: {e}", file=sys.stderr)
        return 1
    finally:
        if client is not None:
            client.close()


def cmd_info(args: dict) -> int:
    """Show App information."""
    return run(args, lambda client: client.get_app_info())


def cmd_get(args: dict) -> int:
    """Query parameter values."""
    return run(
        args,
        lambda client: client.get_parameters([parse_query(q) for q in args["<query>"]]),
    )


def cmd_set(args: dict) -> int:
    """Set parameter values."""
    return run(
        args,
        lambda client: client.set_parameters(
            [parse_update(u) for u in args["<update>"]]
        ),
    )


def cmd_call(args: dict) -> int:
    """Call a command."""

    def request(client: HardwareControlClient) -> dict:
        target = parse_query(args["<command>"])
        command = {"instrument": target["instrument"], "command": target["parameter"]}
        if args["<argument>"]:
            command["args"] = args["<argument>"]
        return client.call_commands([command])

    return run(args, request)


def cmd_parameters(args: dict) -> int:
    """List the parameters of an instrument."""

    def request(client: HardwareControlClient) -> dict:
        response = client.list_parameters(args["<instrument>"])
        if response.get("status") == "error" or args["--format"] == "json":
            return response
        rows = []
        for name, info in response["parameters"].items():
            access = [w for w in ("read", "set") if info[f"can_{w}"]]
            rows.append(
                {
                    "parameter": name,
                    "access": "/".join(access),
                    "type": info["type"] or "",
                    "unit": info["unit"],
                    "minimum": "" if info["minimum"] is None else info["minimum"],
                    "maximum": "" if info["maximum"] is None else info["maximum"],
                    "choices": ", ".join(str(c) for c in info["choices"]),
                }
            )
        for name, arguments in response["commands"].items():
            row = dict.fromkeys(rows[0], "") if rows else {}
            rows.append(
                {
                    **row,
                    "parameter": f"{name}({', '.join(arguments)})",
                    "access": "call",
                }
            )
        return {**response, "data": rows}

    return run(args, request)


def cmd_faults(args: dict) -> int:
    """List the faults that can be triggered."""

    def request(client: HardwareControlClient) -> dict:
        response = client.list_faults()
        if response.get("status") == "error" or args["--format"] == "json":
            return response
        rows = [
            {
                **row,
                "parameters": ", ".join(
                    f"{name}: {allowed}" if isinstance(allowed, str) else name
                    for name, allowed in row["parameters"].items()
                ),
            }
            for row in response["data"]
        ]
        return {**response, "data": rows}

    return run(args, request)


def cmd_trigger(args: dict) -> int:
    """Trigger a fault."""
    return run(
        args,
        lambda client: client.trigger_fault(
            args["<instrument>"],
            args["<fault>"],
            parse_assignments(args["<assignment>"]),
        ),
    )


def cmd_clear(args: dict) -> int:
    """Clear a fault, or all faults."""
    return run(args, lambda client: client.clear_faults(args["<id>"]))


def cmd_simulation(args: dict) -> int:
    """Show or change the simulation of an instrument."""

    def request(client: HardwareControlClient) -> dict:
        instrument = args["<instrument>"]
        if args["<assignment>"]:
            settings = parse_assignments(args["<assignment>"])
            response = client.set_simulation(instrument, settings)
            if response.get("status") == "error":
                return response
        response = client.get_simulation(instrument)
        if response.get("status") == "error" or args["--format"] == "json":
            return response
        data = response["data"]
        # as Python text, which JSON keeps as it is, e.g. {0: 5e6}
        texts = data.get("settings_text") or {
            name: repr(value) for name, value in (data["settings"] or {}).items()
        }
        rows = [
            {"kind": "setting", "name": name, "value": text}
            for name, text in texts.items()
        ]
        rows += [
            {"kind": "state", "name": name, "value": repr(value)}
            for name, value in data["state"].items()
        ]
        rows += [
            {
                "kind": "fault",
                "name": str(row["id"]),
                "value": " ".join(
                    [row["fault"], *(f"{k}={v}" for k, v in row["parameters"].items())]
                ),
            }
            for row in data["active"]
        ]
        if data["settings"] is None:
            rows.insert(0, {"kind": "setting", "name": "", "value": "no simulator"})
        return {**response, "data": rows}

    return run(args, request)


def cmd_config(args: dict) -> int:
    """Execute commands from config file.

    Args:
        args: Parsed command-line arguments

    Returns:
        Exit code (0 for success, 1 for error)
    """
    try:
        with open(args["<file>"]) as f:
            config = json.load(f)
    except FileNotFoundError:
        print(f"Error: Config file not found: {args['<file>']}", file=sys.stderr)
        return 1
    except json.JSONDecodeError as e:
        print(f"Error: Invalid JSON in config file: {e}", file=sys.stderr)
        return 1

    def request(client: HardwareControlClient) -> dict:
        command = config.get("command")
        if command == "get_parameters":
            return client.get_parameters(config.get("queries", []))
        if command == "set_parameters":
            return client.set_parameters(config.get("updates", []))
        if command == "call_commands":
            return client.call_commands(config.get("commands", []))
        raise ValueError(f"Unknown command in config: {command}")

    return run(args, request)


def main() -> int:
    """Main entry point for hc-query CLI."""
    args = docopt(__doc__, version=f"hc-query {version('hardware-control')}")

    # Dispatch to command handler
    if args["list"]:
        return cmd_list(args)
    elif args["info"]:
        return cmd_info(args)
    elif args["get"]:
        return cmd_get(args)
    elif args["set"]:
        return cmd_set(args)
    elif args["call"]:
        return cmd_call(args)
    elif args["parameters"]:
        return cmd_parameters(args)
    elif args["config"]:
        return cmd_config(args)
    elif args["faults"]:
        return cmd_faults(args)
    elif args["trigger"]:
        return cmd_trigger(args)
    elif args["clear"]:
        return cmd_clear(args)
    elif args["simulation"]:
        return cmd_simulation(args)
    else:
        print("Error: No command specified", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
