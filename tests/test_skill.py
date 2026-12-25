"""The code in the skill for AI assistants has to work."""

import os
from pathlib import Path
import re
import subprocess
import sys

SKILL = Path(__file__).parents[1] / "skills" / "hardware-control" / "SKILL.md"

CHECK = """
import re, sys, time
from pathlib import Path

sys.argv = ["my_program.py", "--dummy", "--console"]
program = Path("my_program.py").read_text().replace("sys.exit(app.exec())", "")
exec(compile(program, "my_program.py", "exec"))
exec(compile(Path("react.py").read_text(), "react.py", "exec"))

end = time.monotonic() + 30
while app.get_instrument_parameter("power", "watts") is None or len(data) < 2:
    assert time.monotonic() < end, "no values"
    app.processEvents()
    time.sleep(0.01)
app.close()

(filename,) = Path().glob("heater-*.sqlite")
exec(compile(Path("read.py").read_text(), "read.py", "exec"))
assert "supply:CH1_V_OUT" in table
print("finished")
"""


def test_code_of_the_skill(tmp_path):
    text = SKILL.read_text(encoding="utf-8")
    assert re.match(
        r"---\nname: hardware-control\ndescription: .{50,1024}\n---\n", text
    )
    blocks = re.findall(r"```python\n(.*?)```", text, re.DOTALL)
    names = ["my_driver.py", "my_program.py", "react.py", "read.py"]
    for name, code in zip(names, blocks, strict=True):
        (tmp_path / name).write_text(code)
    (tmp_path / "check.py").write_text(CHECK)
    directories = {
        f"XDG_{name}_HOME": str(tmp_path / name) for name in ("DATA", "CONFIG", "STATE")
    }
    result = subprocess.run(
        [sys.executable, "check.py"],
        cwd=tmp_path,
        env={**os.environ, **directories, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0 and "finished" in result.stdout, output
    assert "ERROR" not in output and "Traceback" not in output, output


def test_commands_of_the_skill():
    text = SKILL.read_text(encoding="utf-8")
    commands = re.findall(r'uv run python -c "(.*)"', text)
    assert len(commands) == 2
    for command in commands:
        subprocess.run([sys.executable, "-c", command], check=True, timeout=60)
