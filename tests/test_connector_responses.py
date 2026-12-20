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


# -- response-driven tools over a connector -----------------------------------
#
# These pin the parser behaviour the tools rely on (config reload after
# SAVE_CONFIG, probe/BLTouch messages, firmware version, error lines). The
# connector logs both directions, so the sent direction ("">>> "``) has to be
# routed like the gcode sent hook, which only the serial connector runs.


def respond(plugin_self, *lines):
    """Feed connector log lines through the plugin with the real parser."""
    plugin_self._printer.connection_state = connector_state("moonraker")
    bind(
        plugin_self,
        "handle_printer_log_line",
        "_handle_sent_line",
        "_handle_response_line",
        "write_parsing_response_buffer",
    )
    plugin_self._message = ""
    plugin_self._get_next_receive = False
    for line in lines:
        KlipperPlugin.handle_printer_log_line(plugin_self, line)


def test_save_config_response_reloads_the_config(plugin_self):
    caught = []
    plugin_self.save_config_caught = lambda: caught.append(True)

    respond(plugin_self, "<<< // SAVE_CONFIG")

    assert caught == [True]


def test_save_config_command_reloads_the_config(plugin_self):
    """The sent hook does not run for connectors; their command log does."""
    caught = []
    plugin_self.save_config_caught = lambda: caught.append(True)

    respond(plugin_self, ">>> SAVE_CONFIG")

    assert caught == [True]


def test_other_sent_commands_do_not_trigger_a_reload(plugin_self):
    caught = []
    plugin_self.save_config_caught = lambda: caught.append(True)

    respond(plugin_self, ">>> M117 SAVE_CONFIG_TEST", ">>> PID_CALIBRATE HEATER=extruder TARGET=200")

    assert caught == []


def test_probe_messages_reach_the_octoklipper_log(plugin_self):
    logged = []

    with mock.patch(
        "octoprint_klipper.logger.log_info",
        side_effect=lambda _plugin, msg, **kwargs: logged.append(msg),
    ):
        respond(plugin_self, "<<< // probe at 10.000,20.000 is z=1.234000")

    assert logged == [" probe at 10.000,20.000 is z=1.234000"]


def test_error_lines_are_logged_as_errors(plugin_self):
    errors = []

    with mock.patch(
        "octoprint_klipper.logger.log_error",
        side_effect=lambda _plugin, msg, **kwargs: errors.append(msg),
    ):
        respond(plugin_self, "<<< !! Move out of range: 300.000 0.000 0.000 [0.000]")

    assert errors == ["Move out of range: 300.000 0.000 0.000 [0.000]"]


def test_connector_state_errors_are_logged_without_prefix_padding(plugin_self):
    """The connector reports Klipper's state as "!!! <text>".

    Stripping only the exclamation marks left the separating space behind, so
    the log and the error popup read " Klipper experienced an error ...".
    """
    errors = []

    with mock.patch(
        "octoprint_klipper.logger.log_error",
        side_effect=lambda _plugin, msg, **kwargs: errors.append(msg),
    ):
        respond(plugin_self, "<<< !!! Klipper experienced an error during startup")

    assert errors == ["Klipper experienced an error during startup"]


def test_consecutive_comment_lines_are_buffered_then_flushed(plugin_self):
    logged = []

    with mock.patch(
        "octoprint_klipper.logger.log_info",
        side_effect=lambda _plugin, msg, **kwargs: logged.append(msg),
    ):
        respond(
            plugin_self,
            "<<< // Statistics:",
            "<<< //  extruder: 1.0",
            "<<< ok",
        )

    assert logged == [" Statistics:  extruder: 1.0"]


def test_firmware_version_response_is_reported(plugin_self):
    sent = []

    with mock.patch(
        "octoprint_klipper.extra.send_message",
        side_effect=lambda _plugin, **kwargs: sent.append(kwargs),
    ):
        respond(
            plugin_self,
            "<<< FIRMWARE_NAME: Klipper FIRMWARE_VERSION: v0.12.0-1-g1234567",
        )

    assert sent == [{"type": "version", "subtype": "firmware", "payload": "v0.12.0-1-g1234567"}]
