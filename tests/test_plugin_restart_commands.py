"""Restart commands must handle sudo-protected service restarts and work in Klipper's error state.

The service restart can need a sudo password, which OctoPrint's system command
shell cannot prompt for. Host and Firmware restarts must also work while Klipper
is in its error state (e.g. after "mcu 'mcu': Unable to connect"), when
OctoPrint's ``/api/printer/command`` refuses to send anything (409).
"""
from pathlib import Path
from unittest import mock

import pytest
from octoprint.access.permissions import Permissions

from octoprint_klipper import KlipperPlugin

ROOT = Path(__file__).resolve().parent.parent
TAB = ROOT / "octoprint_klipper" / "templates" / "klipper_tab_main.jinja2"
SETTINGS = ROOT / "octoprint_klipper" / "templates" / "klipper_settings_dialog.jinja2"
JS = ROOT / "octoprint_klipper" / "static" / "js" / "klipper.js"
CLIENT_JS = ROOT / "octoprint_klipper" / "static" / "clientjs" / "klipper.js"


def _allow_permission():
    return mock.patch.object(
        type(Permissions.PLUGIN_KLIPPER_CONFIG), "can", lambda self: True
    )


def _jsonify_to_dict():
    return mock.patch("octoprint_klipper.flask.jsonify", side_effect=lambda **kw: kw)


def _route_jsonify():
    return mock.patch(
        "octoprint_klipper.flask.jsonify",
        side_effect=lambda value=None, **kw: value if value is not None else kw,
    )


def _request_json(data):
    request = mock.MagicMock()
    request.json = data
    request.get_json.return_value = data
    return mock.patch("octoprint_klipper.flask.request", request)


def _restart_settings(plugin_self, restart_type, command):
    setting_keys = {
        "HOST": "restart_host_command",
        "FIRMWARE": "restart_firmware_command",
        "SYSTEMCOMMAND": "restart_service_system_command",
    }

    def get(keys):
        if keys == ["configuration", "reload_used"]:
            return restart_type
        if keys == ["configuration", setting_keys[restart_type]]:
            return command
        raise AssertionError("unexpected settings lookup: {!r}".format(keys))

    plugin_self._settings.get.side_effect = get


@pytest.mark.parametrize(
    "restart_type, command",
    [
        ("HOST", "RESTART"),
        ("FIRMWARE", "FIRMWARE_RESTART"),
        ("SYSTEMCOMMAND", "sudo service klipper restart"),
    ],
)
def test_the_system_menu_restart_uses_the_selected_restart_command(
    plugin_self, restart_type, command
):
    _restart_settings(plugin_self, restart_type, command)

    commands = KlipperPlugin.get_additional_commands(plugin_self)

    assert commands[0]["command"] == command
    assert command in commands[0]["confirm"]


def test_the_system_menu_restart_falls_back_to_host_when_type_is_unset(plugin_self):
    plugin_self._settings.get.side_effect = lambda keys: {
        ("configuration", "reload_used"): None,
        ("configuration", "restart_host_command"): "RESTART",
    }[tuple(keys)]

    commands = KlipperPlugin.get_additional_commands(plugin_self)

    assert commands[0]["command"] == "RESTART"


def test_firmware_restart_uses_the_configured_command(plugin_self):
    plugin_self._settings.get.return_value = "FIRMWARE_RESTART"

    with _allow_permission(), _jsonify_to_dict():
        result = KlipperPlugin._send_restart_command(plugin_self, "FIRMWARE")

    plugin_self._settings.get.assert_called_once_with(
        ["configuration", "restart_firmware_command"]
    )
    plugin_self._printer.commands.assert_called_once_with("FIRMWARE_RESTART")
    assert result == {"status": "ok", "command": "FIRMWARE_RESTART"}


def test_host_restart_uses_the_configured_command(plugin_self):
    plugin_self._settings.get.return_value = "RESTART"

    with _allow_permission(), _jsonify_to_dict():
        KlipperPlugin._send_restart_command(plugin_self, "HOST")

    plugin_self._settings.get.assert_called_once_with(
        ["configuration", "restart_host_command"]
    )
    plugin_self._printer.commands.assert_called_once_with("RESTART")


def test_unknown_restart_type_is_rejected(plugin_self):
    with _allow_permission(), _jsonify_to_dict():
        result = KlipperPlugin._send_restart_command(plugin_self, "REBOOT")

    plugin_self._printer.commands.assert_not_called()
    assert result["status"] == "error"


def test_an_empty_command_is_reported_instead_of_sent(plugin_self):
    plugin_self._settings.get.return_value = ""

    with _allow_permission(), _jsonify_to_dict():
        result = KlipperPlugin._send_restart_command(plugin_self, "FIRMWARE")

    plugin_self._printer.commands.assert_not_called()
    assert result["status"] == "error"


def test_restart_requires_the_plugin_config_permission(plugin_self):
    with mock.patch.object(
        type(Permissions.PLUGIN_KLIPPER_CONFIG), "can", lambda self: False
    ), mock.patch("octoprint_klipper.flask.abort", side_effect=RuntimeError("403")):
        with pytest.raises(RuntimeError):
            KlipperPlugin._send_restart_command(plugin_self, "FIRMWARE")

    plugin_self._printer.commands.assert_not_called()


