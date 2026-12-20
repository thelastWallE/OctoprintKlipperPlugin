"""Tests for octoprint_klipper.modules.SetupWizard.

The module is pure logic (no OctoPrint imports) so the wizard's diagnostics can
be unit tested directly, matching KlipperMacroParser / KlipperLogAnalyzer.
"""

import os

from octoprint_klipper.modules import SetupWizard


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return str(path)


class TestIterConfigTree:
    def test_baseconfig_only(self, tmp_path):
        cfg = _write(tmp_path / "printer.cfg", "[mcu]\nserial: /dev/ttyUSB0\n")
        tree = list(SetupWizard.iter_config_tree(cfg))
        assert len(tree) == 1
        assert tree[0][0] == cfg
        assert "[mcu]" in tree[0][1]

    def test_follows_include(self, tmp_path):
        _write(tmp_path / "mcu.cfg", "[mcu]\nserial: /dev/ttyUSB0\n")
        cfg = _write(tmp_path / "printer.cfg", "[include mcu.cfg]\n")
        tree = list(SetupWizard.iter_config_tree(cfg))
        assert len(tree) == 2
        assert tree[0][0] == cfg
        assert tree[1][0].endswith("mcu.cfg")

    def test_follows_nested_include(self, tmp_path):
        _write(tmp_path / "sub" / "deep.cfg", "[printer]\nkinematics: corexy\n")
        _write(tmp_path / "mid.cfg", "[include sub/deep.cfg]\n")
        cfg = _write(tmp_path / "printer.cfg", "[include mid.cfg]\n")
        tree = list(SetupWizard.iter_config_tree(cfg))
        names = [p.replace("\\", "/").split("/")[-1] for p, _ in tree]
        assert names == ["printer.cfg", "mid.cfg", "deep.cfg"]

    def test_include_resolved_relative_to_including_file(self, tmp_path):
        # Klipper resolves includes relative to the file containing the
        # directive, not the base config.
        _write(tmp_path / "sub" / "inner.cfg", "[mcu]\nserial: /dev/ttyUSB0\n")
        _write(tmp_path / "sub" / "outer.cfg", "[include inner.cfg]\n")
        cfg = _write(tmp_path / "printer.cfg", "[include sub/outer.cfg]\n")
        tree = list(SetupWizard.iter_config_tree(cfg))
        names = [p.replace("\\", "/").split("/")[-1] for p, _ in tree]
        assert names == ["printer.cfg", "outer.cfg", "inner.cfg"]

    def test_wildcard_include(self, tmp_path):
        _write(tmp_path / "configs" / "a.cfg", "[mcu]\n")
        _write(tmp_path / "configs" / "b.cfg", "[printer]\n")
        cfg = _write(tmp_path / "printer.cfg", "[include configs/*.cfg]\n")
        tree = list(SetupWizard.iter_config_tree(cfg))
        names = sorted(p.replace("\\", "/").split("/")[-1] for p, _ in tree)
        assert names == ["a.cfg", "b.cfg", "printer.cfg"]

    def test_cycle_is_protected(self, tmp_path):
        _write(tmp_path / "a.cfg", "[include b.cfg]\n")
        _write(tmp_path / "b.cfg", "[include a.cfg]\n")
        cfg = _write(tmp_path / "printer.cfg", "[include a.cfg]\n")
        tree = list(SetupWizard.iter_config_tree(cfg))
        # printer.cfg -> a.cfg -> b.cfg -> (a.cfg already seen, stop)
        assert len(tree) == 3

    def test_self_include_is_protected(self, tmp_path):
        cfg = _write(tmp_path / "printer.cfg", "[include printer.cfg]\n")
        tree = list(SetupWizard.iter_config_tree(cfg))
        assert len(tree) == 1

    def test_missing_baseconfig_yields_nothing(self, tmp_path):
        assert list(SetupWizard.iter_config_tree(str(tmp_path / "nope.cfg"))) == []

    def test_empty_path_yields_nothing(self):
        assert list(SetupWizard.iter_config_tree("")) == []

    def test_missing_include_is_skipped(self, tmp_path):
        cfg = _write(tmp_path / "printer.cfg", "[include gone.cfg]\n")
        tree = list(SetupWizard.iter_config_tree(cfg))
        assert len(tree) == 1


class TestCollectSections:
    def test_section_in_baseconfig(self, tmp_path):
        cfg = _write(tmp_path / "printer.cfg", "[mcu]\nserial: /dev/ttyUSB0\n")
        sections = SetupWizard.collect_sections(cfg)
        assert "mcu" in sections
        assert sections["mcu"] == cfg

    def test_section_in_included_file(self, tmp_path):
        inc = _write(tmp_path / "mcu.cfg", "[mcu]\nserial: /dev/ttyUSB0\n")
        cfg = _write(tmp_path / "printer.cfg", "[include mcu.cfg]\n")
        sections = SetupWizard.collect_sections(cfg)
        assert "mcu" in sections
        assert sections["mcu"] == inc

    def test_first_definition_wins(self, tmp_path):
        cfg = _write(tmp_path / "printer.cfg", "[mcu]\n[include mcu.cfg]\n")
        _write(tmp_path / "mcu.cfg", "[mcu]\nserial: /dev/ttyUSB0\n")
        sections = SetupWizard.collect_sections(cfg)
        assert sections["mcu"] == cfg

    def test_section_names_are_lowercased(self, tmp_path):
        cfg = _write(tmp_path / "printer.cfg", "[GCODE_MACRO START_PRINT]\ngcode:\n")
        sections = SetupWizard.collect_sections(cfg)
        assert "gcode_macro start_print" in sections

    def test_include_directive_is_not_a_section(self, tmp_path):
        cfg = _write(tmp_path / "printer.cfg", "[include mcu.cfg]\n")
        sections = SetupWizard.collect_sections(cfg)
        assert not any("include" in s for s in sections)

    def test_missing_baseconfig_returns_empty(self, tmp_path):
        assert SetupWizard.collect_sections(str(tmp_path / "nope.cfg")) == {}


