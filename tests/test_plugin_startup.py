"""Tests for the Moonraker Connector check at OctoKlipper startup.

The connector declares itself incompatible with OctoKlipper, so the plugin
reports it once at startup instead of leaving the user with a connection panel
that no longer works.
"""
import os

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


def test_no_notice_when_the_connector_is_not_installed(plugin_self):
    plugin_self._plugin_manager.get_plugin_info.return_value = None

    KlipperPlugin._notify_about_moonraker_connector(plugin_self)

    plugin_self._plugin_manager.get_plugin_info.assert_called_once_with(
        "moonraker_connector"
    )
    plugin_self._plugin_manager.send_plugin_message.assert_not_called()
    assert plugin_self._moonraker_info is None


def test_notice_is_sent_to_clients_and_kept_for_the_ui(plugin_self):
    plugin_self._plugin_manager.get_plugin_info.return_value = {"version": "0.1.2"}
    plugin_self._identifier = "klipper"

    KlipperPlugin._notify_about_moonraker_connector(plugin_self)

    plugin_id, data = plugin_self._plugin_manager.send_plugin_message.call_args.args
    assert plugin_id == "klipper"
    assert data["type"] == "PopUp"
    assert data["subtype"] == "notice"
    assert "0.1.2" in data["payload"]
    assert plugin_self._moonraker_info == {"version": "0.1.2"}


def test_template_vars_expose_the_notice(plugin_self):
    plugin_self._moonraker_info = {"version": "0.1.2"}
    plugin_self._resolve_logpath.return_value = "C:/tmp"
    plugin_self._resolve_config_path.return_value = "C:/tmp"
    plugin_self._resolve_baseconfig.return_value = "C:/tmp"

    variables = KlipperPlugin.get_template_vars(plugin_self)

    assert "0.1.2" in variables["moonraker_notice"]
    assert variables["moonraker_notice_version"] == "0.1.2"


def test_connected_event_handles_a_payload_without_baudrate(plugin_self):
    """The Moonraker Connector reports host/port, not a serial baudrate."""
    KlipperPlugin.on_event(
        plugin_self,
        "Connected",
        {"connector": "moonraker", "host": "10.0.0.5", "port": 7125, "apikey": True},
    )

    plugin_self._notify_about_connector_responses.assert_called_once_with("moonraker")


def test_no_response_warning_for_the_serial_connector(plugin_self):
    plugin_self._connector_warning = None

    KlipperPlugin._notify_about_connector_responses(plugin_self, "serial")

    plugin_self._plugin_manager.send_plugin_message.assert_not_called()


def test_no_response_warning_for_the_moonraker_connector(plugin_self):
    """OctoKlipper reads its responses from the connector's printer log."""
    plugin_self._connector_warning = None

    KlipperPlugin._notify_about_connector_responses(plugin_self, "moonraker")

    plugin_self._plugin_manager.send_plugin_message.assert_not_called()


def test_response_warning_is_sent_for_unknown_connectors(plugin_self):
    plugin_self._identifier = "klipper"
    plugin_self._connector_warning = None

    KlipperPlugin._notify_about_connector_responses(plugin_self, "mystery")

    plugin_id, data = plugin_self._plugin_manager.send_plugin_message.call_args.args
    assert plugin_id == "klipper"
    assert data["type"] == "ConnectorWarning"
    assert data["connector"] == "mystery"
    assert "mystery" in plugin_self._connector_warning


def test_response_warning_is_not_repeated(plugin_self):
    plugin_self._identifier = "klipper"
    plugin_self._connector_warning = None

    KlipperPlugin._notify_about_connector_responses(plugin_self, "mystery")
    KlipperPlugin._notify_about_connector_responses(plugin_self, "mystery")

    plugin_self._plugin_manager.send_plugin_message.assert_called_once()
