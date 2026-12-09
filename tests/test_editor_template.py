"""Tests for the config editor template's upload button.

The file input carries the jQuery-File-Upload widget. If Knockout removes it
from the DOM (e.g. behind a ``ko ifnot``), the widget is gone with it and every
later upload silently stops working — the button is still there, but selecting
a file does nothing.
"""
import re
from pathlib import Path

TEMPLATE = (
    Path(__file__).resolve().parent.parent
    / "octoprint_klipper"
    / "templates"
    / "klipper_editor.jinja2"
)


def _conditional_blocks(source):
    """Return the inner HTML of every ``<!-- ko ifnot -->`` block."""
    return re.findall(
        r"<!--\s*ko\s+ifnot.*?-->(.*?)<!--\s*/ko\s*-->", source, re.DOTALL
    )


def test_the_upload_input_is_never_removed_from_the_dom():
    source = TEMPLATE.read_text(encoding="utf-8")

    assert 'id="klipperconfig_upload"' in source
    for block in _conditional_blocks(source):
        assert "klipperconfig_upload" not in block


def test_the_upload_label_stays_translatable():
    source = TEMPLATE.read_text(encoding="utf-8")

    assert "{{ _('Upload') }}" in source
