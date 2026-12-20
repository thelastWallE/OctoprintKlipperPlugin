"""Tests for surfacing klippy.log errors in the OctoKlipper Messages log.

The Klippy Log pane already polls the tail of ``klippy.log``. New error lines
from that tail should also be written to the Messages log so users see the
actual cause (e.g. ``mcu 'mcu': Unable to open serial port``) instead of only
OctoPrint's generic "Printer is not ready" message.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

JS_DIR = Path(__file__).resolve().parent.parent / "octoprint_klipper" / "static" / "js"
KLIPPER_JS = JS_DIR / "klipper.js"
NODE = shutil.which("node")

SAMPLE_ERROR = (
    "mcu 'mcu': Unable to open serial port: [Errno 2] could not open port "
    "/dev/serial/by-id/usb-Klipper_stm32f103xe_35FFD3053043553511602351-if00: "
    "[Errno 2] No such file or directory: "
    "'/dev/serial/by-id/usb-Klipper_stm32f103xe_35FFD3053043553511602351-if00'"
)


def _function_source(name):
    source = KLIPPER_JS.read_text(encoding="utf-8")
    match = re.search(
        r"self\." + re.escape(name) + r" = function \(([^)]*)\) \{(.*?)\n    \};",
        source,
        re.DOTALL,
    )
    assert match, "self.%s not found in klipper.js" % name
    return "function (%s) {%s\n    };" % (match.group(1), match.group(2))


def _run_node(tmp_path, source):
    script = tmp_path / "run.js"
    script.write_text(source, encoding="utf-8")
    result = subprocess.run(
        [NODE, str(script)], capture_output=True, text=True, check=True
    )
    return json.loads(result.stdout)


@pytest.mark.skipif(NODE is None, reason="node is required")
def test_only_new_klippy_log_error_lines_are_logged(tmp_path):
    """New Klipper errors reach the Messages log once, without duplicate spam."""
    script = """
const _ = {
  each: (items, fn) => items.forEach(fn),
  escape: (value) =>
    value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"),
};
const logged = [];
const self = {
  _klippyLogTailLines: [],
  logMessage: (...args) => logged.push(args),
};
self._klippyLogNewLines = %s;
self._isKlippyLogErrorLine = %s;
const forward = %s;
const sample = [
  " mcu 'mcu': Starting serial connect",
  %s,
  "Stats 12.5 mcu: bytes_write=10 bytes_invalid=0",
];
forward(sample);
forward(sample);
forward(sample.slice(1).concat(["mcu 'mcu': Unable to connect"]));
forward(
  sample.slice(2).concat([
    "mcu 'mcu': Unable to connect",
    "mcu 'mcu': Shutdown due to M112 command",
  ])
);
console.log(JSON.stringify(logged));
""" % (
        _function_source("_klippyLogNewLines"),
        _function_source("_isKlippyLogErrorLine"),
        _function_source("_forwardNewKlippyLogErrors"),
        json.dumps(SAMPLE_ERROR),
    )

    logged = _run_node(tmp_path, script)

    assert [entry[2] for entry in logged] == [
        SAMPLE_ERROR,
        "mcu 'mcu': Unable to connect",
        "mcu 'mcu': Shutdown due to M112 command",
    ]
    assert all(entry[:2] == [None, "error"] for entry in logged)
    assert all(entry[3] is False for entry in logged)


@pytest.mark.skipif(NODE is None, reason="node is required")
def test_klippy_log_error_lines_are_html_escaped(tmp_path):
    script = """
const _ = {
  each: (items, fn) => items.forEach(fn),
  escape: (value) =>
    value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"),
};
const logged = [];
const self = {
  _klippyLogTailLines: [],
  logMessage: (...args) => logged.push(args),
};
self._klippyLogNewLines = %s;
self._isKlippyLogErrorLine = %s;
const forward = %s;
forward(["mcu 'mcu': Unable to open port <serial>"]);
console.log(JSON.stringify(logged));
""" % (
        _function_source("_klippyLogNewLines"),
        _function_source("_isKlippyLogErrorLine"),
        _function_source("_forwardNewKlippyLogErrors"),
    )

    logged = _run_node(tmp_path, script)

    assert logged[0][2] == "mcu 'mcu': Unable to open port &lt;serial&gt;"


@pytest.mark.skipif(NODE is None, reason="node is required")
def test_klippy_log_errors_do_not_raise_a_second_popup(tmp_path):
    script = """
const _ = {
  each: (items, fn) => items.forEach(fn),
  escape: (value) => value,
};
const popups = [];
const plain = [];
const log = [];
const plainLogLines = () => plain;
plainLogLines.push = (...args) => plain.push(...args);
plainLogLines.shift = () => plain.shift();
const logLines = () => log;
logLines.push = (...args) => log.push(...args);
logLines.shift = () => log.shift();
const self = {
  settings: {
    settings: {
      plugins: {
        klipper: { configuration: { hide_error_popups: () => false } },
      },
    },
  },
  showPopUp: (...args) => popups.push(args),
  plainLogLines,
  log: logLines,
  updateOutput: () => {},
};
const logMessage = %s;
logMessage("12:00:00", "error", "mcu error", false);
logMessage("12:00:01", "error", "other error");
console.log(JSON.stringify({ popups, logs: log }));
""" % _function_source("logMessage")

    result = _run_node(tmp_path, script)

    assert len(result["popups"]) == 1
    assert result["popups"][0][2] == "other error"
    assert [entry["msg"] for entry in result["logs"]] == [
        "mcu error",
        "other error",
    ]


def test_klippy_log_tail_forwards_lines_to_the_messages_log():
    source = KLIPPER_JS.read_text(encoding="utf-8")

    refresh = source.split("self.refreshKlippyLog = function", 1)[1].split(
        "self._simpleApiCommand = function", 1
    )[0]
    assert "self._forwardNewKlippyLogErrors(lines);" in refresh