class TestCheckRequiredSections:
    def _sections(self, *names):
        return {n: "printer.cfg" for n in names}

    def test_mcu_missing_is_error(self):
        result = SetupWizard.check_required_sections(self._sections("printer"))
        entry = next(e for e in result if e["section"] == "mcu")
        assert entry["present"] is False
        assert entry["severity"] == "error"

    def test_printer_missing_is_error(self):
        result = SetupWizard.check_required_sections(self._sections("mcu"))
        entry = next(e for e in result if e["section"] == "printer")
        assert entry["present"] is False
        assert entry["severity"] == "error"

    def test_virtual_sdcard_missing_is_warning(self):
        result = SetupWizard.check_required_sections(self._sections("mcu", "printer"))
        entry = next(e for e in result if e["section"] == "virtual_sdcard")
        assert entry["present"] is False
        assert entry["severity"] == "warning"

    def test_pause_resume_missing_is_warning(self):
        result = SetupWizard.check_required_sections(self._sections("mcu", "printer"))
        entry = next(e for e in result if e["section"] == "pause_resume")
        assert entry["present"] is False
        assert entry["severity"] == "warning"

    def test_present_section_is_marked_present(self):
        result = SetupWizard.check_required_sections(
            self._sections("mcu", "printer", "virtual_sdcard", "pause_resume")
        )
        present = {e["section"] for e in result if e["present"]}
        assert present == {"mcu", "printer", "virtual_sdcard", "pause_resume"}

    def test_every_entry_has_reason_and_docs(self):
        result = SetupWizard.check_required_sections({})
        assert result
        for entry in result:
            assert entry["reason"]
            assert entry["docs"].startswith("https://")

    def test_docs_link_to_the_section_anchor(self):
        """Each section links to its own Config_Reference anchor."""
        result = SetupWizard.check_required_sections({})
        for entry in result:
            assert entry["docs"].endswith("#" + entry["section"])

    def test_errors_sort_before_warnings(self):
        result = SetupWizard.check_required_sections({})
        severities = [e["severity"] for e in result]
        assert severities == sorted(
            severities, key=lambda s: {"error": 0, "warning": 1, "info": 2}[s]
        )

    def test_empty_sections_reports_all_missing(self):
        result = SetupWizard.check_required_sections({})
        assert all(e["present"] is False for e in result)
        assert len(result) >= 4

    def test_accepts_a_baseconfig_path(self, tmp_path):
        cfg = _write(
            tmp_path / "printer.cfg",
            "[mcu]\nserial: /dev/ttyUSB0\n"
            "[printer]\nkinematics: corexy\n"
            "[virtual_sdcard]\npath: ~/.octoprint/uploads\n"
            "[pause_resume]\n",
        )
        result = SetupWizard.check_required_sections(cfg)
        present = {e["section"] for e in result if e["present"]}
        assert present == {"mcu", "printer", "virtual_sdcard", "pause_resume"}

    def test_section_in_included_file_counts_as_present(self, tmp_path):
        _write(tmp_path / "mcu.cfg", "[mcu]\nserial: /dev/ttyUSB0\n")
        cfg = _write(
            tmp_path / "printer.cfg",
            "[include mcu.cfg]\n"
            "[printer]\nkinematics: corexy\n"
            "[virtual_sdcard]\npath: ~/.octoprint/uploads\n"
            "[pause_resume]\n",
        )
        result = SetupWizard.check_required_sections(cfg)
        entry = next(e for e in result if e["section"] == "mcu")
        assert entry["present"] is True


class TestCheckSerialPort:
    def test_registered_and_present_is_ok(self):
        result = SetupWizard.check_serial_port(
            "/tmp/printer", ["/tmp/printer"], port_state=True
        )
        assert result["ok"] is True
        assert result["registered"] is True
        assert result["port_exists"] is True

    def test_not_registered_is_not_ok(self):
        result = SetupWizard.check_serial_port(
            "/tmp/printer", [], port_state=True
        )
        assert result["ok"] is False
        assert result["registered"] is False

    def test_registered_but_missing_file_is_not_ok(self):
        result = SetupWizard.check_serial_port(
            "/tmp/printer", ["/tmp/printer"], port_state=False
        )
        assert result["ok"] is False
        assert result["port_exists"] is False

    def test_suggests_modern_path_when_available(self):
        result = SetupWizard.check_serial_port(
            "/tmp/printer",
            [],
            port_state=False,
            candidates=["~/printer_data/comms/klippy.serial"],
        )
        assert result["suggestion"] == "~/printer_data/comms/klippy.serial"

    def test_no_suggestion_when_already_using_modern_path(self):
        result = SetupWizard.check_serial_port(
            "~/printer_data/comms/klippy.serial",
            ["~/printer_data/comms/klippy.serial"],
            port_state=True,
            candidates=["~/printer_data/comms/klippy.serial"],
        )
        assert result["suggestion"] is None

    def test_echoes_the_port(self):
        result = SetupWizard.check_serial_port("/tmp/printer", [], port_state=False)
        assert result["port"] == "/tmp/printer"

    def test_registered_dangling_symlink_is_a_warning_not_an_error(self):
        """Klipper points klippy.serial at a pty that only exists while it runs."""
        state = SetupWizard.describe_serial_port(
            "/home/sven/printer_data/comms/klippy.serial",
            exists=False,
            is_symlink=True,
            target="/dev/pts/0",
        )
        result = SetupWizard.check_serial_port(
            "/home/sven/printer_data/comms/klippy.serial",
            ["/home/sven/printer_data/comms/klippy.serial"],
            state,
        )
        assert result["status"] == "warning"
        assert result["ok"] is False
        assert result["dangling"] is True
        assert result["target"] == "/dev/pts/0"

    def test_registered_existing_port_is_ok_status(self):
        result = SetupWizard.check_serial_port(
            "/tmp/printer", ["/tmp/printer"], port_state=True
        )
        assert result["status"] == "ok"

    def test_unregistered_port_is_an_error_status(self):
        result = SetupWizard.check_serial_port("/tmp/printer", [], port_state=True)
        assert result["status"] == "error"

    def test_missing_path_without_symlink_is_an_error_status(self):
        state = SetupWizard.describe_serial_port("/tmp/printer", exists=False)
        result = SetupWizard.check_serial_port("/tmp/printer", ["/tmp/printer"], state)
        assert result["status"] == "error"
        assert result["dangling"] is False


