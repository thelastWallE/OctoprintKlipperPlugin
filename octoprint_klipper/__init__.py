# -*- coding: utf-8 -*-
# <Octoprint Klipper Plugin>

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.

# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.

# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

from __future__ import absolute_import, division, print_function, unicode_literals
import glob
import io
import logging
import os
import threading
import re
import platform
import tempfile
import psutil
import time

import flask
import octoprint.filemanager
import octoprint.filemanager.storage
import octoprint.filemanager.util
import octoprint.plugin
import octoprint.plugin.core
import octoprint.printer

from flask_babel import gettext
from octoprint.access.permissions import ADMIN_GROUP, Permissions
from octoprint.server.util.flask import get_json_command_from_request
from octoprint.server import NO_CONTENT
from octoprint.settings import valid_boolean_trues
from octoprint.util import get_formatted_size, is_hidden_path, time_this
from octoprint.util import version as octoprint_version

try:
    from octoprint.plugins.serial_connector.serial_comm import parse_firmware_line
except ImportError:
    from octoprint.util.comm import parse_firmware_line
from octoprint.filemanager.storage import LocalFileStorage

try:
    from urllib.parse import quote as urlquote
except ImportError:
    from urllib import quote as urlquote  # noqa: F401

import octoprint_klipper.utils.logger as logger
from octoprint_klipper.migration import migrate as migrate_module
import octoprint_klipper.utils.extra as extra
import octoprint_klipper.utils.servicefile as servicefile
import octoprint_klipper.utils.repo_handler as repo_handler
from octoprint_klipper.config_tools import CfgUtils as cfg_utils

from .modules import Heaters
from .modules import KlipperLogAnalyzer
from .modules import KlipperMacroParser
from .modules import SaveVariables
from .modules import SetupWizard

MAX_UPLOAD_SIZE = 5 * 1024 * 1024  # 5Mb
_FILE_DESTINATION = "klipper_configs"

RESTART_COMMAND_SETTINGS = {
    "HOST": "restart_host_command",
    "FIRMWARE": "restart_firmware_command",
    "SYSTEMCOMMAND": "restart_service_system_command",
}


def _sudo_password_required(output):
    """Whether a failed command only failed because sudo had no password."""
    text = (output or "").lower()
    return (
        "a password is required" in text
        or "a terminal is required to read the password" in text
        or "no tty present" in text
        or "no askpass program specified" in text
    )


# Set here the actual settings version
# The automatic migration process needs this
SETTINGS_VERSION = 7


class KlipperPrinterCallback(octoprint.printer.PrinterCallback):
    """Hands connector gcode logs to the plugin.

    OctoPrint's ``PrinterCallback`` is the only way a connector that does not
    run the serial machinery can reach a plugin: the Moonraker Connector funnels
    ``notify_gcode_response`` into ``Printer.on_printer_logs``, which ends up
    here as ``on_printer_add_log``. Every other callback is left to its default
    (which does nothing), so this never interferes with OctoPrint's own state.
    """

    def __init__(self, plugin):
        super().__init__()
        self._plugin = plugin

    def on_printer_add_log(self, data):
        self._plugin.handle_printer_log_line(data)


