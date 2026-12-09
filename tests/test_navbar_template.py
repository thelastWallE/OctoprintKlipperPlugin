"""Tests for the templates that carry the Moonraker notice to the UI.

OctoPrint renders plugin templates with every template var prefixed by
``plugin_<identifier>_`` (see ``octoprint.server.views``), so a template that
reads the bare name renders nothing and the notice never shows up.
"""
from pathlib import Path

import jinja2
import pytest

TEMPLATES = Path(__file__).resolve().parent.parent / "octoprint_klipper" / "templates"


@pytest.fixture
def render_navbar():
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATES)), autoescape=True
    )
    template = env.get_template("klipper_navbar.jinja2")

    def render(**variables):
        return template.render(**variables)

    return render


def test_navbar_carries_the_notice_with_octoprints_plugin_prefix(render_navbar):
    html = render_navbar(
        plugin_klipper_moonraker_notice="the notice",
        plugin_klipper_moonraker_notice_version="0.1.2",
    )

    assert 'id="klipper-moonraker-notice"' in html
    assert 'data-notice="the notice"' in html
    assert 'data-version="0.1.2"' in html


def test_navbar_has_no_notice_element_without_the_connector(render_navbar):
    assert "klipper-moonraker-notice" not in render_navbar()


def test_navbar_escapes_the_notice(render_navbar):
    html = render_navbar(
        plugin_klipper_moonraker_notice='a "note" & more',
        plugin_klipper_moonraker_notice_version="0.1.2",
    )

    assert 'data-notice="a &#34;note&#34; &amp; more"' in html


def test_template_vars_match_the_prefix_octoprint_uses(plugin_self):
    from octoprint_klipper import KlipperPlugin

    plugin_self._moonraker_info = {"version": "0.1.2"}
    plugin_self._resolve_logpath.return_value = "C:/tmp"
    plugin_self._resolve_config_path.return_value = "C:/tmp"
    plugin_self._resolve_baseconfig.return_value = "C:/tmp"

    variables = KlipperPlugin.get_template_vars(plugin_self)

    # The template reads these names with OctoPrint's prefix; the bare names
    # are what the server prefixes, so both sides must agree.
    assert "moonraker_notice" in variables
    assert "moonraker_notice_version" in variables
