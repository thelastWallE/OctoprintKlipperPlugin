"""Tests for octoprint_klipper.modules.Heaters."""

from unittest import mock

from octoprint_klipper.modules import Heaters


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return str(path)


class TestListHeaters:
    def test_detects_extruder_and_bed(self, tmp_path):
        cfg = _write(
            tmp_path / "printer.cfg",
            "[extruder]\n"
            "nozzle_diameter: 0.4\n"
            "[heater_bed]\n"
            "sensor_type: EPCOS 100K B57560G104F\n",
        )

        assert Heaters.list_heaters(cfg) == [
            {"name": "extruder", "kind": "extruder"},
            {"name": "heater_bed", "kind": "bed"},
        ]

    def test_detects_numbered_extruders(self, tmp_path):
        cfg = _write(
            tmp_path / "printer.cfg",
            "[extruder]\n"
            "[extruder1]\n"
            "[extruder2]\n",
        )

        assert Heaters.list_heaters(cfg) == [
            {"name": "extruder", "kind": "extruder"},
            {"name": "extruder1", "kind": "extruder"},
            {"name": "extruder2", "kind": "extruder"},
        ]

    def test_detects_heater_generic_name(self, tmp_path):
        cfg = _write(
            tmp_path / "printer.cfg",
            "[heater_generic chamber]\n"
            "sensor_type: temperature_sensor\n"
            "[heater_bed]\n",
        )

        assert Heaters.list_heaters(cfg) == [
            {"name": "chamber", "kind": "generic"},
            {"name": "heater_bed", "kind": "bed"},
        ]

    def test_follows_includes(self, tmp_path):
        cfg = _write(
            tmp_path / "printer.cfg",
            "[include extruder.cfg]\n"
            "[include heaters/*.cfg]\n",
        )
        _write(tmp_path / "extruder.cfg", "[extruder]\n")
        _write(tmp_path / "heaters" / "bed.cfg", "[heater_bed]\n")
        _write(tmp_path / "heaters" / "chamber.cfg", "[heater_generic chamber]\n")

        assert Heaters.list_heaters(cfg) == [
            {"name": "extruder", "kind": "extruder"},
            {"name": "heater_bed", "kind": "bed"},
            {"name": "chamber", "kind": "generic"},
        ]

    def test_ignores_non_heater_sections(self, tmp_path):
        cfg = _write(
            tmp_path / "printer.cfg",
            "[extruder_stepper my_stepper]\n"
            "[temperature_sensor chamber]\n"
            "[temperature_fan exhaust]\n"
            "[verify_heater extruder]\n"
            "[heater_generic]\n"
            "[heater_bed]\n",
        )

        assert Heaters.list_heaters(cfg) == [
            {"name": "heater_bed", "kind": "bed"},
        ]

    def test_first_definition_wins(self, tmp_path):
        cfg = _write(
            tmp_path / "printer.cfg",
            "[extruder]\n"
            "[include extra.cfg]\n",
        )
        _write(tmp_path / "extra.cfg", "[extruder]\n[heater_bed]\n")

        assert Heaters.list_heaters(cfg) == [
            {"name": "extruder", "kind": "extruder"},
            {"name": "heater_bed", "kind": "bed"},
        ]

    def test_sections_are_case_insensitive_for_standard_heaters(self, tmp_path):
        cfg = _write(
            tmp_path / "printer.cfg",
            "[Extruder]\n"
            "[Heater_Bed]\n",
        )

        assert Heaters.list_heaters(cfg) == [
            {"name": "extruder", "kind": "extruder"},
            {"name": "heater_bed", "kind": "bed"},
        ]

    def test_missing_base_config_returns_empty(self, tmp_path):
        assert Heaters.list_heaters(str(tmp_path / "does_not_exist.cfg")) == []

    def test_none_base_config_returns_empty(self):
        assert Heaters.list_heaters(None) == []


class TestGetHeatersApiCommand:
    def test_returns_detected_heaters(self, plugin_self, tmp_path):
        from octoprint_klipper import KlipperPlugin

        cfg = _write(
            tmp_path / "printer.cfg",
            "[extruder]\n[heater_generic chamber]\n",
        )
        plugin_self._resolve_baseconfig = lambda: cfg

        with mock.patch("octoprint_klipper.flask.jsonify") as jsonify:
            jsonify.return_value = "response"
            result = KlipperPlugin.on_api_command(plugin_self, "getHeaters", {})

        assert result == "response"
        kwargs = jsonify.call_args.kwargs
        assert kwargs["heaters"] == [
            {"name": "extruder", "kind": "extruder"},
            {"name": "chamber", "kind": "generic"},
        ]
        assert kwargs["baseconfig"] == cfg
        assert kwargs["exists"] is True

    def test_reports_a_missing_base_config(self, plugin_self, tmp_path):
        from octoprint_klipper import KlipperPlugin

        missing = str(tmp_path / "does_not_exist.cfg")
        plugin_self._resolve_baseconfig = lambda: missing

        with mock.patch("octoprint_klipper.flask.jsonify") as jsonify:
            jsonify.return_value = "response"
            KlipperPlugin.on_api_command(plugin_self, "getHeaters", {})

        kwargs = jsonify.call_args.kwargs
        assert kwargs["heaters"] == []
        assert kwargs["baseconfig"] == missing
        assert kwargs["exists"] is False

    def test_command_is_registered(self, plugin_self):
        from octoprint_klipper import KlipperPlugin

        assert KlipperPlugin.get_api_commands(plugin_self)["getHeaters"] == []
