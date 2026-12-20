"""Tests for the Setup Wizard state built from the plugin manager."""
import json

from octoprint_klipper import KlipperPlugin
from octoprint_klipper.modules import SetupWizard


class _PluginInfo:
    """Attribute-based PluginInfo, like OctoPrint 2.0's (no dict access)."""

    def __init__(self, version):
        self.version = version


def _stub_environment(plugin_self, moonraker_info):
    plugin_self._resolve_config_path = lambda: "/klipper_configs"
    plugin_self._resolve_baseconfig = lambda: "/klipper_configs/printer.cfg"
    plugin_self._additional_ports_path = lambda: [
        "plugins",
        "serial_connector",
        "additionalPorts",
    ]
    plugin_self._serial_port_candidates = lambda: []
    plugin_self._klipper_service_state = lambda: "unknown"
    plugin_self._get_error_handling = lambda: "cancel"
    plugin_self._settings.get.return_value = "/tmp/printer"
    plugin_self._settings.global_get.return_value = ["/tmp/printer"]
    plugin_self._settings.get_boolean.return_value = False
    plugin_self._plugin_manager.get_plugin_info.return_value = moonraker_info


def test_looks_up_the_connector_plugin_by_entry_point_name(plugin_self):
    """OctoPrint keys plugins by entry point name (``moonraker_connector``).

    The connector itself is called ``moonraker``; that value is never a valid
    argument for ``get_plugin_info``, so using it silently reports the plugin
    as missing.
    """
    _stub_environment(plugin_self, _PluginInfo("0.1.1"))

    state = KlipperPlugin._get_setup_wizard_state(plugin_self)

    plugin_self._plugin_manager.get_plugin_info.assert_called_once_with(
        "moonraker_connector"
    )
    assert state["moonraker"]["installed"] is True
    assert state["moonraker"]["version"] == "0.1.1"


def test_missing_connector_plugin_is_reported_as_not_installed(plugin_self):
    _stub_environment(plugin_self, None)

    state = KlipperPlugin._get_setup_wizard_state(plugin_self)

    assert state["moonraker"]["installed"] is False
    assert state["moonraker"]["version"] is None


def test_reports_the_connector_name_for_the_connection_check(plugin_self):
    """The frontend compares this with OctoPrint's preferred connector."""
    _stub_environment(plugin_self, None)

    state = KlipperPlugin._get_setup_wizard_state(plugin_self)

    assert state["moonraker"]["connector"] == "moonraker"


def test_connection_info_comes_from_the_connection_settings(plugin_self):
    _stub_environment(plugin_self, None)
    plugin_self._settings.global_get.side_effect = lambda path: {
        ("printerConnection", "preferred"): {
            "connector": "moonraker",
            "parameters": {"host": "10.0.0.5", "port": 7125, "apikey": "secret-key"},
        }
    }.get(tuple(path))
    plugin_self._printer.connection_state = {"state": "Offline"}

    state = KlipperPlugin._get_setup_wizard_state(plugin_self)

    connection = state["connection"]
    assert connection["connector"] == "moonraker"
    assert connection["host"] == "10.0.0.5"
    assert connection["port"] == 7125
    assert connection["apikey_set"] is True
    assert connection["connected"] is False
    assert "secret-key" not in json.dumps(state)


def test_connection_info_shows_the_live_target_while_connected(plugin_self):
    _stub_environment(plugin_self, None)
    plugin_self._settings.global_get.side_effect = lambda path: {
        ("printerConnection", "preferred"): {
            "connector": "moonraker",
            "parameters": {"host": "10.0.0.5", "port": 7125},
        }
    }.get(tuple(path))
    plugin_self._printer.connection_state = {
        "connector": "moonraker",
        "host": "10.0.0.9",
        "port": 7125,
        "apikey": True,
        "state": "Operational",
    }

    state = KlipperPlugin._get_setup_wizard_state(plugin_self)

    connection = state["connection"]
    assert connection["host"] == "10.0.0.9"
    assert connection["connected"] is True
    assert connection["state"] == "Operational"


def test_serial_connection_verifies_with_the_serial_handshake(plugin_self):
    _stub_environment(plugin_self, None)

    state = KlipperPlugin._get_setup_wizard_state(plugin_self)

    assert state["connection"]["uses_serial"] is True
    assert state["expected_status_response"] == SetupWizard.EXPECTED_STATUS_ERROR


def test_a_connector_connection_verifies_with_a_logged_response(plugin_self):
    """The connector never logs the serial handshake, so matching it would time out."""
    _stub_environment(plugin_self, None)
    plugin_self._settings.global_get.side_effect = lambda path: {
        ("printerConnection", "preferred"): {
            "connector": "moonraker",
            "parameters": {"host": "10.0.0.5", "port": 7125},
        }
    }.get(tuple(path))
    plugin_self._printer.connection_state = {"state": "Offline"}

    state = KlipperPlugin._get_setup_wizard_state(plugin_self)

    assert state["connection"]["uses_serial"] is False
    assert state["expected_status_response"] == "<<< "


def test_reports_a_dangling_klipper_symlink_as_a_warning(plugin_self, monkeypatch):
    """klippy.serial is a symlink to a pty that only exists while Klipper runs."""
    port = "/home/sven/printer_data/comms/klippy.serial"
    _stub_environment(plugin_self, None)
    plugin_self._settings.get.return_value = port
    plugin_self._settings.global_get.return_value = [port]
    monkeypatch.setattr(
        SetupWizard,
        "serial_port_state",
        lambda value: SetupWizard.describe_serial_port(
            port, exists=False, is_symlink=True, target="/dev/pts/0"
        ),
    )

    state = KlipperPlugin._get_setup_wizard_state(plugin_self)

    serial = state["serial"]
    assert serial["port_dangling"] is True
    assert serial["port_target"] == "/dev/pts/0"
    assert serial["port_exists"] is False
    assert serial["check"]["status"] == "warning"
    assert serial["check"]["target"] == "/dev/pts/0"
