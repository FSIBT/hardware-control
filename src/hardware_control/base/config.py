"""The configuration file of a program that uses hardware-control."""

from collections.abc import Callable
import os
from pathlib import Path
import re
import sys
import tomllib

from platformdirs import user_config_dir


class ConfigError(ValueError):
    """The configuration file has a mistake."""


def config_directory() -> Path:
    """The directory with all the settings of the user."""
    return Path(user_config_dir("hardware-control", "lbnl"))


def default_app_name() -> str:
    """The name of the running program, without its directory and extension."""
    return Path(sys.argv[0]).stem or "hardware-control"


def safe_filename(app_name: str) -> str:
    """Replace everything that could cause trouble in the name of a file."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", app_name)


def config_file(app_name: str) -> Path:
    """The configuration file of a program. It doesn't need to exist."""
    return config_directory() / f"{safe_filename(app_name)}.toml"


def load_config(app_name: str) -> dict:
    """Read the configuration file of a program.

    Returns
    -------
    dict
        The sections of the file, empty if there is no file

    Raises
    ------
    ConfigError
        If the file is not valid TOML
    """
    filename = config_file(app_name)
    try:
        return tomllib.loads(filename.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as e:  # not valid TOML or not UTF-8
        raise ConfigError(f"Cannot read {filename}: {e}") from e


def _read_section(app_name: str, name: str, allowed: set[str]) -> tuple[dict, Callable]:
    """Read a section with a directory and a maximum size of its files.

    Returns
    -------
    tuple
        The values that are in the file, and a function to create a ConfigError
    """

    def error(message):
        return ConfigError(f"{config_file(app_name)}, section [{name}]: {message}")

    section = load_config(app_name).get(name, {})
    if not isinstance(section, dict):
        raise error("this must be a section, not a value")
    if unknown := set(section) - allowed:
        raise error(f"unknown setting {', '.join(sorted(unknown))}")

    result = dict(section)
    if "directory" in result:
        if not isinstance(result["directory"], str) or not result["directory"]:
            raise error("directory must be a path in quotes")
        directory = Path(result["directory"]).expanduser()
        if not directory.is_absolute():
            raise error(f"directory must be an absolute path, not '{directory}'")
        result["directory"] = directory
    if "max_total_mb" in result:
        value = result["max_total_mb"]
        # nan is not larger than 0 and inf is not a size
        if type(value) not in (int, float) or not 0 < value < float("inf"):
            raise error("max_total_mb must be a number larger than 0")
    return result, error


def history_config(app_name: str) -> dict:
    """Read and check the section 'history' of the configuration file.

    Returns
    -------
    dict
        Only the values that are in the file: enabled, directory (a Path), and
        max_total_mb

    Raises
    ------
    ConfigError
        If the file has a mistake
    """
    allowed = {"enabled", "directory", "max_total_mb"}
    result, error = _read_section(app_name, "history", allowed)
    if not isinstance(result.get("enabled", True), bool):
        raise error("enabled must be true or false")
    return result


def logging_config(app_name: str) -> dict:
    """Read and check the section 'logging' of the configuration file.

    Returns
    -------
    dict
        Only the values that are in the file: directory (a Path),
        max_total_mb and backups

    Raises
    ------
    ConfigError
        If the file has a mistake
    """
    allowed = {"directory", "max_total_mb", "backups"}
    result, error = _read_section(app_name, "logging", allowed)
    if "backups" in result:
        if type(result["backups"]) is not int or result["backups"] < 1:
            raise error("backups must be an integer of at least 1")
    return result


def restore_config(app_name: str) -> dict:
    """Read and check the section 'restore' of the configuration file.

    Returns
    -------
    dict
        Only the values that are in the file: mode ("off", "ask", or "always"), and
        max_age_hours

    Raises
    ------
    ConfigError
        If the file has a mistake
    """
    result, error = _read_section(app_name, "restore", {"mode", "max_age_hours"})
    if result.get("mode", "off") not in ("off", "ask", "always"):
        raise error('mode must be "off", "ask", or "always"')
    age = result.get("max_age_hours", 24)
    if type(age) not in (int, float) or not 0 < age:
        raise error("max_age_hours must be a number larger than 0")
    return result


def save_restore_mode(app_name: str, mode: str) -> None:
    """Change the mode in the section 'restore', and leave the rest of the file as it is.

    Raises
    ------
    ConfigError
        If the file has a mistake, or if we cannot change only this line
    """
    old = load_config(app_name)
    filename = config_file(app_name)
    new_line = f'mode = "{mode}"'
    try:
        lines = filename.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []

    is_section = [re.match(r"\s*\[\s*restore\s*\]\s*(#.*)?$", line) for line in lines]
    if any(is_section):
        start = next(i for i, match in enumerate(is_section) if match) + 1
        for i in range(start, len(lines)):
            if lines[i].lstrip().startswith("["):
                lines.insert(start, new_line)
                break
            if re.match(r"\s*mode\s*=", lines[i]):
                lines[i] = new_line
                break
        else:
            lines.insert(start, new_line)
    else:
        lines += [*([""] if lines else []), "[restore]", new_line]
    text = "\n".join(lines) + "\n"

    expected = {**old, "restore": {**old.get("restore", {}), "mode": str(mode)}}
    try:
        is_right = tomllib.loads(text) == expected
    except tomllib.TOMLDecodeError:
        is_right = False
    if not is_right:
        raise ConfigError(
            f"Cannot change {filename}. Please write {new_line} in the section "
            "[restore] by hand"
        )
    write_file(filename, text)


def write_file(filename: Path, text: str) -> None:
    """Replace a file, so that there is always a complete one, also after a crash."""
    filename = filename.resolve()  # a link stays a link
    filename.parent.mkdir(parents=True, exist_ok=True)
    temporary = filename.with_name(filename.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    temporary.replace(filename)
