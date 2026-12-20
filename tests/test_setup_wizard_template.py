"""Tests for the Setup Wizard's item template.

Every missing section is listed as inline code, e.g. ``[virtual_sdcard]``. The
wizard links that name to the section's Klipper Config_Reference anchor, so the
link has to live inside the ``<code>`` element and every item without a docs
URL still needs its plain label.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "octoprint_klipper" / "templates" / "klipper_setup_wizard_dialog.jinja2"
JS = ROOT / "octoprint_klipper" / "static" / "js" / "klipper_setup_wizard.js"


def _item_template():
    source = TEMPLATE.read_text(encoding="utf-8")
    match = re.search(
        r"<li data-bind=\"css: 'klipper-wizard-item-' \+ severity\">(.*?)</li>",
        source,
        re.DOTALL,
    )
    assert match, "the wizard item template moved or lost its severity binding"
    return match.group(1)


def test_the_section_name_links_to_its_docs_inside_the_code_block():
    code = re.search(r"<code>(.*?)</code>", _item_template(), re.DOTALL)
    assert code, "the item label is no longer inline code"

    inner = code.group(1)
    assert "href: docs" in inner
    assert "text: label" in inner


def test_an_item_without_docs_keeps_a_plain_text_label():
    blocks = re.findall(
        r"<!--\s*ko\s+ifnot.*?-->(.*?)<!--\s*/ko\s*-->", _item_template(), re.DOTALL
    )
    assert any("text: label" in block for block in blocks)


def test_missing_sections_pass_the_backend_docs_url_to_the_items():
    assert "docs: e.docs" in JS.read_text(encoding="utf-8")


def test_the_required_sections_step_links_the_config_reference():
    assert "https://www.klipper3d.org/Config_Reference.html" in JS.read_text(
        encoding="utf-8"
    )


def test_the_serial_hint_uses_the_backend_response_token():
    """The backend picks the text shown as the expected serial answer.

    It is only a hint now (any reply verifies the connection), so the wizard
    must still take it from ``expected_status_response()`` rather than
    hardcoding the serial-only text.
    """
    source = JS.read_text(encoding="utf-8")

    assert "expected_status_response" in source
    assert "expected_status_error" not in source


def test_status_verification_accepts_any_printer_reply():
    """An error reply proves the connection too.

    The serial handshake's "Unable to open config file" cannot be relied on —
    it can arrive before the capture starts — and a printer in its error state
    answers with "!! ..." instead. Waiting for one exact text timed out while
    the terminal plainly showed replies.
    """
    source = JS.read_text(encoding="utf-8")

    assert "var isPrinterResponse = function" in source
    assert 'indexOf(">>> ") !== 0' in source
    assert "if (isPrinterResponse(line))" in source
    assert "line.indexOf(expected)" not in source


def test_the_connect_step_offers_the_connection_method():
    """The method is chosen inside the wizard, not in the panel behind it.

    Opening the wizard must not require knowing that the connection panel has
    to be set up first, so the step shows OctoPrint's connectors itself.
    """
    source = JS.read_text(encoding="utf-8")
    html = TEMPLATE.read_text(encoding="utf-8")

    assert "connectorChoices" in source
    assert "connectorOptions" in source
    assert "klipper_wizard_connector" in html
    assert "$root.verifyConnector" in html


def test_the_wizard_connector_starts_from_the_backend_state():
    source = JS.read_text(encoding="utf-8")

    assert "if (!self.verifyConnector() && s.connection)" in source


def test_connect_and_verify_prefers_the_selected_method():
    """The step's selector wins; panel selection and state are only fallbacks."""
    source = JS.read_text(encoding="utf-8")

    assert "self.verifyConnector() ||" in source
    assert "connectViaConnector(connector, defaults)" in source


def test_connect_and_verify_rereads_the_state_after_connecting():
    """The state read before connecting can describe a different connector."""
    source = JS.read_text(encoding="utf-8")

    assert "_refreshThenSendStatus" in source


def test_the_serial_step_is_gated_by_the_backend_serial_flag():
    """Connector setups have no virtual serial port to check or fix."""
    source = JS.read_text(encoding="utf-8")

    assert "s.connection.uses_serial" in source