class KlipperPlugin(
    octoprint.plugin.StartupPlugin,
    octoprint.plugin.TemplatePlugin,
    octoprint.plugin.SettingsPlugin,
    octoprint.plugin.AssetPlugin,
    octoprint.plugin.SimpleApiPlugin,
    octoprint.plugin.EventHandlerPlugin,
    octoprint.plugin.BlueprintPlugin,
):
    _message = ""
    _reload_config_lock = False
    _latest_klipper_remote_tag = ""
    _latest_octoklipper_remote_tag = ""
    _git_version = ""
    _get_next_receive = False

    _file_cache = {}
    _file_cache_mutex = threading.RLock()

    def __init__(self):
        self._logger = logging.getLogger("octoprint.plugins.klipper")
        self._octoklipper_logger = logging.getLogger("octoprint.plugins.klipper.debug")
        self._get_throttled = lambda: False
        self._install_task = None
        self._printer_callback = None

    # -- Startup Plugin
    def on_startup(self, host, port):
        from octoprint.logging.handlers import CleaningTimedRotatingFileHandler

        octoklipper_logging_handler = CleaningTimedRotatingFileHandler(
            self._settings.get_plugin_logfile_path(postfix="debug"),
            when="D",
            backupCount=3,
        )
        octoklipper_logging_handler.setFormatter(
            logging.Formatter("[%(asctime)s] %(levelname)s: %(message)s")
        )
        octoklipper_logging_handler.setLevel(logging.DEBUG)

        self._octoklipper_logger.addHandler(octoklipper_logging_handler)
        self._octoklipper_logger.setLevel(
            logging.DEBUG
            if self._settings.get_boolean(["configuration", "debug_logging"])
            else logging.INFO
        )
        self._octoklipper_logger.propagate = False

        helpers = self._plugin_manager.get_helpers("pi_support", "get_throttled")
        if helpers and "get_throttled" in helpers:
            self._get_throttled = helpers["get_throttled"]
            if self._settings.get_boolean(["configuration", "ignore_throttled"]):
                self._logger.warning(
                    "!!! THROTTLE STATE IGNORED !!! You have configured the OctoKlipper plugin to ignore an active throttle state of the underlying system. You might run into stability issues or outright corrupt your install. Consider fixing the throttling issue instead of suppressing it."
                )
                self._octoklipper_logger.warning(
                    "!!! THROTTLE STATE IGNORED !!! You have configured the OctoKlipper plugin to ignore an active throttle state of the underlying system. You might run into stability issues or outright corrupt your install. Consider fixing the throttling issue instead of suppressing it."
                )

        self.storage = LocalFileStorage(
            os.path.expanduser(self._settings.get(["configuration", "config_path"])),
            create=True,
            really_universal=True,
        )
        # Display name shown in the OctoPrint 2.0 file manager storage selector.
        # Set at startup (not localized per-request), so use the literal name.
        self.storage.name = "Klipper Konfigs"
        self._file_manager.add_storage(_FILE_DESTINATION, self.storage)

    def _additional_ports_path(self):
        """Settings path holding OctoPrint's additional serial ports.

        OctoPrint 2.0 moved the serial settings to ``plugins.serial_connector.*``
        and installs a read-only compatibility overlay for the legacy
        ``serial.*`` paths, so writes to the old path are silently dropped
        ("Prevented write of ... to deprecated settings path"). Writing to the
        wrong path means the Klipper virtual serial port never appears in
        OctoPrint's port list.
        """
        return SetupWizard.additional_ports_path(
            octoprint_version.get_octoprint_version_string()
        )

    def _klipper_service_state(self):
        """Query the Klipper host service state.

        Klipper's host software is Linux-only, so on other platforms there is no
        service to query and this returns ``unknown`` without running anything.
        ``systemctl is-active`` is read-only and needs no privileges.

        Returns:
            str: ``running``, ``stopped``, ``failed`` or ``unknown``.
        """
        if platform.system() != "Linux":
            return "unknown"

        name = SetupWizard.parse_service_name(
            self._settings.get(["configuration", "restart_service_system_command"])
        )
        if not name:
            name = SetupWizard.KLIPPER_SERVICE_CANDIDATES[0]

        output, _success = extra.execute_command(
            self, "systemctl is-active {}".format(name)
        )
        return SetupWizard.interpret_service_state(output)

    def _get_error_handling(self):
        """OctoPrint's "what to do on an unhandled printer error" setting.

        OctoPrint 2.0 exposes a single ``errorHandling`` enum. 1.11 has no such
        setting — it stores the same intent as two booleans — so the value is
        derived from those.

        Returns:
            str: ``disconnect``, ``cancel`` or ``ignore``.
        """
        if SetupWizard.is_octoprint_2(octoprint_version.get_octoprint_version_string()):
            return self._settings.global_get(
                ["plugins", "serial_connector", "errorHandling"]
            )
        return SetupWizard.error_handling_from_settings(
            self._settings.global_get(["serial", "disconnectOnErrors"]),
            self._settings.global_get(["serial", "ignoreErrorsFromFirmware"]),
        )

    def _set_error_handling(self, value):
        """Write OctoPrint's error handling setting, version-appropriately.

        On 1.11 this writes the two booleans that encode the same intent;
        ``serial.errorHandling`` does not exist there, which is why writing it
        appeared to succeed but never took effect.

        Clients cache the whole settings tree, so they are told to reload:
        otherwise OctoPrint's own serial settings keep showing the value from
        before the fix, and a later save from that stale tree writes it back.
        """
        if SetupWizard.is_octoprint_2(octoprint_version.get_octoprint_version_string()):
            self._settings.global_set(
                ["plugins", "serial_connector", "errorHandling"], value
            )
        else:
            for key, boolean in SetupWizard.error_handling_to_settings(value).items():
                self._settings.global_set(["serial", key], boolean)
        # force: the in-memory value can equal the requested one while the file
        # still holds the old one, and Settings.save() skips untouched paths.
        self._settings.save(force=True, trigger_event=True)

    def _config_path_candidates(self):
        """KIAUH config directories we suggest and accept as a wizard fix.

        Klipper reads ``printer.cfg`` from ``~/printer_data/config``; KIAUH
        installs it under the home of the user that ran it, which may differ
        from the user OctoPrint runs as. Only directories that actually hold a
        ``printer.cfg`` are offered — switching to an empty one gains nothing.
        """
        candidates = []
        modern = os.path.expanduser(SetupWizard.MODERN_CONFIG_DIR)
        for path in [modern] + SetupWizard.find_kiauh_config_dirs():
            if (
                path
                and path not in candidates
                and os.path.isfile(os.path.join(path, "printer.cfg"))
            ):
                candidates.append(path)
        return candidates

    def _serial_port_candidates(self):
        """Klipper serial ports we suggest and accept as a wizard fix.

        ``lexists`` (not ``exists``): Klipper writes klippy.serial as a symlink
        to a pty that only resolves while Klipper runs. KIAUH also installs
        Klipper under the home of the user that ran it, which is not necessarily
        the user OctoPrint runs as, so other homes are searched too.
        """
        candidates = []
        modern = os.path.expanduser(SetupWizard.MODERN_SERIAL_PORT)
        if os.path.lexists(modern):
            candidates.append(modern)
        for path in SetupWizard.find_modern_serial_ports():
            if path not in candidates:
                candidates.append(path)
        return candidates

    def on_after_startup(self):
        self._notify_about_moonraker_connector()
        self._register_printer_callback()

        klipper_port = self._settings.get(["connection", "port"])
        ports_path = self._additional_ports_path()
        additional_ports = self._settings.global_get(ports_path) or []
        self._octoklipper_debug = self._settings.get_boolean(
            ["configuration", "debug_logging"]
        )

        # Klipper (KIAUH) reads printer.cfg from ~/printer_data/config, which is
        # also the default now; older versions defaulted to ~/klipper_configs,
        # so their uploads landed where Klipper never looks. Switch once, but
        # only when the configured base config is missing — a working setup is
        # never touched.
        configured_config_path = self._resolve_config_path()
        detected_config_path = SetupWizard.preferred_config_path(
            configured_config_path,
            os.path.isfile(self._resolve_baseconfig()),
            candidates=self._config_path_candidates(),
        )
        if detected_config_path:
            baseconfig = os.path.join(detected_config_path, "printer.cfg")
            self._settings.set(["configuration", "config_path"], detected_config_path)
            if os.path.isfile(baseconfig):
                self._settings.set(["configuration", "baseconfig"], baseconfig)
            self._settings.save()
            logger.log_info(
                self,
                "Switched the klipper config directory from {} to {}.".format(
                    configured_config_path, detected_config_path
                ),
                only_logging=False,
            )

        # A connector setup (e.g. Moonraker) has no virtual serial port;
        # registering one would only add a dead entry to OctoPrint's port list.
        connection = SetupWizard.connection_info(
            self._settings.global_get(["printerConnection", "preferred"]), None
        )
        if not connection["uses_serial"]:
            return

        # OctoPrint passes additional ports to glob.glob(), which does not
        # expand "~" or environment variables, so a tilde path never shows up in
        # its port list and cannot be opened. Older versions stored the modern
        # port as "~/printer_data/comms/klippy.serial", so expand it once.
        klipper_port, additional_ports, expanded = SetupWizard.normalize_serial_ports(
            klipper_port, additional_ports
        )
        if expanded:
            self._settings.set(["connection", "port"], klipper_port)
            self._settings.global_set(ports_path, additional_ports)
            self._settings.save()
            logger.log_info(
                self,
                "Expanded the klipper serial port settings to absolute paths.",
                only_logging=False,
            )

        # Modern Klipper writes its virtual serial port to
        # ~/printer_data/comms/klippy.serial and never creates /tmp/printer, so
        # the legacy default can never work on such an install. Upgrade it once
        # the modern port file shows up (a port the user chose is left alone).
        modern_port = SetupWizard.preferred_serial_port(
            klipper_port,
            os.path.lexists(os.path.expanduser(SetupWizard.MODERN_SERIAL_PORT)),
        )
        if modern_port:
            additional_ports = SetupWizard.with_serial_port(
                additional_ports, modern_port, klipper_port
            )
            self._settings.set(["connection", "port"], modern_port)
            self._settings.global_set(ports_path, additional_ports)
            self._settings.save()
            logger.log_info(
                self,
                "Switched the klipper serial port from {} to {}.".format(
                    klipper_port, modern_port
                ),
                only_logging=False,
            )
            klipper_port = modern_port

        if klipper_port and klipper_port not in additional_ports:
            additional_ports.append(klipper_port)
            self._settings.global_set(ports_path, additional_ports)
            self._settings.save()
            logger.log_info(
                self,
                "Added klipper serial port {} to list of additional ports.".format(
                    klipper_port
                ),
                only_logging=False,
            )

    def on_shutdown(self):
        self._unregister_printer_callback()

    def _notify_about_moonraker_connector(self):
        """Tell the user when the Moonraker Connector is installed.

        OctoKlipper works through the connector (its gcode log is read by
        ``handle_printer_log_line``), but the connector is still experimental
        and only targets OctoPrint 2.0, so the user should know both before
        wondering about rough edges. The UI renders its own copy of the note
        through ``get_template_vars``, which looks the plugin up per render
        (clients connect after the startup message went out — nobody is
        connected yet when the server starts).
        """
        notice = SetupWizard.moonraker_startup_notice(
            self._plugin_manager.get_plugin_info(SetupWizard.MOONRAKER_CONNECTOR_ID)
        )
        if not notice:
            return

        self._logger.warning(notice)
        self._plugin_manager.send_plugin_message(
            self._identifier,
            {
                "type": "PopUp",
                "subtype": "notice",
                "title": gettext("Moonraker Connector"),
                "payload": notice,
            },
        )

    # -- Settings Plugin

    def get_additional_permissions(self, *args, **kwargs):
        return [
            {
                "key": "CONFIG",
                "name": "Config Klipper",
                "description": gettext("Allows to config klipper"),
                "default_groups": [ADMIN_GROUP],
                "dangerous": True,
                "roles": ["admin"],
            },
            {
                "key": "FILES_LIST",
                "name": "List Klipper Files",
                "description": gettext("Allows to list klipper files"),
                "default_groups": [ADMIN_GROUP],
                "dangerous": False,
                "roles": ["admin"],
            },
            {
                "key": "MACRO",
                "name": "Use Klipper Macros",
                "description": gettext("Allows to use klipper macros"),
                "default_groups": [ADMIN_GROUP],
                "dangerous": True,
                "roles": ["admin"],
            },
        ]

    def get_settings_defaults(self):
        # TODO #69 put some settings on the localStorage
        return dict(
            connection=dict(
                # Absolute on purpose: OctoPrint passes additional ports to
                # glob.glob(), which does not expand "~", so a tilde default
                # never appears in its port list.
                port=SetupWizard.absolute_serial_port(SetupWizard.MODERN_SERIAL_PORT)
                or SetupWizard.MODERN_SERIAL_PORT,
                replace_connection_panel=True,
                hide_editor_button=False,
                hide_config_button=False,
                collapsed=False,
            ),
            macros=[
                dict(
                    name="E-Stop",
                    macro="M112",
                    sidebar=True,
                    tab=True,
                    buttonColor="",
                    buttonStyle="",
                    group="",
                ),
                dict(
                    name="Home",
                    macro="G28",
                    sidebar=True,
                    tab=True,
                    buttonColor="",
                    buttonStyle="",
                    group="",
                ),
            ],
            # Per-macro display preferences for the macros parsed out of
            # printer.cfg (and its [include]d files). Keyed by the parsed
            # macro name; each value holds the group + where it is shown.
            parsedMacros={},
            probe=dict(
                height=0,
                lift=5,
                speed_xy=1500,
                speed_z=500,
                points=[dict(name="point-1", x=0, y=0)],
            ),
            log=dict(
                fancy_functionality=True,
                logFilters=[
                    dict(
                        name="Suppress temperature messages",
                        regex=r"(Send: (N\d+\s+)?M105)",
                    )
                ],
            ),
            configuration=dict(
                debug_logging=False,
                debugging=False,
                ignore_throttled=False,
                klipper_path="~/klipper/",
                config_path="~/printer_data/config",
                baseconfig="~/printer_data/config/printer.cfg",
                openLastConfig=True,
                logpath="~/printer_data/logs/",
                restart_service_system_command="sudo service klipper restart",
                restart_host_command="RESTART",
                restart_firmware_command="FIRMWARE_RESTART",
                reload_used="HOST",  # What command is used for a restart request
                restart_onsave=True,
                confirm_reload=True,
                shortStatus_navbar=True,
                shortStatus_sidebar=True,
                show_macros_sidebar=True,
                show_parsed_macros_sidebar=True,
                macros_sidebar_collapsed=False,
                parsed_macros_sidebar_collapsed=False,
                # Display order for macro groups (list of group names).
                # Empty = alphabetical order.
                macro_group_order=[],
                parsed_macro_group_order=[],
                parse_check=False,
                parse_macros=False,
                fontsize=12,
                hide_error_popups=False,
                remote_host_git="https://github.com/Klipper3d/klipper.git",
                remote_octoklipper_git="https://github.com/thelastWallE/OctoprintKlipperPlugin.git",
            ),
        )

    def on_settings_save(self, data):
        old_config_path = self._settings.get(["configuration", "config_path"])
        old_debug_logging = self._settings.get_boolean(
            ["configuration", "debug_logging"]
        )

        octoprint.plugin.SettingsPlugin.on_settings_save(self, data)

        new_config_path = self._settings.get(["configuration", "config_path"])
        if old_config_path != new_config_path:
            # The storage is created once at startup; recreate it so the file
            # browser reflects the new config path without a restart.
            self._file_manager.remove_storage(_FILE_DESTINATION)
            self.storage = LocalFileStorage(
                os.path.expanduser(new_config_path),
                create=True,
                really_universal=True,
            )
            # Display name shown in the OctoPrint 2.0 file manager storage selector.
            # Set at startup (not localized per-request), so use the literal name.
            self.storage.name = "Klipper Konfigs"
            self._file_manager.add_storage(_FILE_DESTINATION, self.storage)

        new_debug_logging = self._settings.get_boolean(
            ["configuration", "debug_logging"]
        )
        if old_debug_logging != new_debug_logging:
            if new_debug_logging:
                self._octoklipper_logger.setLevel(logging.DEBUG)
            else:
                self._octoklipper_logger.setLevel(logging.INFO)

    def get_settings_restricted_paths(self):
        return dict(
            admin=[
                ["connection", "port"],
                ["configuration", "config_path"],
                ["configuration", "restart_service_system_command"],
            ],
            user=[["macros"], ["probe"]],
        )

    def get_settings_version(self):
        # Settings_Versionhistory:
        # 3 = add shortstatus on navbar. migrate the navbar setting for this
        # 4 = -change of configpath to config_path with only path without filename
        #     -parse configpath into config_path and baseconfig
        #     -switch setting for 'restart on editor save' to true if it was not set to manually
        #     -remove old_config
        #     -remove config on root settingsdirectory
        # 5 = -changed restart command to be setable in the settings
        # 6 = -button colors for macros
        return SETTINGS_VERSION

    # migrate Settings
    def on_settings_migrate(self, target, current):
        settings = self._settings
        if current is None:
            try:
                migrate_module.migrate_old_settings(self, settings)
            except Exception as err:
                logger.log_error(self, err, only_logging=False)
                raise
            else:
                current = 2
        else:
            # step versions one step at a time higher
            try:
                while current < target:
                    current = migrate_module.migrater(self, current, settings)
                    logger.log_info(
                        self, "Migration Step: " + str(current), only_logging=True
                    )
            except Exception:
                logger.log_error(
                    self,
                    "Error on migration to new settings version",
                    only_logging=False,
                )
                raise
            else:
                logger.log_info(
                    self, "Migration to new settings version done", only_logging=True
                )

    # -- Template Plugin
    def is_template_autoescaped(self):
        return True

    def get_template_configs(self):
        return [
            dict(type="navbar", custom_bindings=True),
            dict(type="settings", custom_bindings=True),
            dict(
                type="generic",
                name="OctoKlipper Settings",
                template="klipper_settings_dialog.jinja2",
                custom_bindings=True,
            ),
            dict(
                type="generic",
                name="Assisted Bed Leveling",
                template="klipper_leveling_dialog.jinja2",
                custom_bindings=True,
            ),
            dict(
                type="generic",
                name="PID Tuning",
                template="klipper_pid_tuning_dialog.jinja2",
                custom_bindings=True,
            ),
            dict(
                type="generic",
                name="Coordinate Offset",
                template="klipper_offset_dialog.jinja2",
                custom_bindings=True,
            ),
            dict(
                type="generic",
                name="Save Variables",
                template="klipper_save_variables_dialog.jinja2",
                custom_bindings=True,
            ),
            dict(
                type="generic",
                name="Setup Wizard",
                template="klipper_setup_wizard_dialog.jinja2",
                custom_bindings=True,
            ),
            dict(
                type="tab",
                name="Klipper",
                template="klipper_tab_main.jinja2",
                suffix="_main",
                custom_bindings=True,
            ),
            dict(
                type="sidebar",
                custom_bindings=True,
                icon="rocket",
                replaces=(
                    "connection"
                    if self._settings.get_boolean(
                        ["connection", "replace_connection_panel"]
                    )
                    else ""
                ),
            ),
            dict(
                type="sidebar",
                name="Macros",
                template="klipper_macros_sidebar.jinja2",
                suffix="_macros",
                custom_bindings=True,
                icon="list-alt",
            ),
            dict(
                type="sidebar",
                name="Klipper Macros",
                template="klipper_klipper_macros_sidebar.jinja2",
                suffix="_parsed_macros",
                custom_bindings=True,
                icon="list-alt",
            ),
            dict(
                type="generic",
                name="Performance Graph",
                template="klipper_graph_dialog.jinja2",
                custom_bindings=True,
            ),
            dict(
                type="generic",
                name="Config Backups",
                template="klipper_backups_dialog.jinja2",
                custom_bindings=True,
            ),
            dict(
                type="generic",
                name="Config Editor",
                template="klipper_editor.jinja2",
                custom_bindings=True,
            ),
            dict(
                type="generic",
                name="Macro Dialog",
                template="klipper_param_macro_dialog.jinja2",
                custom_bindings=True,
            ),
        ]

    def get_template_vars(self):
        defaults = self.get_settings_defaults()
        resolved_logpath = os.path.join(self._resolve_logpath(), "klippy.log")
        resolved_config_path = self._resolve_config_path()
        resolved_baseconfig = self._resolve_baseconfig()
        # Rendered per page, so ask the plugin manager instead of reusing the
        # startup snapshot: a connector installed while OctoKlipper runs (or a
        # startup lookup that ran before it was registered) must still show the
        # notice, and an uninstalled one must drop it.
        moonraker_info = self._plugin_manager.get_plugin_info(
            SetupWizard.MOONRAKER_CONNECTOR_ID
        )
        return {
            "max_upload_size": MAX_UPLOAD_SIZE,
            "max_upload_size_str": get_formatted_size(MAX_UPLOAD_SIZE),
            "default_remote_host_git": defaults["configuration"]["remote_host_git"],
            "default_remote_octoklipper_git": defaults["configuration"][
                "remote_octoklipper_git"
            ],
            "resolved_klippy_log_path": resolved_logpath,
            "resolved_klippy_log_exists": os.path.isfile(resolved_logpath),
            "resolved_config_path": resolved_config_path,
            "resolved_config_path_exists": os.path.isdir(resolved_config_path),
            "resolved_baseconfig": resolved_baseconfig,
            "resolved_baseconfig_exists": os.path.isfile(resolved_baseconfig),
            "moonraker_notice": SetupWizard.moonraker_startup_notice(moonraker_info),
            "moonraker_notice_version": SetupWizard.moonraker_version(moonraker_info),
        }

    # -- Asset Plugin

    def get_assets(self):
        return dict(
            js=[
                "js/lib/Chart.bundle.min.js",
                "js/klipper.js",
                "js/klipper_settings.js",
                "js/klipper_leveling.js",
                "js/klipper_pid_tuning.js",
                "js/klipper_offset.js",
                "js/klipper_param_macro.js",
                "js/klipper_graph.js",
                "js/klipper_backup.js",
                "js/klipper_editor.js",
                "js/klipper_files.js",
                "js/klipper_save_variables.js",
                "js/klipper_setup_wizard.js",
            ],
            clientjs=["clientjs/klipper.js"],
            css=["css/klipper.css"],
        )

    # -- Event Handler Plugin

    def on_event(self, event, payload):
        if event == "UserLoggedIn":
            logger.log_info(self, "Klipper: Standby", only_logging=False)
        if event == "Connecting":
            logger.log_info(self, "Klipper: Connecting ...", only_logging=False)
        elif event == "Connected":
            # Only the serial connector reports a baudrate; others (e.g.
            # Moonraker) report a host and port instead.
            if payload.get("baudrate"):
                connection = "{} @{}bps".format(
                    payload.get("port"), payload["baudrate"]
                )
            elif payload.get("host"):
                connection = "{}:{}".format(payload["host"], payload.get("port") or "")
            else:
                connection = str(
                    payload.get("port") or payload.get("connector") or "unknown"
                )
            logger.log_info(
                self,
                "Klipper: Connected to host via {}".format(connection),
                only_logging=False,
            )
        elif event == "Disconnected":
            logger.log_info(self, "Klipper: Disconnected from host", only_logging=False)

        elif event == "Error":
            logger.log_error(self, payload["error"], only_logging=False)
        elif event == "PrinterStateChanged":
            logger.log_info(
                self, "Printer: " + payload["state_string"], only_logging=False
            )
        elif event == "PrintStarted":
            logger.log_info(
                self, "Klipper: Printing " + payload["name"], only_logging=False
            )
        elif event == "PrintDone":
            logger.log_info(
                self, "Klipper: Print finished " + payload["name"], only_logging=False
            )
        elif event == "PrintCancelling":
            logger.log_info(
                self, "Klipper: Print cancelling " + payload["name"], only_logging=False
            )
        elif event == "PrintCancelled":
            logger.log_info(
                self, "Klipper: Print cancelled " + payload["name"], only_logging=False
            )
        elif event == "PrintPaused":
            logger.log_info(
                self, "Klipper: Print paused " + payload["name"], only_logging=False
            )
        elif event == "PrintResumed":
            logger.log_info(
                self, "Klipper: Print resumed " + payload["name"], only_logging=False
            )

    def process_at_command(
        self, comm_instance, phase, command, parameters, tags=None, *args, **kwargs
    ):
        if command != "SWITCHCONFIG":
            return

        config = parameters
        logger.log_info(
            self, "SWITCHCONFIG detected config:{}".format(config), only_logging=False
        )
        return None

    # -- GCODE Hook
    def process_sent_gcode(
        self, comm_instance, phase, cmd, cmd_type, gcode, *args, **kwargs
    ):
        self._handle_sent_line(cmd)

    def _handle_sent_line(self, line):
        """Shared command handling for the sent hook and connector logs.

        Only the serial connector runs the ``octoprint.comm.protocol.gcode.sent``
        hook; other connectors log the command instead, and ``SAVE_CONFIG`` has
        to be caught either way or the editor never offers to reload the config.
        """
        if line == "SAVE_CONFIG":
            self.save_config_caught()

    def _register_printer_callback(self):
        """Start listening to printer log lines (connector responses).

        Registered on OctoPrint's ``Printer`` wrapper, which keeps its callbacks
        across reconnects, so this runs once per OctoPrint start.
        """
        if self._printer_callback is not None:
            return
        callback = KlipperPrinterCallback(self)
        self._printer.register_callback(callback)
        self._printer_callback = callback
        logger.log_info(
            self,
            "Registered printer log callback for connector responses.",
            only_logging=False,
        )

    def _unregister_printer_callback(self):
        callback = self._printer_callback
        if callback is None:
            return
        # A plugin reload can leave an older printer wrapper behind; never fail
        # a shutdown on it.
        try:
            self._printer.unregister_callback(callback)
        except AttributeError:
            pass
        self._printer_callback = None

    def _active_connector(self):
        # connection_state is a plain dict on OctoPrint 2.0 and a frozendict-like
        # mapping elsewhere, so only rely on .get().
        state = getattr(self._printer, "connection_state", None)
        if hasattr(state, "get"):
            return state.get("connector") or None
        return None

    def handle_printer_log_line(self, line):
        """Parse a connector's printer log line.

        Only non-serial connectors are handled here: the serial connector's
        lines arrive through the received/sent hooks, so parsing them again
        would double every message in the OctoKlipper log. The connector logs
        both directions, so a command line goes through the same handling the
        sent hook does.
        """
        if self._active_connector() in (None, SetupWizard.SERIAL_CONNECTOR):
            return
        direction, text = SetupWizard.connector_log_line(line)
        if text is None:
            return
        if direction == "sent":
            self._handle_sent_line(text)
            return
        self._handle_response_line(text)

    def _handle_response_line(self, line):
        """Shared response handling for the received hook and connector logs."""
        if "FIRMWARE_VERSION" in line:
            printerInfo = parse_firmware_line(line)
            if "FIRMWARE_VERSION" in printerInfo:
                extra.send_message(
                    self,
                    type="version",
                    subtype="firmware",
                    payload=printerInfo["FIRMWARE_VERSION"],
                )
                logger.log_info(
                    self,
                    "Installed Host Version: {}".format(printerInfo["FIRMWARE_VERSION"]),
                    only_logging=True,
                )
        elif "// probe" in line or "// Failed to verify BLTouch" in line:
            msg = line.strip("/")
            logger.log_info(self, msg, only_logging=False)
            self.write_parsing_response_buffer()
        elif "// SAVE_CONFIG" in line:
            self.save_config_caught()
        elif "// mcu 'mcu': Unable to connect" in line:
            self.klipper_mcu_error_found(line)
        elif "//" in line:
            # add lines with // to a buffer
            self._message = self._message + line.strip("/")
        elif "!!" in line:
            # Connector state errors arrive as "!!! <text>" (Klipper's own are
            # "!! <text>"), so the marks and their padding are not part of the
            # message.
            msg = line.strip("! ")
            logger.log_error(self, msg, only_logging=False)
            self.write_parsing_response_buffer()
        else:
            self.write_parsing_response_buffer()

            # send normal receive to the octoklipper log if needed
            if self._get_next_receive:
                logger.log_info(self, line, only_logging=False)
                self._get_next_receive = False
        return line

    def on_parse_gcode(self, comm, line, *args, **kwargs):
        return self._handle_response_line(line)

    def write_parsing_response_buffer(self):
        # write buffer with // lines after a gcode response without //
        if not self._message == "":
            logger.log_info(self, self._message, only_logging=False)
            self._message = ""

    def klipper_mcu_error_found(self, line):
        if "// mcu 'mcu': Unable to connect" in line:
            extra.send_message(
                self,
                "PopUp",
                "Error",
                "Klipper",
                gettext(
                    (
                        "Klipper can't connect to the firmware on the printer.<br>"
                        "Make sure that the printer is connected."
                    )
                )
                + "<br>"
                + (
                    "<a href='"
                    "https://www.klipper3d.org/Installation.html#configuring-octoprint-to-use-klipper'"
                    " target='_blank'>"
                )
                + gettext("Help for configuring OctoPrint to use Klipper")
                + "</a>",
                False,
            )

    def save_config_caught(self):
        logger.log_info(self, "SAVE_CONFIG detected", only_logging=False)
        extra.send_message(self, type="reload", subtype="config")

    def is_api_protected(self):
        return True

    def get_api_commands(self):
        return dict(
            listLogFiles=[],
            getStats=["logFile"],
            getKlipperLogTail=["numLines"],
            checkKlipperLogPath=["logPath"],
            checkKlipperConfigPath=["configPath"],
            checkKlipperBaseConfig=["baseconfig"],
            getKlipperMacros=[],
            getHeaters=[],
            getSaveVariables=[],
            saveVariable=["name", "value"],
            getSetupWizardState=[],
            applySetupWizard=["action"],
            restartPrinter=["restartType"],
        )

    def _resolve_logpath(self, logpath=None):
        """Resolve a Klipper log directory to an absolute path.

        Args:
            logpath (str, optional): path to resolve; defaults to the configured
                ``configuration/logpath`` setting.

        The setting defaults to the Linux path ``/tmp/`` (Klipper's default log
        location). On Windows that path doesn't exist, so map it to the user's
        temp folder. Also expand ``~``, environment variables, and normalize.
        """
        if logpath is None:
            logpath = self._settings.get(["configuration", "logpath"]) or "/tmp/"
        logpath = os.path.expandvars(os.path.expanduser(logpath))
        if os.name == "nt" and logpath in ("/tmp/", "/tmp"):
            logpath = tempfile.gettempdir()
        return os.path.normpath(logpath)

    def _resolve_config_path(self, config_path=None):
        """Resolve the Klipper config directory to an absolute path.

        Args:
            config_path (str, optional): path to resolve; defaults to the
                configured ``configuration/config_path`` setting.

        Expands ``~`` and environment variables and normalizes the result.
        """
        if config_path is None:
            config_path = self._settings.get(["configuration", "config_path"]) or ""
        config_path = os.path.expandvars(os.path.expanduser(config_path))
        return os.path.normpath(config_path)

    def _resolve_baseconfig(self, baseconfig=None):
        """Resolve the Klipper base config filename to an absolute path.

        Args:
            baseconfig (str, optional): path to resolve; defaults to the
                configured ``configuration/baseconfig`` setting.

        The baseconfig setting is a full path (e.g. ``~/printer.cfg``), so this
        expands ``~`` and environment variables and normalizes the result.
        """
        if baseconfig is None:
            baseconfig = self._settings.get(["configuration", "baseconfig"]) or ""
        baseconfig = os.path.expandvars(os.path.expanduser(baseconfig))
        return os.path.normpath(baseconfig)

    def _get_setup_wizard_state(self):
        """Build the setup wizard's read-only diagnostic snapshot.

        Everything the wizard displays is derived here so the frontend stays
        dumb. No settings are written by this method.
        """
        config_path = self._resolve_config_path()
        baseconfig = self._resolve_baseconfig()
        baseconfig_exists = os.path.isfile(baseconfig)
        klipper_path = SetupWizard.resolve_path(
            self._settings.get(["configuration", "klipper_path"])
        )

        sections = {}
        missing_includes = []
        tree = []
        if baseconfig_exists:
            sections = SetupWizard.collect_sections(baseconfig)
            tree = [
                (
                    os.path.relpath(path, config_path)
                    if config_path and path.startswith(config_path)
                    else path
                )
                for path, _content in SetupWizard.iter_config_tree(baseconfig)
            ]
            missing_includes = SetupWizard.find_missing_includes(baseconfig)

        klipper_port = self._settings.get(["connection", "port"])
        ports_path = self._additional_ports_path()
        additional_ports = self._settings.global_get(ports_path) or []
        # Symlink-aware: klippy.serial is a link to a pty that only exists while
        # Klipper runs, so a dangling link is not a missing port.
        port_state = SetupWizard.serial_port_state(klipper_port)

        candidates = self._serial_port_candidates()
        config_candidates = self._config_path_candidates()
        config_check = SetupWizard.check_config_dir(
            config_path,
            baseconfig,
            os.path.isdir(config_path),
            baseconfig_exists,
            candidates=config_candidates,
        )

        error_handling = self._get_error_handling()

        # Klipper's host software is Linux-only. On other platforms a klipper
        # directory may be a source checkout that can never actually run, so the
        # host check reports that rather than a misleading "found".
        klipper_path_exists = os.path.isdir(klipper_path)
        # A running unit only proves Klippy is alive, not that it configured the
        # printer: over a connector the failure surfaces as a generic "error
        # during startup" line, so the reason is read from klippy.log.
        startup_error = SetupWizard.klipper_startup_error(
            KlipperLogAnalyzer.tail_file(
                os.path.join(self._resolve_logpath(), "klippy.log"),
                SetupWizard.KLIPPER_LOG_TAIL_LINES,
            )
        )
        klipper_host = SetupWizard.check_klipper_host(
            platform.system(),
            klipper_path,
            klipper_path_exists,
            self._klipper_service_state(),
            startup_error,
        )

        moonraker_info = self._plugin_manager.get_plugin_info(
            SetupWizard.MOONRAKER_CONNECTOR_ID
        )
        # connector/host/port live in printerConnection.preferred (the connector
        # keeps its own parameters there); connection_state has the live values.
        preferred_connection = self._settings.global_get(
            ["printerConnection", "preferred"]
        )
        connection = SetupWizard.connection_info(
            preferred_connection,
            getattr(self._printer, "connection_state", None),
        )

        return dict(
            environment=dict(
                octoprint_version=octoprint_version.get_octoprint_version_string(),
                platform=platform.system(),
                is_linux=platform.system() == "Linux",
            ),
            klipper=dict(
                # Expand ~ and env vars: the setting is stored as typed, and
                # extra.folder_exists() does a raw isdir() with no expansion.
                path=klipper_path,
                installed=klipper_path_exists,
                supported=klipper_host["supported"],
                service_state=klipper_host["service_state"],
                check=klipper_host,
            ),
            config=dict(
                config_path=config_path,
                config_path_exists=os.path.isdir(config_path),
                baseconfig=baseconfig,
                baseconfig_exists=baseconfig_exists,
                detected_config_path=config_check["suggestion"],
                check=config_check,
                tree=tree,
                missing_includes=missing_includes,
                sections=sections,
                missing_sections=SetupWizard.check_required_sections(sections),
            ),
            serial=dict(
                port=klipper_port,
                port_exists=port_state["exists"],
                port_is_symlink=port_state["is_symlink"],
                port_target=port_state["target"],
                port_dangling=port_state["dangling"],
                additional_ports=additional_ports,
                additional_ports_path=ports_path,
                check=SetupWizard.check_serial_port(
                    klipper_port,
                    additional_ports,
                    port_state,
                    candidates=candidates,
                ),
                error_handling=SetupWizard.check_error_handling(error_handling),
            ),
            connection=dict(
                replace_connection_panel=self._settings.get_boolean(
                    ["connection", "replace_connection_panel"]
                ),
                **connection,
            ),
            moonraker=SetupWizard.check_moonraker(moonraker_info),
            expected_status_response=SetupWizard.expected_status_response(
                connection["connector"]
            ),
        )

    def _apply_setup_wizard(self, data):
        """Apply one whitelisted wizard fix.

        Only the four named actions are accepted, and every value is
        validated, so this cannot be used as a generic settings writer.
        """
        action = data.get("action")

        if action == "addPort":
            configured = self._settings.get(["connection", "port"])
            # Store the absolute path: OctoPrint's port list goes through
            # glob.glob(), which does not expand "~".
            klipper_port = SetupWizard.absolute_serial_port(configured)
            if not klipper_port:
                return flask.jsonify(
                    status="error",
                    message=gettext(
                        "The configured serial port is not an absolute path."
                    ),
                )
            ports_path = self._additional_ports_path()
            additional_ports = [
                SetupWizard.absolute_serial_port(entry) or entry
                for entry in (self._settings.global_get(ports_path) or [])
            ]
            if klipper_port not in additional_ports:
                additional_ports.append(klipper_port)
            if configured != klipper_port:
                self._settings.set(["connection", "port"], klipper_port)
            self._settings.global_set(ports_path, additional_ports)
            self._settings.save(force=True, trigger_event=True)
            return flask.jsonify(status="ok", path=ports_path)

        if action == "setErrorHandling":
            value = data.get("value")
            if value not in ("disconnect", "cancel", "ignore"):
                return flask.jsonify(
                    status="error",
                    message=gettext("Invalid error handling value."),
                )
            self._set_error_handling(value)
            return flask.jsonify(status="ok", value=value)

        if action == "setPort":
            # Store the absolute path: OctoPrint's port list goes through
            # glob.glob(), which does not expand "~".
            port = SetupWizard.absolute_serial_port(data.get("value"))
            if not port:
                return flask.jsonify(
                    status="error",
                    message=gettext("The serial port must be an absolute path."),
                )
            self._settings.set(["connection", "port"], port)
            self._settings.save(force=True, trigger_event=True)
            return flask.jsonify(status="ok", value=port)

        if action == "useDetectedPort":
            # Switch to a port Klipper actually creates (the modern
            # printer_data path) and register that one instead of the
            # configured port, in a single step.
            port = SetupWizard.validate_detected_port(
                data.get("value"), self._serial_port_candidates()
            )
            if not port:
                return flask.jsonify(
                    status="error",
                    message=gettext("The detected serial port is not available."),
                )
            old_port = self._settings.get(["connection", "port"])
            ports_path = self._additional_ports_path()
            additional_ports = [
                SetupWizard.absolute_serial_port(entry) or entry
                for entry in (self._settings.global_get(ports_path) or [])
            ]
            self._settings.set(["connection", "port"], port)
            self._settings.global_set(
                ports_path,
                SetupWizard.with_serial_port(additional_ports, port, old_port),
            )
            self._settings.save(force=True, trigger_event=True)
            return flask.jsonify(status="ok", value=port)

        if action == "useDetectedConfigPath":
            # Point OctoKlipper at Klipper's own config directory (KIAUH's
            # ~/printer_data/config) and move the base config along with it.
            config_path = SetupWizard.validate_detected_config_path(
                data.get("value"), self._config_path_candidates()
            )
            if not config_path:
                return flask.jsonify(
                    status="error",
                    message=gettext("The detected config directory is not available."),
                )
            baseconfig = os.path.join(config_path, "printer.cfg")
            self._settings.set(["configuration", "config_path"], config_path)
            if os.path.isfile(baseconfig):
                self._settings.set(["configuration", "baseconfig"], baseconfig)
            self._settings.save(force=True, trigger_event=True)
            return flask.jsonify(status="ok", value=config_path)

        return flask.jsonify(
            status="error", message=gettext("Unknown setup wizard action.")
        )

    def _send_restart_command(self, restart_type):
        """Send the configured host/firmware restart command to the printer.

        OctoPrint's ``/api/printer/command`` refuses everything with 409 while
        the printer is not operational — exactly the state Klipper is in after a
        shutdown or a failed MCU connect, and exactly when FIRMWARE_RESTART is
        what clears it. Connectors forward the command over their own
        connection, so it reaches Klipper either way.
        """
        if restart_type not in ("HOST", "FIRMWARE"):
            return flask.jsonify(
                status="error", message=gettext("Unknown restart type.")
            )
        setting = RESTART_COMMAND_SETTINGS[restart_type]
        if not Permissions.PLUGIN_KLIPPER_CONFIG.can():
            flask.abort(403)
        command = self._settings.get(["configuration", setting])
        if not command:
            return flask.jsonify(
                status="error",
                message=gettext("No restart command is configured."),
            )
        self._printer.commands(command)
        logger.log_info(
            self, "Sent restart command: {}".format(command), only_logging=False
        )
        return flask.jsonify(status="ok", command=command)

    def on_api_command(self, command, data):
        if command == "listLogFiles":
            files = []
            logpath = self._resolve_logpath()
            if extra.folder_exists(self, logpath):
                for f in glob.glob(os.path.join(logpath, "klippy*.log")):
                    filesize = os.path.getsize(f)
                    filemdate = time.strftime(
                        "%d.%m.%Y %H:%M", time.localtime(os.path.getctime(f))
                    )
                    files.append(
                        dict(
                            name=os.path.basename(f) + " (" + filemdate + ")",
                            file=f,
                            size=filesize,
                        )
                    )
            return flask.jsonify(data=files)
        elif command == "getStats":
            if "logFile" in data:
                log_analyzer = KlipperLogAnalyzer.KlipperLogAnalyzer(data["logFile"])
                return flask.jsonify(log_analyzer.analyze())
        elif command == "getKlipperLogTail":
            klippy_log = os.path.join(self._resolve_logpath(), "klippy.log")
            num_lines = data.get("numLines") or 20
            return flask.jsonify(
                lines=KlipperLogAnalyzer.tail_file(klippy_log, num_lines),
                path=klippy_log,
                exists=os.path.isfile(klippy_log),
            )
        elif command == "checkKlipperLogPath":
            # An empty/absent value means "use the saved setting", so the
            # settings hint matches what the main-tab log viewer loads.
            log_path = data.get("logPath") or None
            klippy_log = os.path.join(self._resolve_logpath(log_path), "klippy.log")
            return flask.jsonify(
                path=klippy_log,
                exists=os.path.isfile(klippy_log),
            )
        elif command == "checkKlipperConfigPath":
            # An empty/absent value means "use the saved setting". Reports
            # whether the resolved config directory exists.
            config_path = data.get("configPath") or None
            resolved = self._resolve_config_path(config_path)
            return flask.jsonify(
                path=resolved,
                exists=os.path.isdir(resolved),
            )
        elif command == "checkKlipperBaseConfig":
            # An empty/absent value means "use the saved setting". Reports
            # whether the resolved base config file exists.
            baseconfig = data.get("baseconfig") or None
            resolved = self._resolve_baseconfig(baseconfig)
            return flask.jsonify(
                path=resolved,
                exists=os.path.isfile(resolved),
            )
        elif command == "getSetupWizardState":
            return flask.jsonify(self._get_setup_wizard_state())
        elif command == "applySetupWizard":
            return self._apply_setup_wizard(data)
        elif command == "restartPrinter":
            return self._send_restart_command(data.get("restartType"))
        elif command == "getKlipperMacros":
            # Honour the "Parse macros from printer.cfg" setting server-side
            # so the config tree (and its includes) is only walked when
            # parsing is enabled.
            if not self._settings.get_boolean(["configuration", "parse_macros"]):
                return flask.jsonify(macros=[], parsedMacros={})
            # Parse gcode macros out of the baseconfig (printer.cfg) and any
            # files it includes via [include ...] directives.
            baseconfig = os.path.expanduser(
                self._settings.get(["configuration", "baseconfig"])
            )
            macros = KlipperMacroParser.parse_macros(baseconfig)
            # Return the saved per-macro display preferences alongside the
            # macros. The frontend cannot rely on the settings tree for this
            # dict-of-dicts: ko.mapping flattens nested dict values to empty
            # objects, so the prefs are delivered here instead.
            return flask.jsonify(
                macros=macros,
                parsedMacros=self._settings.get(["parsedMacros"]) or {},
            )
        elif command == "getHeaters":
            # The PID tuning dialog builds its heater drop-down from the
            # config tree so users do not have to look up the HEATER= name.
            baseconfig = self._resolve_baseconfig()
            return flask.jsonify(
                heaters=Heaters.list_heaters(baseconfig),
                baseconfig=baseconfig,
                exists=os.path.isfile(baseconfig),
            )
        elif command == "getSaveVariables":
            # Resolve the [save_variables] file from the base config and read
            # the current variable values. Also report which parsed macros
            # reference each variable.
            baseconfig = os.path.expanduser(
                self._settings.get(["configuration", "baseconfig"])
            )
            filename = SaveVariables.find_variables_filename(baseconfig)
            variables = SaveVariables.read_variables(filename) if filename else None
            used_by = {}
            for macro in KlipperMacroParser.parse_macros(baseconfig):
                for name in SaveVariables.extract_variable_names(
                    macro.get("gcode", "")
                ):
                    used_by.setdefault(name, []).append(macro.get("name", ""))
            return flask.jsonify(
                configured=filename is not None,
                path=filename or "",
                exists=bool(filename and os.path.isfile(filename)),
                variables=variables or {},
                usedBy=used_by,
            )
        elif command == "saveVariable":
            # Validate and send SAVE_VARIABLE to Klipper so the in-memory dict
            # and the on-disk file stay in sync (Klipper reloads the file at
            # startup).
            name = data.get("name", "")
            value = data.get("value", "")
            if not SaveVariables.is_valid_variable_name(name):
                return flask.jsonify(
                    status="error",
                    data=dict(message=gettext("Invalid variable name")),
                )
            if not SaveVariables.is_valid_literal(value):
                return flask.jsonify(
                    status="error",
                    data=dict(message=gettext("Value must be a valid Python literal")),
                )
            try:
                operational = self._printer.is_operational()
            except Exception:
                operational = False
            if not operational:
                return flask.jsonify(
                    status="error",
                    data=dict(message=gettext("Printer not connected")),
                )
            self._printer.commands(
                ["SAVE_VARIABLE VARIABLE={} VALUE={}".format(name, value)]
            )
            return flask.jsonify(status="success")

    def is_blueprint_protected(self):
        return True

    def is_blueprint_csrf_protected(self):
        return True

    def route_hook(self, server_routes, *args, **kwargs):
        from octoprint.server import app
        from octoprint.server.util.flask import permission_validator
        from octoprint.server.util.tornado import (
            LargeResponseHandler,
            access_validation_factory,
            path_validation_factory,
        )
        from octoprint.util import is_hidden_path

        configpath = os.path.expanduser(
            self._settings.get(["configuration", "config_path"])
        )
        # Backup download URLs are relative to the plugin data folder (e.g.
        # "archive/printer.cfg"), so serve the whole data folder here.
        bak_path = self.get_plugin_data_folder()
        config_download_access = access_validation_factory(
            app,
            permission_validator,
            Permissions.PLUGIN_KLIPPER_CONFIG,
        )

        return [
            (
                r"/download/configs/klipper_configs/(.*)",
                LargeResponseHandler,
                dict(
                    path=configpath,
                    as_attachment=True,
                    access_validation=config_download_access,
                    path_validation=path_validation_factory(
                        lambda path: not is_hidden_path(path), status_code=404
                    ),
                ),
            ),
            (
                r"/download/backup/(.*)",
                LargeResponseHandler,
                dict(
                    path=bak_path,
                    as_attachment=True,
                    access_validation=config_download_access,
                    path_validation=path_validation_factory(
                        lambda path: not is_hidden_path(path), status_code=404
                    ),
                ),
            ),
        ]

    ##~~ BlueprintPlugin

    def _resolve_backup_path(self, filename):
        """Resolve a data-folder-relative backup filename to an absolute path.

        The backup list reports names relative to the plugin data folder
        (e.g. ``archive/printer.cfg`` or
        ``archive/servicefile/Servicefile_x.bak``). Resolve against the data
        folder and reject paths that would escape it.
        """
        data_folder = os.path.realpath(self.get_plugin_data_folder())
        full_path = os.path.realpath(os.path.join(data_folder, filename))
        if os.path.commonpath([data_folder, full_path]) != data_folder:
            flask.abort(404)
        return full_path

    # MARK: get a backed up configfile
    @octoprint.plugin.BlueprintPlugin.route("/backup/<path:filename>", methods=["GET"])
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def get_backup(self, filename):
        full_path = self._resolve_backup_path(filename)

        return flask.jsonify(cfg_utils.get_cfg(self, full_path))

    # MARK: delete a backed up configfile
    @octoprint.plugin.BlueprintPlugin.route(
        "/backup/<path:filename>", methods=["DELETE"]
    )
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def delete_backup(self, filename):
        full_path = self._resolve_backup_path(filename)
        if os.path.exists(full_path) and not is_hidden_path(full_path):
            try:
                os.remove(full_path)
            except Exception:
                self._octoklipper_logger.exception(
                    "Could not delete {}".format(filename)
                )
                return flask.jsonify(
                    status="error",
                    data=dict(message="Could not delete {}".format(filename)),
                )
        return flask.jsonify(status="success")

    # MARK: list backed up configfiles
    @octoprint.plugin.BlueprintPlugin.route("/backup/list", methods=["GET"])
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def list_backups(self):
        return flask.jsonify(cfg_utils.list_config_files(self, "backup"))

    # MARK: restore a backed up configfile to the current config folder
    @octoprint.plugin.BlueprintPlugin.route(
        "/backup/restore/<path:filename>", methods=["POST"]
    )
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def restore_backup(self, filename):
        data = flask.request.json or {}
        sudo_password = data.get("password", "")

        backupfile = self._resolve_backup_path(filename)

        # Servicefiles are deployed to the real path (/etc/default/klipper)
        # via sudo instead of being copied to the config folder.
        if cfg_utils.get_backup_type(filename) == "servicefile":
            return flask.jsonify(
                servicefile.restore_servicefile(self, backupfile, sudo_password)
            )

        config_path = os.path.expanduser(
            self._settings.get(["configuration", "config_path"])
        )
        return flask.jsonify(extra.copy_file(self, backupfile, config_path))

    # ------------------ API for Configs ---------------------------------------------
    # MARK: read configfile
    @octoprint.plugin.BlueprintPlugin.route(
        "/<string:target>/<path:file>", methods=["GET"]
    )
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def read_config_file(self, target, file):
        """
        Get the content of a configfile
        :param target: the LocalStorage to get the config from
        :param file: the file to get the content from
        :return: the content of the file and the status in the form of a json
        """
        if target not in [_FILE_DESTINATION]:
            flask.abort(400, description="target is invalid")

        cfg_path = os.path.expanduser(
            self._settings.get(["configuration", "config_path"])
        )
        if file == "baseconfig":
            file = os.path.expanduser(
                self._settings.get(["configuration", "baseconfig"])
            )

        # The baseconfig resolves to an absolute filesystem path (it may live
        # outside the config storage). Resolve it directly; storage-relative
        # paths go through the normal validation.
        if os.path.isabs(file):
            baseconfig_path = os.path.realpath(
                os.path.expanduser(self._settings.get(["configuration", "baseconfig"]))
            )
            full_path = os.path.realpath(file)
            if full_path != baseconfig_path:
                flask.abort(404)
        else:
            if not self._validate(target, file):
                flask.abort(404)
            file_path = os.path.dirname(os.path.expanduser(file)).replace(cfg_path, "")
            filename = os.path.basename(file)
            full_path = os.path.realpath(os.path.join(cfg_path, file_path, filename))
        logger.log_debug(self, "read_config_file " + full_path, only_logging=False)
        return flask.jsonify(cfg_utils.get_cfg(self, full_path))

    # Mark: delete configfile or folder
    @octoprint.plugin.BlueprintPlugin.route(
        "/<string:target>/<path:filename>", methods=["DELETE"]
    )
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def delete_config(self, target, filename):
        if not self._validate(target, filename):
            flask.abort(404)
        if target not in [_FILE_DESTINATION]:
            flask.abort(400, description="target is invalid")
        if not self._verifyFileExists(
            target, filename
        ) and not self._verifyFolderExists(target, filename):
            flask.abort(404)

        if self._verifyFileExists(target, filename):
            logger.log_debug(self, "delete_config File " + filename, only_logging=False)
            self._file_manager.remove_file(target, filename)
        elif self._verifyFolderExists(target, filename):
            logger.log_debug(
                self, "delete_config Folder " + filename, only_logging=False
            )
            self._file_manager.remove_folder(target, filename)

        return flask.jsonify(status="success")

    # MARK: list configfiles
    @octoprint.plugin.BlueprintPlugin.route("/", methods=["GET"])
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def list_config_files(self):
        filter = flask.request.values.get("filter", False)
        recursive = (
            flask.request.values.get("recursive", "false") in valid_boolean_trues
        )
        force = flask.request.values.get("force", "false") in valid_boolean_trues
        logger.log_debug(
            self,
            "list_config_files filter: "
            + str(filter)
            + " recursive: "
            + str(recursive)
            + " force: "
            + str(force),
            only_logging=False,
        )
        try:
            files = self._get_file_list(
                _FILE_DESTINATION,
                filter=filter,
                recursive=recursive,
                allow_from_cache=not force,
            )
        except Exception as e:
            self._octoklipper_logger.exception("Could not read configfiles")
            return flask.jsonify(
                status="error",
                error=dict(message="Could not read configfiles", exception=e),
            )

        try:
            config_path = self._resolve_config_path()
            usage = psutil.disk_usage(config_path)
        except Exception as e:
            self._octoklipper_logger.exception("Could not read disk usage")
            return flask.jsonify(
                status="error",
                error=dict(message="Could not read disk usage", exception=e),
            )

        data = dict(
            files=files,
            free=usage.free,
            total=usage.total,
            # Shown in the editor so the user knows which directory it browses.
            path=config_path,
        )
        response = dict()
        response["status"] = "success"
        response["data"] = data
        return flask.jsonify(response)

    @octoprint.plugin.BlueprintPlugin.route("/test", methods=["POST"])
    @Permissions.FILES_LIST.require(403)
    def runFilesTest(self):
        valid_commands = {
            "sanitize": ["storage", "path", "filename"],
            "exists": ["storage", "path", "filename"],
        }

        command, data, response = get_json_command_from_request(
            flask.request, valid_commands
        )
        if response is not None:
            return response

        def sanitize(storage, path, filename):
            # The filename may be a full storage-relative path (e.g.
            # "config/printer.cfg"). Split it into path + name so
            # sanitize_name doesn't raise ValueError on "/" or "\\".
            subpath, filename = extra.split_filename_path(filename)
            if subpath:
                path = subpath
            sanitized_path = self._file_manager.sanitize_path(storage, path)
            sanitized_name = self._file_manager.sanitize_name(storage, filename)
            joined = self._file_manager.join_path(
                storage, sanitized_path, sanitized_name
            )
            return sanitized_path, sanitized_name, joined

        if command == "sanitize":
            _, _, sanitized = sanitize(data["storage"], data["path"], data["filename"])
            return flask.jsonify(sanitized=sanitized)
        elif command == "exists":
            storage = data["storage"]
            path = data["path"]
            filename = data["filename"]

            sanitized_path, sanitized_name, sanitized = sanitize(
                storage, path, filename
            )

            exists = self._file_manager.file_exists(storage, sanitized)
            if exists:
                # Base the suggestion on the sanitized name so it never
                # contains "/" or "\\" (sanitize_name raises ValueError).
                suggestion = sanitized_name
                name, ext = os.path.splitext(sanitized_name)
                counter = 0
                while self._file_manager.file_exists(
                    storage,
                    self._file_manager.join_path(
                        storage,
                        sanitized_path,
                        self._file_manager.sanitize_name(storage, suggestion),
                    ),
                ):
                    counter += 1
                    suggestion = name + "_{}".format(counter) + ext
                return flask.jsonify(exists=True, suggestion=suggestion)
            else:
                return flask.jsonify(exists=False)

    # MARK: file commands (copy, move, select, unselect)
    @octoprint.plugin.BlueprintPlugin.route(
        "/<string:target>/<path:filename>", methods=["POST"]
    )
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def klipperFileCommand(self, target, filename):
        if target not in [_FILE_DESTINATION]:
            flask.abort(400, description="Unsupported target for storage")

        if not self._validate(target, filename):
            flask.abort(404)

        # valid file commands, dict mapping command name to mandatory parameters
        # force is actually not supported on OctoPrints side
        valid_commands = {
            "select": [],
            "unselect": [],
            "copy": ["destination"],
            "move": ["destination", "force"],
        }

        command, data, response = get_json_command_from_request(
            flask.request, valid_commands
        )
        if response is not None:
            return response

        if command == "copy" or command == "move":
            with Permissions.FILES_UPLOAD.require(403):
                if not self._verifyFileExists(
                    target, filename
                ) and not self._verifyFolderExists(target, filename):
                    flask.abort(404)

                is_file = self._file_manager.file_exists(target, filename)
                is_folder = self._file_manager.folder_exists(target, filename)
                if not (is_file or is_folder):
                    flask.abort(
                        400,
                        description="Neither file nor folder, can't {}".format(command),
                    )

                path, name = self._file_manager.split_path(target, filename)

                destination = data["destination"]
                dst_path, dst_name = self._file_manager.split_path(target, destination)
                sanitized_destination = self._file_manager.join_path(
                    target, dst_path, self._file_manager.sanitize_name(target, dst_name)
                )

                # Check for exception thrown by _verifyFolderExists,
                # if outside the root directory
                try:
                    if (
                        self._verifyFolderExists(target, destination)
                        and sanitized_destination != filename
                    ):
                        # destination is an existing folder and not ourselves (= display rename),
                        # we'll assume we are supposed
                        # to move filename to this folder under the same name
                        destination = self._file_manager.join_path(
                            target, destination, name
                        )

                except Exception:
                    flask.abort(
                        409,
                        description="Exception thrown by storage, bad folder/file name?",
                    )

                if self._verifyFileExists(target, destination):
                    flask.abort(409, description="File does already exist")
                if self._verifyFolderExists(target, destination):
                    flask.abort(409, description="Folder does already exist")

                if command == "copy":
                    if is_file:
                        self._file_manager.copy_file(target, filename, destination)
                    else:
                        self._file_manager.copy_folder(target, filename, destination)

                elif command == "move":
                    with Permissions.FILES_DELETE.require(403):
                        # destination already there AND not ourselves (= display rename)? error...
                        if (
                            self._verifyFolderExists(target, destination)
                        ) and sanitized_destination != filename:
                            flask.abort(409, description="Folder does already exist")

                        if is_file:
                            self.storage.move_file(filename, destination)
                        else:
                            self.storage.move_folder(filename, destination)

                location = flask.url_for(
                    ".read_config_file",
                    target=target,
                    file=destination,
                    _external=True,
                )
                result = {
                    "name": name,
                    "path": destination,
                    "origin": _FILE_DESTINATION,
                    "refs": {"resource": location},
                }
                if is_file:
                    result["refs"]["download"] = (
                        flask.url_for(".list_config_files", _external=True)
                        + "downloads/files/"
                        + target
                        + "/"
                        + urlquote(destination)
                    )

                r = flask.make_response(flask.jsonify(result), 201)
                r.headers["Location"] = location
                return r

        return NO_CONTENT

    # MARK: file upload and add folder
    @octoprint.plugin.BlueprintPlugin.route("/<string:target>", methods=["POST"])
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def upload_config_file(self, target):
        # return self._file_manager.add_folder(
        # _FILE_DESTINATION, path, ignore_existing=ignore_existing, display=display
        # )
        input_name = "file"
        input_upload_name = input_name + ".name"
        input_upload_path = input_name + ".path"
        if (
            input_upload_name in flask.request.values
            and input_upload_path in flask.request.values
        ):
            if target not in [_FILE_DESTINATION]:
                flask.abort(404)

            upload = octoprint.filemanager.util.DiskFileWrapper(
                flask.request.values[input_upload_name],
                flask.request.values[input_upload_path],
            )

            # Store any additional user data the caller may have passed.
            userdata = None
            if "userdata" in flask.request.values:
                import json

                try:
                    userdata = json.loads(flask.request.values["userdata"])
                except Exception:
                    flask.abort(400, description="userdata contains invalid JSON")

            # determine future filename of file to be uploaded, abort if it can't be uploaded
            try:
                canonPath, canonFilename = self._file_manager.canonicalize(
                    _FILE_DESTINATION, upload.filename
                )
                if flask.request.values.get("path"):
                    canonPath = flask.request.values.get("path")
                if flask.request.values.get("filename"):
                    canonFilename = flask.request.values.get("filename")

                futurePath = self._file_manager.sanitize_path(
                    _FILE_DESTINATION, canonPath
                )
                futureFilename = self._file_manager.sanitize_name(
                    _FILE_DESTINATION, canonFilename
                )
            except Exception:
                canonFilename = None
                futurePath = None
                futureFilename = None

            if futureFilename is None:
                flask.abort(415, description="Can not upload file, wrong format?")

            # prohibit overwriting currently selected file while it's being printed
            futureFullPath = self._file_manager.join_path(
                _FILE_DESTINATION, futurePath, futureFilename
            )
            futureFullPathInStorage = self._file_manager.path_in_storage(
                _FILE_DESTINATION, futureFullPath
            )

            if (
                self._file_manager.file_exists(
                    _FILE_DESTINATION, futureFullPathInStorage
                )
                and flask.request.values.get("noOverwrite") in valid_boolean_trues
            ):
                flask.abort(
                    409, description="File already exists and noOverwrite was set"
                )

            try:
                added_file = self._file_manager.add_file(
                    _FILE_DESTINATION,
                    futureFullPathInStorage,
                    upload,
                    allow_overwrite=True,
                    display=canonFilename,
                )
            except octoprint.filemanager.storage.StorageError as e:
                if e.code == octoprint.filemanager.storage.StorageError.INVALID_FILE:
                    flask.abort(400, description="Could not upload file, invalid type")
                else:
                    flask.abort(500, description="Could not upload file")
            else:
                done = True

            if userdata is not None:
                # upload included userdata, add this now to the metadata
                self._file_manager.set_additional_metadata(
                    _FILE_DESTINATION, added_file, "userdata", userdata
                )

            files = {}
            location = flask.url_for(
                ".read_config_file",
                target=_FILE_DESTINATION,
                file=added_file,
                _external=True,
            )

            files.update(
                {
                    _FILE_DESTINATION: {
                        "name": futureFilename,
                        "path": added_file,
                        "origin": _FILE_DESTINATION,
                        "refs": {
                            "resource": location,
                            "download": flask.url_for(
                                ".list_config_files", _external=True
                            )
                            + "download/configs/"
                            + _FILE_DESTINATION
                            + "/"
                            + urlquote(added_file),
                        },
                    }
                }
            )

            r = flask.make_response(flask.jsonify(files=files, done=done), 201)
            r.headers["Location"] = location
            return r

        elif "foldername" in flask.request.values:
            foldername = flask.request.values["foldername"]

            if target not in [_FILE_DESTINATION]:
                flask.abort(400, description="target is invalid")

            canonPath, canonName = self._file_manager.canonicalize(target, foldername)
            futurePath = self._file_manager.sanitize_path(target, canonPath)
            futureName = self._file_manager.sanitize_name(target, canonName)
            if not futureName or not futurePath:
                flask.abort(400, description="folder name is empty")

            if "path" in flask.request.values and flask.request.values["path"]:
                futurePath = self._file_manager.sanitize_path(
                    _FILE_DESTINATION, flask.request.values["path"]
                )

            futureFullPath = self._file_manager.join_path(
                target, futurePath, futureName
            )
            if octoprint.filemanager.valid_file_type(futureName):
                flask.abort(
                    409, description="Can't create folder, please try another name"
                )

            try:
                added_folder = self._file_manager.add_folder(
                    target, futureFullPath, display=canonName
                )
            except octoprint.filemanager.storage.StorageError as e:
                if (
                    e.code
                    == octoprint.filemanager.storage.StorageError.INVALID_DIRECTORY
                ):
                    flask.abort(
                        400, description="Could not create folder, invalid directory"
                    )
                else:
                    flask.abort(500, description="Could not create folder")

            location = flask.url_for(
                ".read_config_file",
                target=_FILE_DESTINATION,
                file=added_folder,
                _external=True,
            )
            folder = {
                "name": futureName,
                "path": added_folder,
                "origin": target,
                "refs": {"resource": location},
            }

            r = flask.make_response(flask.jsonify(folder=folder, done=True), 201)
            r.headers["Location"] = location
            return r
        elif "filename" in flask.request.values:
            filename = flask.request.values["filename"]

            if target not in [_FILE_DESTINATION]:
                flask.abort(400, description="target is invalid")

            canonPath, canonName = self._file_manager.canonicalize(target, filename)
            futurePath = self._file_manager.sanitize_path(target, canonPath)
            futureName = self._file_manager.sanitize_name(target, canonName)
            if not futureName:
                flask.abort(400, description="file name is empty")

            if "path" in flask.request.values and flask.request.values["path"]:
                futurePath = self._file_manager.sanitize_path(
                    _FILE_DESTINATION, flask.request.values["path"]
                )

            # A name without an extension gets ".cfg" appended so the file is
            # a valid, editable Klipper config file.
            if not octoprint.filemanager.valid_file_type(futureName):
                if "." not in futureName:
                    futureName = self._file_manager.sanitize_name(
                        target, canonName + ".cfg"
                    )
                if not futureName or not octoprint.filemanager.valid_file_type(
                    futureName
                ):
                    flask.abort(409, description="Can't create file, invalid file type")

            futureFullPath = self._file_manager.join_path(
                target, futurePath, futureName
            )
            try:
                added_file = self._file_manager.add_file(
                    target,
                    futureFullPath,
                    octoprint.filemanager.util.StreamWrapper(
                        futureName, io.BytesIO(b"")
                    ),
                    display=futureName,
                )
            except octoprint.filemanager.storage.StorageError as e:
                if (
                    e.code
                    == octoprint.filemanager.storage.StorageError.INVALID_DIRECTORY
                ):
                    flask.abort(
                        400, description="Could not create file, invalid directory"
                    )
                else:
                    flask.abort(409, description="Could not create file")
            except Exception:
                self._logger.exception("Could not create file {}".format(filename))
                flask.abort(500, description="Could not create file")

            location = flask.url_for(
                ".read_config_file",
                target=_FILE_DESTINATION,
                file=added_file,
                _external=True,
            )
            file = {
                "name": futureName,
                "path": added_file,
                "origin": target,
                "refs": {"resource": location},
            }

            r = flask.make_response(flask.jsonify(file=file, done=True), 201)
            r.headers["Location"] = location
            return r
        else:
            flask.abort(400, description="No file to upload and no folder to create")

    # check syntax of a given data
    @octoprint.plugin.BlueprintPlugin.route("/config/check", methods=["POST"])
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def check_config(self):
        data = flask.request.json
        data_to_check = data.get("DataToCheck", "")
        current_file = data.get("CurrentFile", "")

        # Resolve the directory the config lives in so [include ...]
        # directives can be checked against the filesystem.
        base_dir = self._resolve_config_base_dir(current_file)

        return flask.jsonify(
            cfg_utils.check_config(self, data_to_check, base_dir=base_dir)
        )

    def _resolve_config_base_dir(self, current_file):
        """Resolve the directory a config file lives in.

        ``current_file`` is either the special value ``"baseconfig"`` (the
        baseconfig setting is a full path) or a storage-relative path. Falls
        back to the configured config path.
        """
        if current_file == "baseconfig":
            return os.path.dirname(
                os.path.expanduser(self._settings.get(["configuration", "baseconfig"]))
            )
        config_path = self._settings.get(["configuration", "config_path"])
        relative_dir = os.path.dirname(current_file) if current_file else ""
        # Clamp the client-supplied directory to the configured config path so
        # a crafted "CurrentFile" cannot point the include check elsewhere.
        return cfg_utils.safe_config_subdir(config_path, relative_dir)

    # copy all config files to the plugin data "current" folder so OctoPrint's
    # own backup holds every config, not only the ones saved through the plugin
    @octoprint.plugin.BlueprintPlugin.route("/config/backupAll", methods=["POST"])
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def backup_all_configs(self):
        return flask.jsonify(cfg_utils.copy_all_configs_to_current(self))

    # save a configfile
    @octoprint.plugin.BlueprintPlugin.route("/config/save", methods=["POST"])
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def save_config(self):
        """
        Save a configfile

        :param in json filename: name of the file to save
        :param in json DataToSave: data to save
        :param in json hasNewName: if the file has a new name
        :param in json force: if the file should be overwritten
        :return: status and message
        """
        data = flask.request.json
        file = data.get("filename", [])
        if file == []:
            flask.abort(
                400,
                description="Invalid request, the filename is not set",
            )
        has_new_name = data.get("hasNewName", False)
        force = data.get("force", False)
        file_exist = self._file_manager.file_exists(_FILE_DESTINATION, file)
        if not force and file_exist and has_new_name:
            results = {"status": "error", "error": {"message": "File already exists"}}
            return flask.jsonify(results)

        filecontent = data.get("DataToSave", "")
        is_new_file = True if not file_exist else False

        results = cfg_utils.save_cfg(self, filecontent, file, is_new_file)
        if results["status"] == "success":
            extra.send_message(self, type="reload", subtype="configlist")
        return flask.jsonify(results)

    # persist the parsed macro preferences (group/sidebar/tab) directly to the
    # plugin settings. This is more reliable than relying on the frontend
    # settings save, which only sends changed data and can drop the dict.
    @octoprint.plugin.BlueprintPlugin.route(
        "/config/saveParsedMacros", methods=["POST"]
    )
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def save_parsed_macros(self):
        data = flask.request.json or {}
        prefs = data.get("parsedMacros", {})
        if not isinstance(prefs, dict):
            flask.abort(
                400, description="Invalid request, parsedMacros must be an object"
            )
        if len(prefs) > 5000:
            flask.abort(400, description="Invalid request, too many parsed macros")
        # Validate the value shapes and cap the payload size so arbitrary
        # blobs cannot bloat the plugin settings file.
        import json

        total = 0
        for key, value in prefs.items():
            if not isinstance(value, dict):
                flask.abort(
                    400,
                    description="Invalid request, parsedMacros values must be objects",
                )
            total += len(key) + len(json.dumps(value))
            if total > 256 * 1024:
                flask.abort(
                    400,
                    description="Invalid request, parsedMacros payload too large",
                )
        self._settings.set(["parsedMacros"], prefs)
        self._settings.save()
        return flask.jsonify(status="success")

    @octoprint.plugin.BlueprintPlugin.route("/servicefile/modify", methods=["POST"])
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def modify_service_file(self):
        if platform.system() == "Linux":
            # service_path = "/etc/systemd/system"
            servicefile_path = os.path.realpath(
                os.path.join("/etc", "default", "klipper")
            )
        else:
            flask.abort(
                400,
                description="Invalid request, not on Unix",
            )
        data = flask.request.json
        path_to_configs = data.get("PathToConfigs", [])
        if path_to_configs == []:
            flask.abort(
                400,
                description="Invalid request, the path to servicefiles is not set",
            )

        # The baseconfig setting is a full path (e.g. "~/printer.cfg"), not a
        # filename. Expand it so the servicefile points to the actual config
        # file Klipper loads instead of a literal "~" path.
        baseconfig = os.path.expanduser(
            self._settings.get(["configuration", "baseconfig"])
        )
        replace_path = baseconfig
        sudo_password = data.get("password", "")

        results = servicefile.modify_servicefile(
            self, servicefile_path, replace_path, sudo_password=sudo_password
        )

        return flask.jsonify(results)

    # API for other stuff
    # MARK: restart klipper
    @octoprint.plugin.BlueprintPlugin.route("/restart", methods=["POST"])
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def restart_klipper(self):
        restart_service_system_command = self._settings.get(
            ["configuration", "restart_service_system_command"]
        )
        if restart_service_system_command == "":
            return flask.jsonify(
                dict(
                    status="error",
                    error=dict(
                        message="Restart Command for Klipper not set.",
                        command=restart_service_system_command,
                    ),
                )
            )

        data = flask.request.get_json(silent=True) or {}
        sudo_password = data.get("password", "")

        # Restart klippy to reload config
        if sudo_password:
            success = extra.execute_command_stream(
                self,
                "sudo -S -v",
                lambda line, stream: None,
                stdin_data=sudo_password + "\n",
            )
            if success:
                output, success = extra.execute_command(
                    self, restart_service_system_command
                )
            else:
                output = "Invalid sudo password or sudo not available"
        else:
            output, success = extra.execute_command(
                self, restart_service_system_command
            )
            if not success and _sudo_password_required(output):
                return flask.jsonify(dict(status="password_required"))

        if success:
            logger.log_info(self, "Restarting Klipper.", only_logging=False)
            return flask.jsonify(
                dict(
                    status="success",
                    data=dict(
                        message="Klipper service restarted",
                        command=restart_service_system_command,
                    ),
                )
            )
        else:
            return flask.jsonify(
                dict(
                    status="error",
                    error=dict(
                        message="Could not restart Klipper\n" + output,
                        command=restart_service_system_command,
                    ),
                )
            )

    # get server OS and return a json
    @octoprint.plugin.BlueprintPlugin.route("/serverinfo", methods=["GET"])
    def get_server_info(self):
        return flask.jsonify(status="success", data={"body": platform.system()})

    # MARK: update klipper
    @octoprint.plugin.BlueprintPlugin.route("/update", methods=["POST"])
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def update_klipper(self):
        data = flask.request.json
        force = bool(data.get("forced", False))

        throttled = self._get_throttled()
        if (
            throttled
            and isinstance(throttled, dict)
            and throttled.get("current_issue", False)
            and not self._settings.get_boolean(["configuration", "ignore_throttled"])
        ):
            # currently throttled, we refuse to run
            message = (
                "System is currently throttled, refusing to update "
                "anything due to possible stability issues"
            )
            logger.log_error(self, message, only_logging=False)
            flask.abort(
                409,
                description=message,
            )

        if self._printer.is_printing() or self._printer.is_paused():
            # do not update while a print job is running
            flask.abort(409, description="Printer is currently printing or paused")
        response = extra.basedict()
        response["status"] = "success"
        [output, success] = repo_handler.update_klipper_host(
            self, self._latest_klipper_remote_tag, force
        )
        logger.log_debug(self, output, only_logging=True)
        if success:
            for m in re.finditer(r"HEAD is now at \S*", output):
                output_multiline = output[: m.end()] + "\n" + output[m.end() :]
                break
            else:
                output_multiline = output
            response["data"]["body"] = output_multiline
        else:
            response["status"] = "error"
            response["error"]["message"] = output

        return flask.jsonify(response)

    # MARK: install klipper
    @octoprint.plugin.BlueprintPlugin.route("/install", methods=["POST"])
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def install_klipper(self):
        if self._install_task is not None and self._install_task.is_alive():
            return flask.jsonify(
                dict(
                    status="error",
                    error=dict(message="An install is already in progress"),
                )
            )

        data = flask.request.json or {}
        sudo_password = data.get("password", "")

        def on_line(line, stream):
            self._plugin_manager.send_plugin_message(
                self._identifier,
                {
                    "type": "loglines",
                    "loglines": [{"line": line, "stream": stream}],
                },
            )

        def perform_install():
            try:
                [output, success] = repo_handler.install_klipper_host(
                    self, on_line=on_line, sudo_password=sudo_password
                )
                self._plugin_manager.send_plugin_message(
                    self._identifier,
                    {
                        "type": "result",
                        "result": success,
                        "reason": output if not success else None,
                    },
                )
            except Exception:
                self._logger.exception("Error while installing Klipper")
                self._plugin_manager.send_plugin_message(
                    self._identifier,
                    {
                        "type": "result",
                        "result": False,
                        "reason": "Unknown error, please consult octoprint.log",
                    },
                )
            finally:
                self._install_task = None

        self._install_task = threading.Thread(target=perform_install)
        self._install_task.daemon = True
        self._install_task.start()

        # clear the password reference as soon as the thread has captured it
        sudo_password = None

        return flask.jsonify(dict(status="success", in_progress=True))

    # reset all plugin settings to defaults
    @octoprint.plugin.BlueprintPlugin.route("/resetSettings", methods=["POST"])
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def reset_settings(self):
        defaults = self.get_settings_defaults()
        for key, value in defaults.items():
            self._settings.set([key], value)
        self._settings.save()
        return flask.jsonify(dict(status="success"))

    # return the plugin's default settings (used for per-setting reset buttons)
    @octoprint.plugin.BlueprintPlugin.route("/settingsDefaults", methods=["GET"])
    @Permissions.PLUGIN_KLIPPER_CONFIG.require(403)
    def settings_defaults(self):
        return flask.jsonify(self.get_settings_defaults())

    # MARK: get klipper version
    @octoprint.plugin.BlueprintPlugin.route("/checkKlipperUpdate", methods=["GET"])
    def check_Klipper_Update(self):
        response = extra.basedict()
        response["status"] = "success"
        installed = repo_handler.is_klipper_installed(self)
        response["data"]["klipper_installed"] = installed

        if installed:
            (
                output_klipper_version,
                success_klipper_version,
            ) = repo_handler.get_software_version(self)
            if not success_klipper_version:
                response["error"]["message"] = output_klipper_version
                response["status"] = "error"
            else:
                response["data"]["klipper_version"] = output_klipper_version
        else:
            response["data"]["klipper_version"] = "?"

        # Use the remote passed from the frontend (current input field value)
        # so the check works without saving the settings first.
        remote = flask.request.args.get("remote") or self._settings.get(
            ["configuration", "remote_host_git"]
        )

        (
            self._latest_klipper_remote_tag,
            success_remote_tag,
        ) = repo_handler.retrieve_remote_git_tag(self, remote)
        if not success_remote_tag:
            response["error"]["message"] = self._latest_klipper_remote_tag
            response["status"] = "error"
        else:
            response["data"][
                "latest_klipper_remote_tag"
            ] = self._latest_klipper_remote_tag
            (
                latest_klipper_remote_tag_date,
                success_remote_tag_date,
            ) = repo_handler.retrieve_remote_git_tag_date(
                self, remote, self._latest_klipper_remote_tag
            )
            if success_remote_tag_date:
                response["data"][
                    "latest_klipper_remote_tag_date"
                ] = latest_klipper_remote_tag_date

        return flask.jsonify(response)

    # MARK: get octoklipper version
    @octoprint.plugin.BlueprintPlugin.route("/checkOctoKlipperUpdate", methods=["GET"])
    def check_OctoKlipper_Update(self):
        response = extra.basedict()
        response["status"] = "success"

        (
            self._latest_octoklipper_remote_tag,
            success,
        ) = repo_handler.retrieve_remote_git_tag(
            self, self._settings.get(["configuration", "remote_octoklipper_git"])
        )
        if not success:
            response["error"]["message"] = self._latest_octoklipper_remote_tag
            response["status"] = "error"
        else:
            response["data"][
                "latest_octoklipper_remote_tag"
            ] = self._latest_octoklipper_remote_tag
        return flask.jsonify(response)

    # endregion APIs end

    @time_this(
        logtarget=__name__ + ".timings",
        message="{func}({func_args},{func_kwargs}) took {timing:.2f}ms",
        incl_func_args=True,
        log_enter=True,
        message_enter="Entering {func}({func_args},{func_kwargs})...",
    )
    def _get_file_list(
        self,
        origin,
        path=None,
        filter=None,
        recursive=False,
        level=0,
        allow_from_cache=True,
    ):
        filter_func = None
        if filter:
            filter_func = (
                lambda entry, entry_data: octoprint.filemanager.valid_file_type(
                    entry, type=filter
                )
            )

        with self._file_cache_mutex:
            cache_key = "{}:{}:{}:{}".format(origin, path, recursive, filter)
            files, lastmodified = self._file_cache.get(cache_key, ([], None))
            if (
                not allow_from_cache
                or lastmodified is None
                or lastmodified
                < self._file_manager.last_modified(origin, path=path, recursive=True)
            ):
                files = list(
                    self._file_manager.list_files(
                        origin,
                        path=path,
                        filter=filter_func,
                        recursive=recursive,
                        level=level,
                        force_refresh=not allow_from_cache,
                    )[origin].values()
                )
                lastmodified = self._file_manager.last_modified(
                    origin, path=path, recursive=True
                )
                self._file_cache[cache_key] = (files, lastmodified)

        def analyse_recursively(files, path=None):
            if path is None:
                path = ""

            result = []
            for file_or_folder in files:
                # make a shallow copy in order to not accidentally modify the cached data
                file_or_folder = dict(file_or_folder)

                file_or_folder["origin"] = _FILE_DESTINATION

                if file_or_folder["type"] == "folder":
                    if "children" in file_or_folder:
                        file_or_folder["children"] = analyse_recursively(
                            file_or_folder["children"].values(),
                            path + file_or_folder["name"] + "/",
                        )

                    file_or_folder["refs"] = {
                        "resource": flask.url_for(
                            ".read_config_file",
                            target=_FILE_DESTINATION,
                            file=path + file_or_folder["name"],
                            _external=True,
                        )
                    }
                else:
                    file_or_folder["refs"] = {
                        "resource": flask.url_for(
                            ".read_config_file",
                            target=_FILE_DESTINATION,
                            file=file_or_folder["path"],
                            _external=True,
                        ),
                        "download": flask.url_for(".list_config_files", _external=True)
                        + "download/configs/"
                        + _FILE_DESTINATION
                        + "/"
                        + urlquote(file_or_folder["path"]),
                    }

                result.append(file_or_folder)

            return result

        files = analyse_recursively(files)

        return files

    def _getFileDetails(self, origin, path, recursive=True):
        parent, path = os.path.split(path)
        files = self._get_file_list(origin, path=parent, recursive=recursive, level=1)

        for f in files:
            if f["name"] == path:
                return f
        else:
            return None

    def _validate(self, target, filename):
        try:
            return filename == "/".join(
                map(
                    lambda x: self._file_manager.sanitize_name(target, x),
                    filename.split("/"),
                )
            )
        except ValueError:
            # sanitize_name rejects names containing "/" or "\\"; such a
            # filename is not a valid storage path.
            return False

    def _verifyFileExists(self, origin, filename):
        return self._file_manager.file_exists(origin, filename)

    def _verifyFolderExists(self, origin, foldername):
        return self._file_manager.folder_exists(origin, foldername)

    def get_additional_commands(self, *args, **kwargs):
        restart_type = self._settings.get(["configuration", "reload_used"]) or "HOST"
        setting = RESTART_COMMAND_SETTINGS.get(restart_type)
        if setting is None:
            setting = RESTART_COMMAND_SETTINGS["HOST"]
        command = self._settings.get(["configuration", setting])
        return [
            {
                "name": gettext("Restart Klipper"),
                "action": "octoklipper_restart",
                "command": command,
                "ignore": False,
                "confirm": "<h3><center><b>"
                + gettext("You are about to restart Klipper!")
                + "<br>"
                + gettext("This will stop ongoing prints!")
                + "</b></center></h3><br>Command = "
                + command
                + "",
            }
        ]

    def before_backup_hook(self, *args, **kwargs):
        """Copy all config files to the plugin data "current" folder so every
        OctoPrint backup includes all configs, not only the ones saved through
        the plugin. Runs automatically right before a backup is created."""
        try:
            result = cfg_utils.copy_all_configs_to_current(self)
            if result["status"] == "success":
                logger.log_info(
                    self,
                    "Backup: copied {} configs, skipped {} duplicates".format(
                        len(result["data"]["copied"]),
                        len(result["data"]["skipped"]),
                    ),
                    only_logging=True,
                )
            else:
                logger.log_error(
                    self,
                    "Backup: could not copy configs to current folder: {}".format(
                        result.get("error", {}).get("message", result)
                    ),
                    only_logging=True,
                )
        except Exception:
            self._octoklipper_logger.exception(
                "Error copying configs to current folder before backup"
            )

    def support_cfg_klipperfiles(self, *args, **kwargs):
        return dict(config=dict(cfg=["cfg", "config"]))

    def get_template_sorting(self, sorting, rules):
        """Customize the sidebar template sorting so the plugin's "Macros"
        panel is placed directly below the connection panel.

        OctoPrint appends sidebar entries that are not part of the configured
        order at the end (after "Files"). This hook switches the sidebar to
        ``custom_insert`` so the "Macros" panel can be inserted right after
        the connection panel instead.

        NOTE: ``sorting`` is a shallow copy of the real template_sorting, but
        its values are shared references. We must MUTATE ``sorting["sidebar"]``
        in place (not replace it) so the change reaches the real dict, and
        return ``[]`` — returning a ``(key, order, rule)`` tuple would register
        the order under a prefixed phantom key (``plugin_klipper_sidebar``)
        instead of ``sidebar``.
        """
        self._logger.debug(
            "OctoKlipper get_template_sorting hook called sorting_keys=%s rules_keys=%s",
            sorted(sorting.keys()),
            sorted(rules.keys()),
        )
        if "sidebar" in sorting:
            sorting["sidebar"].update(
                add="custom_insert",
                key="name",
                custom_insert_entries=lambda missing: {},
                custom_insert_order=self._insert_macros_sidebar_after_connection,
            )
        return []

    def _insert_macros_sidebar_after_connection(self, existing, missing):
        """Insert the "Macros" and "Klipper Macros" sidebar entries directly
        below the connection panel; all other missing entries are appended at
        the end (the default behavior)."""
        self._logger.debug(
            "OctoKlipper custom_insert_order existing=%s missing=%s", existing, missing
        )
        result = list(existing)
        for key in missing:
            # The sidebar entry keys are the plugin _key values, e.g.
            # "plugin_klipper_macros" for the macros panel and
            # "plugin_klipper_parsed_macros" for the Klipper Macros panel.
            if key == "plugin_klipper_macros" and "connection" in result:
                result.insert(result.index("connection") + 1, key)
            elif key == "plugin_klipper_parsed_macros":
                # Place the "Klipper Macros" panel directly below the "Macros"
                # panel (or below the connection panel if the Macros panel is
                # not present).
                if "plugin_klipper_macros" in result:
                    result.insert(result.index("plugin_klipper_macros") + 1, key)
                elif "connection" in result:
                    result.insert(result.index("connection") + 1, key)
                else:
                    result.append(key)
            else:
                result.append(key)
        self._logger.debug("OctoKlipper custom_insert_order result=%s", result)
        return result

    def get_update_information(self):
        return dict(
            klipper=dict(
                displayName=self._plugin_name,
                displayVersion=self._plugin_version,
                type="github_release",
                current=self._plugin_version,
                user="thelastWallE",
                repo="OctoprintKlipperPlugin",
                pip="https://github.com/thelastWallE/OctoprintKlipperPlugin/archive/{target_version}.zip",
                stable_branch=dict(
                    name="Stable", branch="master", comittish=["master"]
                ),
                prerelease_branches=[
                    dict(
                        name="Release Candidate",
                        branch="rc",
                        comittish=["rc", "master"],
                    )
                ],
            )
        )


__plugin_name__ = "OctoKlipper"
__plugin_pythoncompat__ = ">=3.10,<4"


def __plugin_load__():
    global __plugin_implementation__
    global __plugin_hooks__
    __plugin_implementation__ = KlipperPlugin()
    __plugin_hooks__ = {
        "octoprint.system.additional_commands": __plugin_implementation__.get_additional_commands,
        "octoprint.server.http.routes": __plugin_implementation__.route_hook,
        "octoprint.access.permissions": __plugin_implementation__.get_additional_permissions,
        "octoprint.filemanager.extension_tree": __plugin_implementation__.support_cfg_klipperfiles,
        "octoprint.comm.protocol.atcommand.sending": __plugin_implementation__.process_at_command,
        "octoprint.comm.protocol.gcode.sent": __plugin_implementation__.process_sent_gcode,
        "octoprint.comm.protocol.gcode.received": __plugin_implementation__.on_parse_gcode,
        "octoprint.plugin.softwareupdate.check_config": __plugin_implementation__.get_update_information,
        "octoprint.plugin.backup.before_backup": __plugin_implementation__.before_backup_hook,
        "octoprint.ui.web.templatetypes": __plugin_implementation__.get_template_sorting,
    }
