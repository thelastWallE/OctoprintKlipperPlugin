"""Responses from non-serial connectors must reach OctoKlipper.

OctoPrint 2.0 connector plugins (e.g. the Moonraker Connector) do not run the
``octoprint.comm.protocol.gcode.received`` hook. They log the printer's answers
through OctoPrint's printer log instead, which arrives at a
``PrinterCallback.on_printer_add_log``. These tests pin that path down.
"""
from octoprint_klipper import KlipperPlugin, KlipperPrinterCallback

import types
from unittest import mock


def bind(plugin_self, *names):
    """Attach the real methods to the mock so they reach each other."""
    for name in names:
        setattr(
            plugin_self,
            name,
            types.MethodType(getattr(KlipperPlugin, name), plugin_self),
        )


def connector_state(connector):
    return {"connector": connector, "host": "10.0.0.5", "port": 7125}


def test_moonraker_log_lines_are_handled_like_serial_responses(plugin_self):
    plugin_self._printer.connection_state = connector_state("moonraker")
    bind(plugin_self, "_handle_response_line")
    caught = []
    plugin_self.save_config_caught = lambda: caught.append(True)

    KlipperPlugin.handle_printer_log_line(plugin_self, "<<< // SAVE_CONFIG")

    assert caught == [True]


def test_serial_log_lines_are_left_to_the_gcode_hook(plugin_self):
    """The serial connector reaches the plugin through the received hook."""
    plugin_self._printer.connection_state = connector_state("serial")
    caught = []
    plugin_self.save_config_caught = lambda: caught.append(True)

    KlipperPlugin.handle_printer_log_line(plugin_self, "// SAVE_CONFIG")

    assert caught == []


def test_blank_and_missing_log_lines_are_skipped(plugin_self):
    plugin_self._printer.connection_state = connector_state("moonraker")
    plugin_self._handle_response_line = mock.MagicMock()

    KlipperPlugin.handle_printer_log_line(plugin_self, "   ")
    KlipperPlugin.handle_printer_log_line(plugin_self, None)

    plugin_self._handle_response_line.assert_not_called()


def test_missing_connection_state_does_not_raise(plugin_self):
    plugin_self._printer.connection_state = None
    caught = []
    plugin_self.save_config_caught = lambda: caught.append(True)

    KlipperPlugin.handle_printer_log_line(plugin_self, "// SAVE_CONFIG")

    assert caught == []


def test_printer_callback_forwards_log_lines(plugin_self):
    callback = KlipperPrinterCallback(plugin_self)

    callback.on_printer_add_log("<<< // SAVE_CONFIG")

    plugin_self.handle_printer_log_line.assert_called_once_with("<<< // SAVE_CONFIG")


def test_printer_callback_is_a_real_printer_callback(plugin_self):
    """OctoPrint's register_callback() warns (and refuses to type-check) else."""
    import octoprint.printer

    assert isinstance(KlipperPrinterCallback(plugin_self), octoprint.printer.PrinterCallback)


def test_printer_callback_is_registered_only_once(plugin_self):
    plugin_self._printer_callback = None

    KlipperPlugin._register_printer_callback(plugin_self)
    KlipperPlugin._register_printer_callback(plugin_self)

    plugin_self._printer.register_callback.assert_called_once()
    assert isinstance(
        plugin_self._printer.register_callback.call_args.args[0],
        KlipperPrinterCallback,
    )


def test_unregister_without_a_callback_is_a_no_op(plugin_self):
    plugin_self._printer_callback = None

    KlipperPlugin._unregister_printer_callback(plugin_self)

    plugin_self._printer.unregister_callback.assert_not_called()


def test_unregister_removes_a_registered_callback(plugin_self):
    plugin_self._printer_callback = None
    KlipperPlugin._register_printer_callback(plugin_self)
    callback = plugin_self._printer.register_callback.call_args.args[0]

    KlipperPlugin._unregister_printer_callback(plugin_self)

    plugin_self._printer.unregister_callback.assert_called_once_with(callback)
    assert plugin_self._printer_callback is None


def test_startup_registers_and_shutdown_unregisters_the_callback(plugin_self):
    plugin_self._printer_callback = None
    bind(plugin_self, "_register_printer_callback", "_unregister_printer_callback")

    KlipperPlugin.on_after_startup(plugin_self)
    plugin_self._printer.register_callback.assert_called_once()

    KlipperPlugin.on_shutdown(plugin_self)
    plugin_self._printer.unregister_callback.assert_called_once()


def test_gcode_received_hook_still_returns_the_line(plugin_self):
    bind(plugin_self, "_handle_response_line")

    assert KlipperPlugin.on_parse_gcode(plugin_self, None, "// hello") == "// hello"
