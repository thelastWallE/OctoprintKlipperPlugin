"""Tests for the macro log message on the OctoKlipper tab.

When a macro is run, the log line must show the full invocation — including the
values collected in the parameter dialog — so the user can see what was sent,
e.g. ``Execute Macro: M600 X=0 Y=0 Z=50``.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

JS_DIR = (
    Path(__file__).resolve().parent.parent / "octoprint_klipper" / "static" / "js"
)
KLIPPER_JS = JS_DIR / "klipper.js"
PARAM_JS = JS_DIR / "klipper_param_macro.js"

NODE = shutil.which("node")


def _send_gcode_function():
    """Return the argument list and source of ``self._sendGcode``."""
    source = KLIPPER_JS.read_text(encoding="utf-8")
    match = re.search(
        r"self\._sendGcode = function \(([^)]*)\) \{(.*?)\n    \};",
        source,
        re.DOTALL,
    )
    assert match, "self._sendGcode not found in klipper.js"
    return match.group(1), "function (%s) {%s\n    };" % (match.group(1), match.group(2))


@pytest.mark.skipif(NODE is None, reason="node is required")
def test_log_shows_the_macro_with_its_parameters(tmp_path):
    _args, body = _send_gcode_function()
    script = tmp_path / "run.js"
    script.write_text(
        """
const logged = [];
const sent = [];
const gettext = (text) => text;
const self = {
  logMessage: (timestamp, type, message) => logged.push(message),
  connectionState: { isOperational: () => true },
  showPopUp: () => {},
};
const OctoPrint = { control: { sendGcode: (lines) => sent.push(lines) } };
const _ = { each: (items, fn) => items.forEach(fn) };

const send = %s;
send(["M600 X=0 Y=0 Z=50"], "M600", ["X=0", "Y=0", "Z=50"]);
console.log(JSON.stringify(logged));
"""
        % body,
        encoding="utf-8",
    )
    result = subprocess.run(
        [NODE, str(script)], capture_output=True, text=True, check=True
    )

    assert json.loads(result.stdout) == ["Execute Macro: M600 X=0 Y=0 Z=50"]


@pytest.mark.skipif(NODE is None, reason="node is required")
def test_log_has_no_dangling_space_without_parameters(tmp_path):
    _args, body = _send_gcode_function()
    script = tmp_path / "run.js"
    script.write_text(
        """
const logged = [];
const gettext = (text) => text;
const self = {
  logMessage: (timestamp, type, message) => logged.push(message),
  connectionState: { isOperational: () => true },
  showPopUp: () => {},
};
const OctoPrint = { control: { sendGcode: () => {} } };
const _ = { each: (items, fn) => items.forEach(fn) };

const send = %s;
send(["M117 hi"], "TEST");
send(["M117 hi"], "TEST", []);
console.log(JSON.stringify(logged));
"""
        % body,
        encoding="utf-8",
    )
    result = subprocess.run(
        [NODE, str(script)], capture_output=True, text=True, check=True
    )

    assert json.loads(result.stdout) == ["Execute Macro: TEST", "Execute Macro: TEST"]


def test_param_dialog_logs_the_collected_values():
    """Both submit paths must hand the values to _sendGcode for the log."""
    source = PARAM_JS.read_text(encoding="utf-8")
    calls = re.findall(r"_sendGcode\((.*?)\);", source, re.DOTALL)

    assert calls, "_sendGcode call sites not found"
    for call in calls:
        assert call.count(",") == 2, "call without a parameter list: _sendGcode(%r)" % call