def test_the_api_command_is_whitelisted(plugin_self):
    assert "restartPrinter" in KlipperPlugin.get_api_commands(plugin_self)


def test_service_restart_reports_password_required_when_sudo_asks(plugin_self):
    plugin_self._settings.get.return_value = "sudo service klipper restart"

    with _route_jsonify(), _request_json({}), mock.patch(
        "octoprint_klipper.utils.extra.execute_command",
        return_value=("sudo: a password is required", False),
    ) as execute:
        result = KlipperPlugin.restart_klipper.__wrapped__(plugin_self)

    execute.assert_called_once_with(plugin_self, "sudo service klipper restart")
    assert result == {"status": "password_required"}


def test_service_restart_caches_sudo_credentials_with_the_password(plugin_self):
    plugin_self._settings.get.return_value = "sudo service klipper restart"

    with _route_jsonify(), _request_json(
        {"password": "secret"}
    ), mock.patch(
        "octoprint_klipper.utils.extra.execute_command_stream", return_value=True
    ) as stream, mock.patch(
        "octoprint_klipper.utils.extra.execute_command", return_value=("", True)
    ) as execute:
        result = KlipperPlugin.restart_klipper.__wrapped__(plugin_self)

    assert result["status"] == "success"
    assert stream.call_count == 1
    assert stream.call_args[0][1] == "sudo -S -v"
    assert stream.call_args[1]["stdin_data"] == "secret\n"
    execute.assert_called_once_with(plugin_self, "sudo service klipper restart")


def test_service_restart_reports_invalid_sudo_password(plugin_self):
    plugin_self._settings.get.return_value = "sudo service klipper restart"

    with _route_jsonify(), _request_json(
        {"password": "wrong"}
    ), mock.patch(
        "octoprint_klipper.utils.extra.execute_command_stream", return_value=False
    ), mock.patch(
        "octoprint_klipper.utils.extra.execute_command"
    ) as execute:
        result = KlipperPlugin.restart_klipper.__wrapped__(plugin_self)

    execute.assert_not_called()
    assert result["status"] == "error"
    assert "Invalid sudo password" in result["error"]["message"]


def test_service_restart_does_not_prompt_for_unrelated_failures(plugin_self):
    plugin_self._settings.get.return_value = "sudo service klipper restart"

    with _route_jsonify(), _request_json({}), mock.patch(
        "octoprint_klipper.utils.extra.execute_command",
        return_value=("Failed to restart klipper.service: Unit not found.", False),
    ):
        result = KlipperPlugin.restart_klipper.__wrapped__(plugin_self)

    assert result["status"] == "error"
    assert "not found" in result["error"]["message"]


def test_restart_password_dialog_is_wired_to_the_main_view_model():
    html = SETTINGS.read_text(encoding="utf-8")

    assert 'id="klipper_restart_password_dialog"' in html
    assert "klipperViewModel.restartPassword" in html
    assert "klipperViewModel.restartServiceWithPassword" in html


def test_service_restart_prompts_for_the_sudo_password_when_required():
    source = JS.read_text(encoding="utf-8")

    assert 'response.status == "password_required"' in source
    assert 'restartPasswordDialog.modal("show")' in source
    restart = source.split("self.restartServiceWithPassword = function", 1)[1]
    assert "confirmPasswordTransmission" in restart[:1500]


def test_restart_client_sends_the_password_in_the_json_body():
    source = CLIENT_JS.read_text(encoding="utf-8")

    assert (
        "OctoKlipperClient.prototype.restartKlipper = function (password, opts)"
        in source
    )
    assert 'this.base.postJson(this.url + "restart", data, opts)' in source
    assert "data.password = password" in source


def test_the_system_menu_restart_is_routed_through_the_plugin_api():
    source = JS.read_text(encoding="utf-8")

    assert "OctoPrint.system.executeCommand" in source
    assert "klipper:octoklipper_restart" in source


def test_the_system_menu_restart_honors_the_selected_restart_type():
    source = JS.read_text(encoding="utf-8")
    hook = source.split("self._installSystemRestartHook = function", 1)[1].split(
        "self.confirmPasswordTransmission = function", 1
    )[0]

    assert "reload_used()" in hook
    assert "restart_host_command" in hook
    assert "restart_firmware_command" in hook
    assert "OctoPrint.control.sendGcode" in hook
    assert "_restartServiceRequest" in hook


def test_restart_buttons_are_enabled_in_the_error_state():
    html = TAB.read_text(encoding="utf-8")

    assert "isActive() || connectionState.isError()" in html


def test_the_service_restart_does_not_need_a_connection():
    html = TAB.read_text(encoding="utf-8")

    service = html.split('id="klipper-restart-service"', 1)[1]
    assert "enable: isActive()" not in service.split(">", 1)[0]


def test_the_tab_sends_restarts_through_the_plugin_api():
    source = JS.read_text(encoding="utf-8")

    assert "restartPrinter" in source
    assert "restartPrinter" in CLIENT_JS.read_text(encoding="utf-8")
