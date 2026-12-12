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


def test_status_verification_reads_the_backend_response_token():
    """The token differs per connector (serial handshake error vs. log line).

    The backend picks it in ``expected_status_response()``; the wizard must use
    that field. Matching the serial-only text over a connector would always
    time out.
    """
    source = JS.read_text(encoding="utf-8")

    assert "expected_status_response" in source
    assert "expected_status_error" not in source


def test_the_serial_step_is_gated_by_the_backend_serial_flag():
    """Connector setups have no virtual serial port to check or fix."""
    source = JS.read_text(encoding="utf-8")

    assert "s.connection.uses_serial" in source
