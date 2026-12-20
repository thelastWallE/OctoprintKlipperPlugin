"""The replacement connection panel must keep OctoPrint's save option.

OctoKlipper replaces OctoPrint's connection dialog, which offers "Set as default
connection settings". Without that option the chosen connector and its
parameters are forgotten with the next browser session, so OctoPrint falls back
to the default (serial) connector — and the Setup Wizard then describes and
verifies the wrong connection.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "octoprint_klipper" / "templates" / "klipper_sidebar.jinja2"
JS = ROOT / "octoprint_klipper" / "static" / "js" / "klipper.js"


def _connector_option_blocks():
    return re.findall(
        r"\{%\s*if templates\.connection_options is defined\s*%\}(.*?)\{%\s*endif\s*%\}",
        TEMPLATE.read_text(encoding="utf-8"),
        re.DOTALL,
    )


def test_the_panel_offers_the_default_settings_option():
    html = TEMPLATE.read_text(encoding="utf-8")

    assert "saveConnectionSettings" in html
    assert "Set as default connection settings" in html


def test_the_option_only_exists_where_connectors_do():
    """OctoPrint 1.11 has no connector options and cannot save them."""
    assert any(
        "saveConnectionSettings" in block for block in _connector_option_blocks()
    )


def test_the_save_flag_is_only_sent_when_checked():
    source = JS.read_text(encoding="utf-8")

    assert "self.saveConnectionSettings = ko.observable(false)" in source
    assert "data.save = true" in source


def test_the_option_resets_after_a_successful_connect():
    """OctoPrint resets its own checkbox too, so it cannot save silently."""
    source = JS.read_text(encoding="utf-8")

    assert "self.saveConnectionSettings(false)" in source
