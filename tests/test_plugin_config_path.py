"""Tests for the KIAUH config-directory detection.

Klipper reads printer.cfg from ~/printer_data/config, while OctoKlipper's
default is ~/klipper_configs — uploads to the latter are never seen by Klipper.
"""
import os
from unittest import mock

from octoprint_klipper import KlipperPlugin
from octoprint_klipper.modules import SetupWizard


def test_candidates_include_the_kiauh_dir(plugin_self, monkeypatch):
    modern = os.path.expanduser(SetupWizard.MODERN_CONFIG_DIR)
    monkeypatch.setattr(SetupWizard.os.path, "isfile", lambda path: True)
    monkeypatch.setattr(SetupWizard, "find_kiauh_config_dirs", lambda: [])

    assert KlipperPlugin._config_path_candidates(plugin_self) == [modern]


def test_candidates_skip_dirs_without_a_printer_cfg(plugin_self, monkeypatch):
    monkeypatch.setattr(SetupWizard.os.path, "isfile", lambda path: False)
    monkeypatch.setattr(SetupWizard, "find_kiauh_config_dirs", lambda: ["/other"])

    assert KlipperPlugin._config_path_candidates(plugin_self) == []


def test_candidates_include_other_homes_without_duplicates(plugin_self, monkeypatch):
    modern = os.path.expanduser(SetupWizard.MODERN_CONFIG_DIR)
    monkeypatch.setattr(SetupWizard.os.path, "isfile", lambda path: True)
    monkeypatch.setattr(SetupWizard, "find_kiauh_config_dirs", lambda: [modern, "/other"])

    assert KlipperPlugin._config_path_candidates(plugin_self) == [modern, "/other"]


def test_use_detected_config_path_writes_both_settings(plugin_self, tmp_path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "printer.cfg").write_text("[mcu]\n", encoding="utf-8")
    plugin_self._config_path_candidates = lambda: [str(config_dir)]

    with mock.patch("octoprint_klipper.flask.jsonify") as jsonify:
        jsonify.return_value = "response"
        KlipperPlugin._apply_setup_wizard(
            plugin_self,
            {"action": "useDetectedConfigPath", "value": str(config_dir)},
        )

    plugin_self._settings.set.assert_any_call(
        ["configuration", "config_path"], str(config_dir)
    )
    plugin_self._settings.set.assert_any_call(
        ["configuration", "baseconfig"], str(config_dir / "printer.cfg")
    )


def test_on_after_startup_switches_a_missing_config_dir(plugin_self, tmp_path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "printer.cfg").write_text("[mcu]\n", encoding="utf-8")
    plugin_self._resolve_config_path = lambda *args, **kwargs: str(
        tmp_path / "klipper_configs"
    )
    plugin_self._resolve_baseconfig = lambda *args, **kwargs: str(
        tmp_path / "printer.cfg"
    )
    plugin_self._config_path_candidates = lambda: [str(config_dir)]
    plugin_self._settings.get.return_value = "/tmp/printer"
    plugin_self._settings.global_get.return_value = ["/tmp/printer"]
    plugin_self._additional_ports_path = lambda: [
        "plugins",
        "serial_connector",
        "additionalPorts",
    ]

    KlipperPlugin.on_after_startup(plugin_self)

    plugin_self._settings.set.assert_any_call(
        ["configuration", "config_path"], str(config_dir)
    )
    plugin_self._settings.set.assert_any_call(
        ["configuration", "baseconfig"], str(config_dir / "printer.cfg")
    )
