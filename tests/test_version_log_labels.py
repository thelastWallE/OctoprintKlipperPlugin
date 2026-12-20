"""Tests for host version labels in the OctoKlipper Messages log."""
from pathlib import Path
from unittest import mock

from octoprint_klipper import KlipperPlugin

KLIPPER_JS = (
    Path(__file__).resolve().parent.parent
    / "octoprint_klipper"
    / "static"
    / "js"
    / "klipper.js"
)


def test_update_check_logs_hostversion_installed_and_available():
    source = KLIPPER_JS.read_text(encoding="utf-8")
    updater = source.split("self.checkForKlipperUpdate = function", 1)[1].split(
        "self.checkOctoKlipperUpdate = function", 1
    )[0]

    assert 'gettext("Hostversion installed:")' in updater
    assert 'gettext("Hostversion available:")' in updater
    assert "Installed Klipper Host Version:" not in updater
    assert "Available Klipper Version:" not in updater


def test_firmware_version_message_is_logged_as_hostversion_installed():
    source = KLIPPER_JS.read_text(encoding="utf-8")
    handler = source.split("self.onDataUpdaterPluginMessage = function", 1)[1].split(
        "self.shortStatus = function", 1
    )[0]

    assert 'case "version":' in handler
    assert 'gettext("Hostversion installed:")' in handler


def test_firmware_version_gcode_logs_hostversion_installed_to_file_only(plugin_self):
    plugin_self._message = ""
    with mock.patch(
        "octoprint_klipper.utils.extra.send_message"
    ) as send_message, mock.patch("octoprint_klipper.utils.logger.log_info") as log_info:
        result = KlipperPlugin.on_parse_gcode(
            plugin_self, None, "FIRMWARE_VERSION:v0.14.0-8-gf7e0207c"
        )

    assert result.startswith("FIRMWARE_VERSION:")
    assert send_message.call_args.kwargs == {
        "type": "version",
        "subtype": "firmware",
        "payload": "v0.14.0-8-gf7e0207c",
    }
    assert log_info.call_args.args[1] == "Hostversion installed: v0.14.0-8-gf7e0207c"
    assert log_info.call_args.kwargs == {"only_logging": True}