class TestDescribeSerialPort:
    def test_regular_file(self):
        state = SetupWizard.describe_serial_port("/dev/ttyUSB0", exists=True)
        assert state["exists"] is True
        assert state["is_symlink"] is False
        assert state["dangling"] is False
        assert state["is_pty"] is False
        assert state["target"] is None

    def test_symlink_to_a_running_pty(self):
        state = SetupWizard.describe_serial_port(
            "~/printer_data/comms/klippy.serial",
            exists=True,
            is_symlink=True,
            target="/dev/pts/0",
        )
        assert state["dangling"] is False
        assert state["is_pty"] is True
        assert state["target"] == "/dev/pts/0"

    def test_dangling_symlink_to_a_pty(self):
        state = SetupWizard.describe_serial_port(
            "~/printer_data/comms/klippy.serial",
            exists=False,
            is_symlink=True,
            target="/dev/pts/0",
        )
        assert state["dangling"] is True
        assert state["is_pty"] is True

    def test_symlink_to_something_other_than_a_pty(self):
        state = SetupWizard.describe_serial_port(
            "/tmp/printer", exists=True, is_symlink=True, target="/dev/ttyACM0"
        )
        assert state["is_pty"] is False


class TestFindModernSerialPorts:
    def test_finds_kiauh_installs_in_other_homes(self):
        found = SetupWizard.find_modern_serial_ports(
            patterns=["/home/*/printer_data/comms/klippy.serial"],
            globber=lambda pattern: ["/home/sven/printer_data/comms/klippy.serial"],
        )
        assert found == ["/home/sven/printer_data/comms/klippy.serial"]

    def test_dedupes_and_sorts(self):
        found = SetupWizard.find_modern_serial_ports(
            patterns=["/home/*/printer_data/comms/klippy.serial"],
            globber=lambda pattern: [
                "/home/zoe/printer_data/comms/klippy.serial",
                "/home/ada/printer_data/comms/klippy.serial",
                "/home/ada/printer_data/comms/klippy.serial",
            ],
        )
        assert found == [
            "/home/ada/printer_data/comms/klippy.serial",
            "/home/zoe/printer_data/comms/klippy.serial",
        ]

    def test_ignores_empty_matches(self):
        found = SetupWizard.find_modern_serial_ports(
            patterns=["/home/*/printer_data/comms/klippy.serial"],
            globber=lambda pattern: [],
        )
        assert found == []


class TestValidateDetectedPortSymlink:
    def test_accepts_a_dangling_symlink_candidate(self, monkeypatch):
        """Klipper's klippy.serial only resolves while Klipper is running."""
        port = os.path.abspath(
            os.path.join("home", "sven", "printer_data", "comms", "klippy.serial")
        )
        monkeypatch.setattr(SetupWizard.os.path, "lexists", lambda path: True)

        assert SetupWizard.validate_detected_port(port, [port]) == port


class TestAbsoluteSerialPort:
    """OctoPrint feeds additional ports to glob.glob(), which never expands ~."""

    def test_expands_a_tilde_path(self):
        expanded = SetupWizard.absolute_serial_port(
            "~/printer_data/comms/klippy.serial"
        )
        assert expanded == os.path.expanduser("~/printer_data/comms/klippy.serial")
        assert "~" not in expanded
        assert os.path.isabs(expanded)

    def test_keeps_an_absolute_path(self):
        assert SetupWizard.absolute_serial_port("/tmp/printer") == "/tmp/printer"

    def test_rejects_empty_and_relative_paths(self):
        assert SetupWizard.absolute_serial_port("") is None
        assert SetupWizard.absolute_serial_port(None) is None
        assert SetupWizard.absolute_serial_port("klippy.serial") is None

    def test_expands_environment_variables(self, monkeypatch, tmp_path):
        monkeypatch.setenv("KLIPPER_COMMS", str(tmp_path))
        expanded = SetupWizard.absolute_serial_port(
            os.path.join("$KLIPPER_COMMS", "klippy.serial")
        )
        assert expanded == os.path.join(str(tmp_path), "klippy.serial")
        assert "$" not in expanded


class TestNormalizeSerialPorts:
    def test_expands_the_port_and_the_list(self):
        port, ports, changed = SetupWizard.normalize_serial_ports(
            "~/printer_data/comms/klippy.serial",
            ["~/printer_data/comms/klippy.serial", "/dev/ttyACM0"],
        )

        expanded = os.path.expanduser("~/printer_data/comms/klippy.serial")
        assert port == expanded
        assert ports == [expanded, "/dev/ttyACM0"]
        assert changed is True

    def test_reports_no_change_for_absolute_paths(self):
        port, ports, changed = SetupWizard.normalize_serial_ports(
            "/tmp/printer", ["/tmp/printer"]
        )
        assert port == "/tmp/printer"
        assert ports == ["/tmp/printer"]
        assert changed is False

    def test_dedupes_after_expansion(self):
        port, ports, _changed = SetupWizard.normalize_serial_ports(
            "~/printer_data/comms/klippy.serial",
            [
                "~/printer_data/comms/klippy.serial",
                os.path.expanduser("~/printer_data/comms/klippy.serial"),
            ],
        )
        assert ports == [os.path.expanduser("~/printer_data/comms/klippy.serial")]
        assert port == ports[0]


class TestCheckSerialPortTilde:
    def test_a_tilde_port_is_a_problem_even_if_registered(self):
        result = SetupWizard.check_serial_port(
            "~/printer_data/comms/klippy.serial",
            ["~/printer_data/comms/klippy.serial"],
            port_state=False,
            candidates=["/home/sven/printer_data/comms/klippy.serial"],
        )
        assert result["needs_expansion"] is True
        assert result["status"] == "error"
        assert result["suggestion"] == "/home/sven/printer_data/comms/klippy.serial"

    def test_an_absolute_port_does_not_need_expansion(self):
        result = SetupWizard.check_serial_port(
            "/tmp/printer", ["/tmp/printer"], port_state=True
        )
        assert result["needs_expansion"] is False


class TestCheckErrorHandling:
    def test_cancel_is_ok(self):
        result = SetupWizard.check_error_handling("cancel")
        assert result["ok"] is True
        assert result["current"] == "cancel"
        assert result["expected"] == "cancel"

    def test_disconnect_is_not_ok(self):
        result = SetupWizard.check_error_handling("disconnect")
        assert result["ok"] is False
        assert result["current"] == "disconnect"

    def test_ignore_is_not_ok(self):
        result = SetupWizard.check_error_handling("ignore")
        assert result["ok"] is False

    def test_none_is_not_ok(self):
        result = SetupWizard.check_error_handling(None)
        assert result["ok"] is False


