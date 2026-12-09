"""Tests for the config file listing response.

The editor modal shows the directory it is browsing, so the listing response
must carry the resolved absolute config path.
"""
from types import SimpleNamespace
from unittest import mock

from flask import Flask

from octoprint_klipper import KlipperPlugin


def test_listing_reports_the_resolved_config_path(plugin_self, monkeypatch):
    plugin_self._get_file_list = lambda *args, **kwargs: []
    plugin_self._resolve_config_path = lambda *args, **kwargs: (
        "/home/sven/printer_data/config"
    )
    usage_paths = []

    def fake_disk_usage(path):
        usage_paths.append(path)
        return SimpleNamespace(free=1, total=2)

    monkeypatch.setattr("octoprint_klipper.psutil.disk_usage", fake_disk_usage)

    app = Flask(__name__)
    with app.test_request_context("/?recursive=false&force=false"), mock.patch(
        "octoprint_klipper.flask.jsonify"
    ) as jsonify:
        jsonify.return_value = "response"
        # __wrapped__ skips the permission decorator; the path reporting is
        # what this test covers.
        KlipperPlugin.list_config_files.__wrapped__(plugin_self)

    payload = jsonify.call_args.args[0]
    assert payload["data"]["path"] == "/home/sven/printer_data/config"
    assert usage_paths == ["/home/sven/printer_data/config"]
