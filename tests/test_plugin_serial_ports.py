"""Tests for the plugin's serial-port candidates.

Klipper (as installed by KIAUH) writes ``~/printer_data/comms/klippy.serial`` as
a symlink to a pty. The link only resolves while Klipper runs, and ``~`` is the
home of the user OctoPrint runs as, which is not necessarily the user that
installed Klipper.
"""
import os

from octoprint_klipper import KlipperPlugin
from octoprint_klipper.modules import SetupWizard


def test_candidates_include_a_dangling_modern_port(plugin_self, monkeypatch):
    monkeypatch.setattr(SetupWizard.os.path, "lexists", lambda path: True)
    monkeypatch.setattr(SetupWizard, "find_modern_serial_ports", lambda: [])

    candidates = KlipperPlugin._serial_port_candidates(plugin_self)

    assert os.path.expanduser(SetupWizard.MODERN_SERIAL_PORT) in candidates


def test_candidates_include_ports_from_other_homes(plugin_self, monkeypatch):
    other = os.path.abspath(
        os.path.join("home", "sven", "printer_data", "comms", "klippy.serial")
    )
    monkeypatch.setattr(SetupWizard.os.path, "lexists", lambda path: False)
    monkeypatch.setattr(SetupWizard, "find_modern_serial_ports", lambda: [other])

    candidates = KlipperPlugin._serial_port_candidates(plugin_self)

    assert candidates == [other]


def test_candidates_do_not_repeat_the_same_port(plugin_self, monkeypatch):
    modern = os.path.expanduser(SetupWizard.MODERN_SERIAL_PORT)
    monkeypatch.setattr(SetupWizard.os.path, "lexists", lambda path: True)
    monkeypatch.setattr(SetupWizard, "find_modern_serial_ports", lambda: [modern])

    candidates = KlipperPlugin._serial_port_candidates(plugin_self)

    assert candidates == [modern]