class TestErrorHandlingSettings:
    """OctoPrint 1.11 has no ``serial.errorHandling`` enum.

    Error handling is stored there as two booleans instead, so the wizard has to
    translate between them and the 2.0 enum. The mapping mirrors OctoPrint 2.0's
    own serial compatibility overlay.
    """

    def test_cancel_maps_to_neither_boolean(self):
        assert SetupWizard.error_handling_to_settings("cancel") == {
            "disconnectOnErrors": False,
            "ignoreErrorsFromFirmware": False,
        }

    def test_disconnect_maps_to_disconnect_on_errors(self):
        assert SetupWizard.error_handling_to_settings("disconnect") == {
            "disconnectOnErrors": True,
            "ignoreErrorsFromFirmware": False,
        }

    def test_ignore_maps_to_ignore_errors_from_firmware(self):
        assert SetupWizard.error_handling_to_settings("ignore") == {
            "disconnectOnErrors": False,
            "ignoreErrorsFromFirmware": True,
        }

    def test_unknown_value_returns_empty(self):
        assert SetupWizard.error_handling_to_settings("nonsense") == {}

    def test_none_returns_empty(self):
        assert SetupWizard.error_handling_to_settings(None) == {}

    def test_from_settings_cancel(self):
        assert (
            SetupWizard.error_handling_from_settings(False, False) == "cancel"
        )

    def test_from_settings_disconnect(self):
        assert (
            SetupWizard.error_handling_from_settings(True, False) == "disconnect"
        )

    def test_from_settings_ignore(self):
        assert (
            SetupWizard.error_handling_from_settings(False, True) == "ignore"
        )

    def test_from_settings_none_is_treated_as_disconnect_default(self):
        # OctoPrint 1.11 defaults are disconnectOnErrors=True,
        # ignoreErrorsFromFirmware=False.
        assert SetupWizard.error_handling_from_settings(None, None) == "disconnect"

    def test_roundtrip_all_values(self):
        for value in ("cancel", "disconnect", "ignore"):
            settings = SetupWizard.error_handling_to_settings(value)
            back = SetupWizard.error_handling_from_settings(
                settings["disconnectOnErrors"],
                settings["ignoreErrorsFromFirmware"],
            )
            assert back == value

    def test_ignore_takes_precedence_when_both_set(self):
        # Cannot happen via the wizard, but must not be ambiguous.
        assert SetupWizard.error_handling_from_settings(True, True) == "ignore"


class TestParseServiceName:
    def test_sysv_style_command(self):
        assert SetupWizard.parse_service_name("sudo service klipper restart") == "klipper"

    def test_systemctl_style_command(self):
        assert (
            SetupWizard.parse_service_name("sudo systemctl restart klipper") == "klipper"
        )

    def test_systemctl_with_unit_suffix(self):
        assert (
            SetupWizard.parse_service_name("sudo systemctl restart klipper.service")
            == "klipper"
        )

    def test_absolute_paths_are_stripped(self):
        assert (
            SetupWizard.parse_service_name("/usr/bin/sudo /bin/systemctl restart klipper")
            == "klipper"
        )

    def test_stop_verb(self):
        assert SetupWizard.parse_service_name("sudo service klipper stop") == "klipper"

    def test_custom_service_name(self):
        assert SetupWizard.parse_service_name("sudo service myklipper restart") == "myklipper"

    def test_flags_are_ignored(self):
        assert (
            SetupWizard.parse_service_name("sudo systemctl --user restart klipper")
            == "klipper"
        )

    def test_empty_returns_none(self):
        assert SetupWizard.parse_service_name("") is None
        assert SetupWizard.parse_service_name(None) is None

    def test_no_recognisable_name_returns_none(self):
        assert SetupWizard.parse_service_name("sudo service restart") is None

    def test_quoted_token_is_unwrapped(self):
        assert SetupWizard.parse_service_name("sudo service 'klipper' restart") == "klipper"


class TestInterpretServiceState:
    def test_active_is_running(self):
        assert SetupWizard.interpret_service_state("active\n") == "running"

    def test_activating_is_running(self):
        assert SetupWizard.interpret_service_state("activating") == "running"

    def test_inactive_is_stopped(self):
        assert SetupWizard.interpret_service_state("inactive") == "stopped"

    def test_dead_is_stopped(self):
        assert SetupWizard.interpret_service_state("dead") == "stopped"

    def test_failed_is_failed(self):
        assert SetupWizard.interpret_service_state("failed") == "failed"

    def test_unknown_text_is_unknown(self):
        assert SetupWizard.interpret_service_state("whatever") == "unknown"

    def test_empty_is_unknown(self):
        assert SetupWizard.interpret_service_state("") == "unknown"
        assert SetupWizard.interpret_service_state(None) == "unknown"


