"""Tests for the Moonraker Connector check at OctoKlipper startup.

The connector declares itself incompatible with OctoKlipper, so the plugin
reports it once at startup instead of leaving the user with a connection panel
that no longer works.
"""
import os
from unittest import mock

from octoprint_klipper import KlipperPlugin


def test_on_after_startup_checks_for_the_connector(plugin_self):
    KlipperPlugin.on_after_startup(plugin_self)

    plugin_self._notify_about_moonraker_connector.assert_called_once_with()


def test_on_after_startup_expands_a_tilde_port(plugin_self):
    """OctoPrint's glob.glob() does not expand ~, so a tilde path is useless."""
    expanded = os.path.expanduser("~/printer_data/comms/klippy.serial")
    plugin_self._settings.get.return_value = "~/printer_data/comms/klippy.serial"
    plugin_self._settings.global_get.return_value = [
        "~/printer_data/comms/klippy.serial"
    ]
    plugin_self._additional_ports_path = lambda: [
        "plugins",
        "serial_connector",
        "additionalPorts",
    ]

    KlipperPlugin.on_after_startup(plugin_self)

    plugin_self._settings.set.assert_any_call(["connection", "port"], expanded)
    plugin_self._settings.global_set.assert_any_call(
        ["plugins", "serial_connector", "additionalPorts"], [expanded]
    )


def test_on_after_startup_leaves_serial_ports_alone_on_a_connector_setup(plugin_self):
    """A connector has no virtual serial port; registering one adds a dead entry."""
    plugin_self._settings.global_get.side_effect = lambda path: (
        {"connector": "moonraker", "parameters": {"host": "10.0.0.5"}}
        if list(path) == ["printerConnection", "preferred"]
        else []
    )
    plugin_self._settings.get.return_value = "~/printer_data/comms/klippy.serial"

    KlipperPlugin.on_after_startup(plugin_self)

    plugin_self._settings.set.assert_not_called()
    plugin_self._settings.global_set.assert_not_called()


def test_no_notice_when_the_connector_is_not_installed(plugin_self):
    plugin_self._plugin_manager.get_plugin_info.return_value = None

    KlipperPlugin._notify_about_moonraker_connector(plugin_self)

    plugin_self._plugin_manager.get_plugin_info.assert_called_once_with(
        "moonraker_connector"
    )
    plugin_self._plugin_manager.send_plugin_message.assert_not_called()


def test_notice_is_sent_to_clients_and_kept_for_the_ui(plugin_self):
    plugin_self._plugin_manager.get_plugin_info.return_value = {"version": "0.1.2"}
    plugin_self._identifier = "klipper"

    KlipperPlugin._notify_about_moonraker_connector(plugin_self)

    plugin_id, data = plugin_self._plugin_manager.send_plugin_message.call_args.args
    assert plugin_id == "klipper"
    assert data["type"] == "PopUp"
    assert data["subtype"] == "notice"
    assert "0.1.2" in data["payload"]


def test_template_vars_expose_the_notice(plugin_self):
    plugin_self._plugin_manager.get_plugin_info.return_value = {"version": "0.1.2"}
    plugin_self._resolve_logpath.return_value = "C:/tmp"
    plugin_self._resolve_config_path.return_value = "C:/tmp"
    plugin_self._resolve_baseconfig.return_value = "C:/tmp"

    variables = KlipperPlugin.get_template_vars(plugin_self)

    assert "0.1.2" in variables["moonraker_notice"]
    assert variables["moonraker_notice_version"] == "0.1.2"


def test_template_vars_look_up_the_connector_instead_of_a_cached_none(plugin_self):
    """The connector can be installed after OctoKlipper started.

    ``on_after_startup`` only snapshots the plugin info; the template vars are
    rendered per page, so a startup-time ``None`` must not hide the notice for
    the rest of the process.
    """
    plugin_self._plugin_manager.get_plugin_info.return_value = {"version": "0.1.2"}
    plugin_self._resolve_logpath.return_value = "C:/tmp"
    plugin_self._resolve_config_path.return_value = "C:/tmp"
    plugin_self._resolve_baseconfig.return_value = "C:/tmp"

    variables = KlipperPlugin.get_template_vars(plugin_self)

    plugin_self._plugin_manager.get_plugin_info.assert_called_with(
        "moonraker_connector"
    )
    assert "0.1.2" in variables["moonraker_notice"]


def test_template_vars_drop_the_notice_when_the_connector_is_gone(plugin_self):
    """A stale startup snapshot must not keep a removed connector noticed."""
    plugin_self._plugin_manager.get_plugin_info.return_value = None
    plugin_self._resolve_logpath.return_value = "C:/tmp"
    plugin_self._resolve_config_path.return_value = "C:/tmp"
    plugin_self._resolve_baseconfig.return_value = "C:/tmp"

    variables = KlipperPlugin.get_template_vars(plugin_self)

    assert variables["moonraker_notice"] is None
    assert variables["moonraker_notice_version"] is None


def test_connected_event_handles_a_payload_without_baudrate(plugin_self):
    """The Moonraker Connector reports host/port, not a serial baudrate."""
    with mock.patch("octoprint_klipper.logger.log_info") as log_info:
        KlipperPlugin.on_event(
            plugin_self,
            "Connected",
            {
                "connector": "moonraker",
                "host": "10.0.0.5",
                "port": 7125,
                "apikey": True,
            },
        )

    assert "10.0.0.5:7125" in log_info.call_args.args[1]


def test_connected_event_sends_no_connector_warning(plugin_self):
    """Every connector logs its gcode, so no connector is unverified."""
    KlipperPlugin.on_event(
        plugin_self, "Connected", {"connector": "mystery", "host": "h", "port": 1}
    )

    plugin_self._plugin_manager.send_plugin_message.assert_not_called()
