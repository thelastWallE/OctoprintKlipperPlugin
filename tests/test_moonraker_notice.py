"""Tests for the Moonraker Connector notice shown in the web UI.

The notice must appear on every page load (users reload the page to read it),
but only once per load, so a second trigger does not stack popups.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

KLIPPER_JS = (
    Path(__file__).resolve().parent.parent
    / "octoprint_klipper"
    / "static"
    / "js"
    / "klipper.js"
)

NODE = shutil.which("node")


def _notice_function():
    source = KLIPPER_JS.read_text(encoding="utf-8")
    match = re.search(
        r"self\._showMoonrakerNotice = function \(\) \{(.*?)\n    \};",
        source,
        re.DOTALL,
    )
    assert match, "self._showMoonrakerNotice not found in klipper.js"
    return "function () {%s\n    };" % match.group(1)


def _run_notice(tmp_path, script_body):
    script = tmp_path / "run.js"
    script.write_text(
        """
const shown = [];
const gettext = (text) => text;
const _ = { escape: (text) => text };
const self = { showPopUp: (type, title, text) => shown.push(title + "|" + text) };
const $ = () => ({
  length: 1,
  attr: (name) => (name === "data-version" ? "0.1.2" : "The notice"),
});
const storage = {
  data: {},
  getItem(key) {
    return this.data[key] === undefined ? null : this.data[key];
  },
  setItem(key, value) {
    this.data[key] = value;
  },
};
const window = { localStorage: storage };

const showNotice = %s;
%s
console.log(JSON.stringify(shown));
"""
        % (_notice_function(), script_body),
        encoding="utf-8",
    )
    result = subprocess.run(
        [NODE, str(script)], capture_output=True, text=True, check=True
    )
    return json.loads(result.stdout)


@pytest.mark.skipif(NODE is None, reason="node is required")
def test_notice_is_shown_again_after_a_reload(tmp_path):
    """A remembered version must not suppress it — reloading must show it."""
    shown = _run_notice(
        tmp_path,
        'storage.data["octoklipper.moonrakerNotice"] = "0.1.2";\nshowNotice();',
    )

    assert len(shown) == 1
    assert shown[0].startswith("Moonraker Connector|The notice")


@pytest.mark.skipif(NODE is None, reason="node is required")
def test_notice_is_shown_only_once_per_page_load(tmp_path):
    shown = _run_notice(tmp_path, "showNotice();\nshowNotice();")

    assert len(shown) == 1
    assert shown[0].startswith("Moonraker Connector|The notice")