class TestCheckKlipperHost:
    """Klipper's host software only runs on Linux.

    A `~/klipper` directory on Windows is just a source checkout that was
    cloned successfully (git works fine there) — it can never actually run, so
    reporting a green "Klipper found" would be misleading.
    """

    def test_windows_is_flagged_unsupported(self):
        result = SetupWizard.check_klipper_host("Windows", "C:/Users/x/klipper", True, "unknown")
        assert result["supported"] is False
        assert result["status"] == "warning"

    def test_windows_reason_mentions_linux(self):
        result = SetupWizard.check_klipper_host("Windows", "C:/klipper", True, "unknown")
        assert "Linux" in result["reason"]

    def test_windows_reason_mentions_the_platform(self):
        result = SetupWizard.check_klipper_host("Windows", "C:/klipper", True, "unknown")
        assert "Windows" in result["reason"]

    def test_darwin_is_flagged_unsupported(self):
        result = SetupWizard.check_klipper_host("Darwin", "/Users/x/klipper", True, "unknown")
        assert result["supported"] is False

    def test_linux_missing_path_is_warning(self):
        result = SetupWizard.check_klipper_host("Linux", "/home/pi/klipper", False, "unknown")
        assert result["supported"] is True
        assert result["status"] == "warning"

    def test_linux_running_is_ok(self):
        result = SetupWizard.check_klipper_host("Linux", "/home/pi/klipper", True, "running")
        assert result["status"] == "ok"

    def test_linux_stopped_is_warning(self):
        result = SetupWizard.check_klipper_host("Linux", "/home/pi/klipper", True, "stopped")
        assert result["status"] == "warning"

    def test_linux_failed_is_error(self):
        result = SetupWizard.check_klipper_host("Linux", "/home/pi/klipper", True, "failed")
        assert result["status"] == "error"

    def test_linux_unknown_service_is_info(self):
        result = SetupWizard.check_klipper_host("Linux", "/home/pi/klipper", True, "unknown")
        assert result["status"] == "info"

    def test_always_carries_a_reason_and_docs(self):
        for platform_name, exists, svc in (
            ("Windows", True, "unknown"),
            ("Linux", False, "unknown"),
            ("Linux", True, "running"),
            ("Linux", True, "stopped"),
            ("Linux", True, "failed"),
        ):
            result = SetupWizard.check_klipper_host(platform_name, "/k", exists, svc)
            assert result["reason"]
            assert result["docs"].startswith("https://")

    def test_echoes_inputs(self):
        result = SetupWizard.check_klipper_host("Linux", "/home/pi/klipper", True, "running")
        assert result["path"] == "/home/pi/klipper"
        assert result["path_exists"] is True
        assert result["service_state"] == "running"

    def test_running_service_with_a_failed_start_is_an_error(self):
        """A running unit says nothing about Klipper's own configure attempt."""
        result = SetupWizard.check_klipper_host(
            "Linux", "/home/pi/klipper", True, "running", "mcu 'mcu': Unable to connect"
        )
        assert result["status"] == "error"
        assert "mcu 'mcu': Unable to connect" in result["reason"]

    def test_failed_start_error_names_the_remedy(self):
        result = SetupWizard.check_klipper_host(
            "Linux", "/home/pi/klipper", True, "running", "mcu 'mcu': Unable to connect"
        )
        assert "FIRMWARE_RESTART" in result["reason"]

    def test_no_startup_error_keeps_a_running_service_ok(self):
        result = SetupWizard.check_klipper_host(
            "Linux", "/home/pi/klipper", True, "running", None
        )
        assert result["status"] == "ok"
        assert result["startup_error"] is None

    def test_echoes_the_startup_error(self):
        result = SetupWizard.check_klipper_host(
            "Linux", "/home/pi/klipper", True, "running", "Error configuring printer"
        )
        assert result["startup_error"] == "Error configuring printer"

    def test_unsupported_platform_still_wins_over_a_startup_error(self):
        result = SetupWizard.check_klipper_host(
            "Windows", "C:/klipper", True, "running", "mcu 'mcu': Unable to connect"
        )
        assert result["status"] == "warning"


class TestKlipperStartupError:
    """Klippy's log names the cause, but only its last start attempt counts.

    Klipper does not retry a failed configure, so the failure it logged last is
    still the printer's state — and a failure an older attempt logged must not
    be reported after a later, successful start.
    """

    def test_mcu_connect_failure_is_reported(self):
        lines = [
            "Starting Klippy...",
            "Args: ['/home/sven/klipper/klippy/klippy.py', 'printer.cfg']",
            "Git version: 'v0.14.0-8-gf7e0207c'",
            "mcu 'mcu': Unable to connect",
            'Once the underlying issue is corrected, use the',
            '"FIRMWARE_RESTART" command to reset the firmware, reload the',
            "config, and restart the host software.",
            "Error configuring printer",
        ]
        assert SetupWizard.klipper_startup_error(lines) == "mcu 'mcu': Unable to connect"

    def test_hint_lines_are_not_mistaken_for_the_cause(self):
        lines = [
            "Args: ['klippy.py']",
            '"FIRMWARE_RESTART" command to reset the firmware, reload the',
            "Error configuring printer",
        ]
        assert SetupWizard.klipper_startup_error(lines) == "Error configuring printer"

    def test_config_error_is_reported(self):
        lines = [
            "Args: ['klippy.py']",
            "Config error",
            "Traceback (most recent call last):",
            "configfile.error: Option 'serial' is not valid in section 'mcu'",
        ]
        assert SetupWizard.klipper_startup_error(lines) == (
            "configfile.error: Option 'serial' is not valid in section 'mcu'"
        )

    def test_a_later_successful_start_clears_the_old_failure(self):
        lines = [
            "Args: ['klippy.py']",
            "mcu 'mcu': Unable to connect",
            "Error configuring printer",
            "Args: ['klippy.py']",
            "Stats 1.0: gcodein=0 print_time=0.0 buffer_time=0.0",
        ]
        assert SetupWizard.klipper_startup_error(lines) is None

    def test_missing_or_empty_lines_report_nothing(self):
        assert SetupWizard.klipper_startup_error([]) is None
        assert SetupWizard.klipper_startup_error(None) is None

    def test_unrelated_lines_report_nothing(self):
        assert (
            SetupWizard.klipper_startup_error(
                ["Args: ['klippy.py']", "Stats 1.0: gcodein=0 buffer_time=0.0"]
            )
            is None
        )



class _AttributePluginInfo:
    """Attribute-based PluginInfo, like OctoPrint 2.0's (no dict access)."""

    def __init__(self, version):
        self.version = version


class TestCheckMoonraker:
    def test_not_installed(self):
        result = SetupWizard.check_moonraker(None)
        assert result["installed"] is False
        assert result["version"] is None

    def test_installed_reports_version(self):
        result = SetupWizard.check_moonraker({"version": "0.1.0"})
        assert result["installed"] is True
        assert result["version"] == "0.1.0"

    def test_installed_reports_version_of_attribute_plugin_info(self):
        result = SetupWizard.check_moonraker(_AttributePluginInfo("0.1.1"))
        assert result["installed"] is True
        assert result["version"] == "0.1.1"

    def test_reports_the_connector_name_the_connector_plugin_registers(self):
        """The connector name is not the plugin identifier; see the constants."""
        assert SetupWizard.check_moonraker(None)["connector"] == "moonraker"

    def test_always_flagged_experimental(self):
        assert SetupWizard.check_moonraker(None)["experimental"] is True
        assert SetupWizard.check_moonraker({"version": "0.1.0"})["experimental"] is True

    def test_warning_is_always_present(self):
        assert SetupWizard.check_moonraker(None)["warning"]
        assert SetupWizard.check_moonraker({"version": "0.1.0"})["warning"]

    def test_warning_shows_the_installed_version(self):
        result = SetupWizard.check_moonraker(_AttributePluginInfo("0.1.2"))
        assert "0.1.2" in result["warning"]

    def test_warning_shows_the_current_version_when_not_installed(self):
        warning = SetupWizard.check_moonraker(None)["warning"]
        assert SetupWizard.MOONRAKER_CONNECTOR_VERSION in warning

    def test_warning_says_octoklipper_works_through_the_connector(self):
        warning = SetupWizard.check_moonraker(None)["warning"]
        assert "OctoKlipper works through it" in warning

    def test_warning_no_longer_claims_incompatibility(self):
        """OctoKlipper reads the connector's printer log; see handle_printer_log_line."""
        warning = SetupWizard.check_moonraker(None)["warning"]
        assert "not compatible" not in warning
        assert "cannot be used together" not in warning

    def test_default_port_is_7125(self):
        assert SetupWizard.check_moonraker(None)["port"] == 7125


