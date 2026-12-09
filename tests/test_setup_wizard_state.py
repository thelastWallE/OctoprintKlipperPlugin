"""Tests for the Setup Wizard state built from the plugin manager."""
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