class TestMoonrakerStartupNotice:
    def test_no_notice_without_the_connector(self):
        assert SetupWizard.moonraker_startup_notice(None) is None

    def test_notice_names_the_installed_version(self):
        notice = SetupWizard.moonraker_startup_notice({"version": "0.1.2"})
        assert "0.1.2" in notice

    def test_notice_states_support_instead_of_incompatibility(self):
        notice = SetupWizard.moonraker_startup_notice({"version": "0.1.2"})
        assert "cannot be used together" not in notice
        assert "supported" in notice.lower()

    def test_notice_keeps_the_experimental_note(self):
        notice = SetupWizard.moonraker_startup_notice({"version": "0.1.2"})
        assert "development" in notice


class TestMoonrakerWarning:
    def test_warning_states_support_instead_of_incompatibility(self):
        warning = SetupWizard.moonraker_warning("0.1.2")
        assert "0.1.2" in warning
        assert "not compatible" not in warning
        assert "works through it" in warning


class TestConnectorLogLines:
    def test_strips_the_connector_response_prefix(self):
        assert (
            SetupWizard.strip_connector_log_prefix("<<< // hello")
            == "// hello"
        )

    def test_strips_the_connector_command_prefix(self):
        assert SetupWizard.strip_connector_log_prefix(">>> M117 hi") == "M117 hi"

    def test_strips_the_connector_continuation_prefix(self):
        """Multi-line entries only prefix the first line of the entry."""
        assert SetupWizard.strip_connector_log_prefix("... // second") == "// second"

    def test_keeps_lines_without_a_prefix(self):
        assert SetupWizard.strip_connector_log_prefix("// hi") == "// hi"

    def test_returns_none_for_empty_lines(self):
        assert SetupWizard.strip_connector_log_prefix("") is None
        assert SetupWizard.strip_connector_log_prefix("   ") is None
        assert SetupWizard.strip_connector_log_prefix(None) is None

    def test_unprefixed_lines_keep_their_leading_space(self):
        assert SetupWizard.strip_connector_log_prefix(" indented") == " indented"

    def test_reports_the_direction_of_a_connector_line(self):
        """A command must not be parsed as an answer (and vice versa)."""
        assert SetupWizard.connector_log_line("<<< // ok") == ("received", "// ok")
        assert SetupWizard.connector_log_line(">>> SAVE_CONFIG") == (
            "sent",
            "SAVE_CONFIG",
        )
        assert SetupWizard.connector_log_line("... continued") == (
            "continued",
            "continued",
        )
        assert SetupWizard.connector_log_line("// ok") == (None, "// ok")
        assert SetupWizard.connector_log_line("   ") == (None, None)


class TestConnectionInfo:
    """What the Setup Wizard shows about the active/configured connector.

    The Moonraker Connector stores host/port/API key in
    ``printerConnection.preferred.parameters`` and reports the live values in
    ``Printer.connection_state``. The wizard needs the target (so the user can
    see what OctoKlipper talks to) but must never see the API key itself.
    """

    def test_defaults_to_the_serial_connector(self):
        info = SetupWizard.connection_info(None, None)

        assert info["connector"] == "serial"
        assert info["host"] is None
        assert info["port"] is None
        assert info["apikey_set"] is False
        assert info["connected"] is False
        assert info["state"] is None

    def test_reads_the_configured_host_and_port(self):
        info = SetupWizard.connection_info(
            {
                "connector": "moonraker",
                "parameters": {"host": "10.0.0.5", "port": 7125, "apikey": "abc"},
            },
            None,
        )

        assert info["connector"] == "moonraker"
        assert info["host"] == "10.0.0.5"
        assert info["port"] == 7125
        assert info["apikey_set"] is True
        assert info["connected"] is False

    def test_live_state_wins_over_the_configured_target(self):
        info = SetupWizard.connection_info(
            {"connector": "moonraker", "parameters": {"host": "10.0.0.5"}},
            {
                "connector": "moonraker",
                "host": "10.0.0.9",
                "port": 7125,
                "apikey": True,
                "state": "Operational",
            },
        )

        assert info["host"] == "10.0.0.9"
        assert info["connected"] is True
        assert info["state"] == "Operational"

    def test_an_offline_connection_state_counts_as_disconnected(self):
        info = SetupWizard.connection_info(
            {"connector": "moonraker", "parameters": {"host": "10.0.0.5"}},
            {"state": "Offline"},
        )

        assert info["connected"] is False
        assert info["connector"] == "moonraker"
        assert info["state"] == "Offline"

    def test_port_strings_become_numbers(self):
        info = SetupWizard.connection_info(
            {"connector": "moonraker", "parameters": {"host": "h", "port": "7125"}},
            None,
        )

        assert info["port"] == 7125

    def test_a_garbage_port_is_ignored(self):
        info = SetupWizard.connection_info(
            {"connector": "moonraker", "parameters": {"host": "h", "port": "http"}},
            None,
        )

        assert info["port"] is None

    def test_the_api_key_value_never_leaves_the_plugin(self):
        secret = "super-secret-api-key"
        info = SetupWizard.connection_info(
            {
                "connector": "moonraker",
                "parameters": {"host": "10.0.0.5", "port": 7125, "apikey": secret},
            },
            {"connector": "moonraker", "apikey": secret, "state": "Operational"},
        )

        assert secret not in repr(info)

    def test_unexpected_types_are_ignored(self):
        """OctoPrint's settings can hold anything after a manual edit."""
        info = SetupWizard.connection_info(["not", "a", "mapping"], [1, 2, 3])

        assert info["connector"] == "serial"
        assert info["connected"] is False

    def test_the_serial_connector_is_the_default_and_uses_the_serial_port(self):
        info = SetupWizard.connection_info(None, None)

        assert info["uses_serial"] is True

    def test_a_connector_setup_does_not_use_the_serial_port(self):
        """Moonraker needs no virtual serial port, so wizard fixes are pointless."""
        info = SetupWizard.connection_info({"connector": "moonraker"}, None)

        assert info["uses_serial"] is False


class TestExpectedStatusResponse:
    """What proves that OctoPrint reached Klipper, per connector.

    On the serial connector the proof is Klipper's "Unable to open config file"
    error, which the serial handshake produces. Other connectors never log that
    line, so any response line they log has to count instead.
    """

    def test_serial_uses_the_config_file_error(self):
        assert (
            SetupWizard.expected_status_response("serial")
            == SetupWizard.EXPECTED_STATUS_ERROR
        )

    def test_a_connector_uses_a_logged_printer_response(self):
        assert SetupWizard.expected_status_response("moonraker") == "<<< "

    def test_an_unknown_connector_uses_a_logged_printer_response(self):
        assert SetupWizard.expected_status_response("mystery") == "<<< "


class TestCheckConfigDir:
    def test_existing_dir_and_file_is_ok(self):
        result = SetupWizard.check_config_dir(
            "/home/sven/printer_data/config",
            "/home/sven/printer_data/config/printer.cfg",
            config_path_exists=True,
            baseconfig_exists=True,
            candidates=["/home/sven/printer_data/config"],
        )
        assert result["ok"] is True
        assert result["status"] == "ok"
        assert result["suggestion"] is None

    def test_suggests_a_detected_kiauh_dir(self):
        result = SetupWizard.check_config_dir(
            "/home/sven/klipper_configs",
            "/home/sven/printer.cfg",
            config_path_exists=True,
            baseconfig_exists=False,
            candidates=["/home/sven/printer_data/config"],
        )
        assert result["ok"] is False
        assert result["status"] == "error"
        assert result["suggestion"] == "/home/sven/printer_data/config"

    def test_no_suggestion_for_the_current_dir(self):
        result = SetupWizard.check_config_dir(
            "/home/sven/printer_data/config",
            "/home/sven/printer_data/config/printer.cfg",
            config_path_exists=False,
            baseconfig_exists=False,
            candidates=["/home/sven/printer_data/config"],
        )
        assert result["suggestion"] is None


class TestFindKiauhConfigDirs:
    def test_finds_printer_data_config_dirs(self):
        found = SetupWizard.find_kiauh_config_dirs(
            patterns=["/home/*/printer_data/config"],
            globber=lambda pattern: ["/home/sven/printer_data/config"],
            isdir=lambda path: True,
        )
        assert found == ["/home/sven/printer_data/config"]

    def test_ignores_paths_that_are_not_directories(self):
        found = SetupWizard.find_kiauh_config_dirs(
            patterns=["/home/*/printer_data/config"],
            globber=lambda pattern: ["/home/sven/printer_data/config"],
            isdir=lambda path: False,
        )
        assert found == []

    def test_dedupes_and_sorts(self):
        found = SetupWizard.find_kiauh_config_dirs(
            patterns=["/home/*/printer_data/config"],
            globber=lambda pattern: [
                "/home/zoe/printer_data/config",
                "/home/ada/printer_data/config",
                "/home/ada/printer_data/config",
            ],
            isdir=lambda path: True,
        )
        assert found == [
            "/home/ada/printer_data/config",
            "/home/zoe/printer_data/config",
        ]


class TestValidateDetectedConfigPath:
    def test_accepts_a_candidate_directory(self, tmp_path):
        path = str(tmp_path)
        assert SetupWizard.validate_detected_config_path(path, [path]) == path

    def test_rejects_a_path_that_is_not_a_candidate(self, tmp_path):
        assert SetupWizard.validate_detected_config_path(str(tmp_path), []) is None

    def test_rejects_a_missing_directory(self, tmp_path):
        path = str(tmp_path / "missing")
        assert SetupWizard.validate_detected_config_path(path, [path]) is None

    def test_rejects_empty_values(self):
        assert SetupWizard.validate_detected_config_path("", [""]) is None
        assert SetupWizard.validate_detected_config_path(None, None) is None


class TestPreferredConfigPath:
    def test_switches_when_the_baseconfig_is_missing(self):
        assert (
            SetupWizard.preferred_config_path(
                "/home/sven/klipper_configs",
                baseconfig_exists=False,
                candidates=["/home/sven/printer_data/config"],
            )
            == "/home/sven/printer_data/config"
        )

    def test_keeps_a_working_baseconfig(self):
        assert (
            SetupWizard.preferred_config_path(
                "/home/sven/klipper_configs",
                baseconfig_exists=True,
                candidates=["/home/sven/printer_data/config"],
            )
            is None
        )

    def test_does_nothing_without_a_candidate(self):
        assert (
            SetupWizard.preferred_config_path(
                "/home/sven/klipper_configs",
                baseconfig_exists=False,
                candidates=[],
            )
            is None
        )


class TestResolvePath:
    def test_expands_tilde(self):
        resolved = SetupWizard.resolve_path("~/klipper09/klipper")
        assert "~" not in resolved
        assert resolved.endswith(os.path.join("klipper09", "klipper"))

    def test_expands_environment_variables(self, monkeypatch):
        monkeypatch.setenv("KLIPPER_TEST_DIR", os.path.join("srv", "klipper"))
        resolved = SetupWizard.resolve_path("$KLIPPER_TEST_DIR")
        assert resolved.endswith(os.path.join("srv", "klipper"))

    def test_normalizes_separators(self):
        resolved = SetupWizard.resolve_path("~/klipper09//klipper/")
        assert "//" not in resolved
        assert not resolved.endswith(os.sep)

    def test_absolute_path_is_kept(self):
        resolved = SetupWizard.resolve_path("/opt/klipper")
        assert resolved == os.path.normpath("/opt/klipper")

    def test_empty_value_returns_empty(self):
        assert SetupWizard.resolve_path("") == ""
        assert SetupWizard.resolve_path(None) == ""


class TestIsOctoprint2:
    def test_rc_is_treated_as_2(self):
        assert SetupWizard.is_octoprint_2("2.0.0rc6") is True

    def test_final_release_is_2(self):
        assert SetupWizard.is_octoprint_2("2.0.0") is True

    def test_newer_major_is_2(self):
        assert SetupWizard.is_octoprint_2("3.1.0") is True

    def test_1_11_is_not_2(self):
        assert SetupWizard.is_octoprint_2("1.11.0") is False

    def test_garbage_is_not_2(self):
        assert SetupWizard.is_octoprint_2("") is False
        assert SetupWizard.is_octoprint_2(None) is False
        assert SetupWizard.is_octoprint_2("not-a-version") is False


class TestFindMissingIncludes:
    def test_reports_missing_include(self, tmp_path):
        cfg = _write(tmp_path / "printer.cfg", "[include gone.cfg]\n")
        result = SetupWizard.find_missing_includes(cfg)
        assert len(result) == 1
        assert result[0]["include"] == "gone.cfg"

    def test_reports_nested_missing_include(self, tmp_path):
        _write(tmp_path / "mid.cfg", "[include gone.cfg]\n")
        cfg = _write(tmp_path / "printer.cfg", "[include mid.cfg]\n")
        result = SetupWizard.find_missing_includes(cfg)
        assert len(result) == 1
        assert result[0]["include"] == "gone.cfg"

    def test_no_errors_when_all_present(self, tmp_path):
        _write(tmp_path / "mcu.cfg", "[mcu]\n")
        cfg = _write(tmp_path / "printer.cfg", "[include mcu.cfg]\n")
        assert SetupWizard.find_missing_includes(cfg) == []

    def test_missing_baseconfig_returns_empty(self, tmp_path):
        assert SetupWizard.find_missing_includes(str(tmp_path / "nope.cfg")) == []


class TestAdditionalPortsPath:
    def test_octoprint_2_uses_serial_connector_path(self):
        assert SetupWizard.additional_ports_path("2.0.0rc6") == [
            "plugins",
            "serial_connector",
            "additionalPorts",
        ]

    def test_octoprint_2_final_uses_serial_connector_path(self):
        assert SetupWizard.additional_ports_path("2.0.0") == [
            "plugins",
            "serial_connector",
            "additionalPorts",
        ]

    def test_octoprint_1_11_uses_legacy_path(self):
        assert SetupWizard.additional_ports_path("1.11.0") == [
            "serial",
            "additionalPorts",
        ]

    def test_octoprint_1_10_uses_legacy_path(self):
        assert SetupWizard.additional_ports_path("1.10.3") == [
            "serial",
            "additionalPorts",
        ]

    def test_unknown_version_falls_back_to_legacy_path(self):
        assert SetupWizard.additional_ports_path("") == ["serial", "additionalPorts"]
        assert SetupWizard.additional_ports_path(None) == [
            "serial",
            "additionalPorts",
        ]


class TestPreferredSerialPort:
    """A modern ``printer_data`` install should stop defaulting to /tmp/printer."""

    def test_upgrades_the_legacy_default(self):
        assert SetupWizard.preferred_serial_port(
            "/tmp/printer", modern_exists=True
        ) == os.path.expanduser(SetupWizard.MODERN_SERIAL_PORT)

    def test_upgrades_an_empty_port(self):
        assert SetupWizard.preferred_serial_port(
            "", modern_exists=True
        ) == os.path.expanduser(SetupWizard.MODERN_SERIAL_PORT)

    def test_keeps_the_legacy_port_when_the_modern_one_is_missing(self):
        assert (
            SetupWizard.preferred_serial_port("/tmp/printer", modern_exists=False)
            is None
        )

    def test_keeps_a_user_chosen_port(self):
        assert (
            SetupWizard.preferred_serial_port("/dev/ttyUSB0", modern_exists=True)
            is None
        )

    def test_keeps_the_modern_port_it_is_already_using(self):
        modern = os.path.expanduser(SetupWizard.MODERN_SERIAL_PORT)
        assert SetupWizard.preferred_serial_port(modern, modern_exists=True) is None


class TestWithSerialPort:
    """The additional-ports list must lose the old entry, not accumulate both."""

    def test_replaces_the_old_port_and_keeps_the_others(self):
        assert SetupWizard.with_serial_port(
            ["/tmp/printer", "/dev/ttyACM0"], "/home/pi/klippy.serial", "/tmp/printer"
        ) == ["/dev/ttyACM0", "/home/pi/klippy.serial"]

    def test_appends_when_the_port_is_missing(self):
        assert SetupWizard.with_serial_port(
            ["/dev/ttyACM0"], "/home/pi/klippy.serial"
        ) == ["/dev/ttyACM0", "/home/pi/klippy.serial"]

    def test_does_not_duplicate_an_entry(self):
        assert SetupWizard.with_serial_port(["/home/pi/klippy.serial"], "/home/pi/klippy.serial") == [
            "/home/pi/klippy.serial"
        ]

    def test_ignores_an_empty_port(self):
        assert SetupWizard.with_serial_port(["/dev/ttyACM0"], "") == ["/dev/ttyACM0"]
        assert SetupWizard.with_serial_port(None, "") == []


class TestValidateDetectedPort:
    """Only a real, existing serial-port file from the candidate list is accepted."""

    def test_accepts_a_candidate_that_exists(self, tmp_path):
        port = tmp_path / "klippy.serial"
        port.write_text("", encoding="utf-8")
        assert SetupWizard.validate_detected_port(str(port), [str(port)]) == str(port)

    def test_rejects_a_path_that_is_not_a_candidate(self, tmp_path):
        port = tmp_path / "klippy.serial"
        port.write_text("", encoding="utf-8")
        assert SetupWizard.validate_detected_port(str(port), ["/tmp/printer"]) is None

    def test_rejects_a_candidate_that_does_not_exist(self, tmp_path):
        port = str(tmp_path / "klippy.serial")
        assert SetupWizard.validate_detected_port(port, [port]) is None

    def test_rejects_a_relative_path(self):
        assert SetupWizard.validate_detected_port("klippy.serial", ["klippy.serial"]) is None

    def test_rejects_an_empty_value(self):
        assert SetupWizard.validate_detected_port("", []) is None
        assert SetupWizard.validate_detected_port(None, []) is None
