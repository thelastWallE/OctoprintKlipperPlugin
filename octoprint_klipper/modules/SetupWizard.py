# -*- coding: utf-8 -*-
"""Diagnostics for the OctoKlipper setup wizard.

Pure logic (no OctoPrint imports) so every check can be unit tested directly,
matching KlipperMacroParser / KlipperLogAnalyzer. The plugin layer feeds these
functions plain values and turns the results into the wizard's step list.

The wizard is a diagnostic + guided-fix tool: it never rewrites printer.cfg.
"""

from __future__ import absolute_import, division, print_function, unicode_literals

import glob
import os
import re

from flask_babel import gettext

from octoprint_klipper.modules.KlipperMacroParser import (
    _INCLUDE_RE,
    _SECTION_RE,
    find_missing_includes as _find_missing_includes,
    iter_config_tree,
    read_config_file,
)

# Sections that matter for an OctoPrint-driven Klipper workflow, with the
# severity to report when they are missing. Sourced from Klipper's
# Config_Reference.md and OctoPrint.md.
#
# [mcu] and [printer] are mandatory for Klipper to start at all. [virtual_sdcard]
# and [pause_resume] are not strictly required, but Klipper's own docs recommend
# them for an OctoPrint setup (virtual_sdcard.path should point at OctoPrint's
# upload directory; pause_resume gives position capture/restore).
def _required_sections():
    """The sections to check, with reasons translated for the active locale.

    Built per call (rather than as a module constant) so babel extracts the
    literal gettext() calls and the lookup uses the request's locale instead of
    the one in effect at import time.
    """
    return (
        (
            "mcu",
            "error",
            gettext(
                "The micro-controller link. Without it Klipper cannot talk to the printer."
            ),
            "https://www.klipper3d.org/Config_Reference.html#mcu",
        ),
        (
            "printer",
            "error",
            gettext(
                "High level printer settings (kinematics, max_velocity, max_accel). "
                "All three are mandatory."
            ),
            "https://www.klipper3d.org/Config_Reference.html#printer",
        ),
        (
            "virtual_sdcard",
            "warning",
            gettext(
                "Lets Klipper read g-code from a host directory. Klipper's docs recommend "
                "pointing path at OctoPrint's upload directory (~/.octoprint/uploads/)."
            ),
            "https://www.klipper3d.org/Config_Reference.html#virtual_sdcard",
        ),
        (
            "pause_resume",
            "warning",
            gettext(
                "Pause/Resume with position capture and restore. Without it OctoPrint's "
                "pause is degraded."
            ),
            "https://www.klipper3d.org/Config_Reference.html#pause_resume",
        ),
        (
            "exclude_object",
            "info",
            gettext("Enables cancelling individual objects during a print."),
            "https://www.klipper3d.org/Config_Reference.html#exclude_object",
        ),
        (
            "save_variables",
            "info",
            gettext(
                "Needed by OctoKlipper's Save Variables dialog (requires a filename option)."
            ),
            "https://www.klipper3d.org/Config_Reference.html#save_variables",
        ),
        (
            "idle_timeout",
            "info",
            gettext("Controls what Klipper does when the printer sits idle."),
            "https://www.klipper3d.org/Config_Reference.html#idle_timeout",
        ),
        (
            "respond",
            "info",
            gettext(
                "Lets macros send messages to the OctoPrint console (M118 / RESPOND)."
            ),
            "https://www.klipper3d.org/Config_Reference.html#respond",
        ),
    )

_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}

# Klipper's virtual serial port. The modern printer_data layout is preferred;
# /tmp/printer is the older location and the plugin's current default.
MODERN_SERIAL_PORT = "~/printer_data/comms/klippy.serial"
LEGACY_SERIAL_PORT = "/tmp/printer"

# KIAUH installs Klipper under the home directory of the user that ran it. That
# is not necessarily the user OctoPrint runs as (e.g. OctoPi's "pi" vs. the
# user that installed Klipper), so ~ can point at the wrong home. Klipper writes
# klippy.serial as a symlink to /dev/pts/N, which only resolves while Klipper
# runs, so these matches are allowed to be dangling.
MODERN_SERIAL_PORT_PATTERNS = (
    "/home/*/printer_data/comms/klippy.serial",
    "/root/printer_data/comms/klippy.serial",
)

# KIAUH's Klipper reads printer.cfg from ~/printer_data/config, which is also
# the plugin's default. Older versions used ~/klipper_configs, so their uploads
# ended up in a directory Klipper never reads.
MODERN_CONFIG_DIR = "~/printer_data/config"
MODERN_CONFIG_DIR_PATTERNS = (
    "/home/*/printer_data/config",
    "/root/printer_data/config",
)

# Klipper wants "cancel" here: it keeps the connection alive when a print is
# cancelled, which is what OctoPrint expects.
EXPECTED_ERROR_HANDLING = "cancel"

# The Moonraker Connector is experimental. See docs/setup-wizard.md.
#
# Two different names are involved and mixing them up makes detection fail
# silently (the plugin is reported as not installed):
#  * the plugin identifier is the entry point name OctoPrint registers the
#    plugin under, which is the key for get_plugin_info();
#  * the connector name is what the connector class and its connection_options
#    template declare, which is the value of printerConnection.preferred.connector
#    and connection_state.connector.
MOONRAKER_CONNECTOR_ID = "moonraker_connector"
MOONRAKER_CONNECTOR_NAME = "moonraker"
MOONRAKER_DEFAULT_PORT = 7125

# The serial connector is the one whose lines OctoKlipper already reads through
# OctoPrint's gcode received hook. Every other connector has to log instead;
# OctoKlipper picks that up through PrinterCallback.on_printer_add_log (see
# KlipperPlugin.handle_printer_log_line).
SERIAL_CONNECTOR = "serial"

# Latest release of the connector (github.com/OctoPrint/
# OctoPrint-MoonrakerConnector). Only used in the warning when the connector is
# not installed; an installed one reports its own version. Bump deliberately.
MOONRAKER_CONNECTOR_VERSION = "0.1.2"

# The Moonraker Connector prefixes every line it logs: responses with "<<<",
# sent commands with ">>>" and the continuation of a multi-line entry with
# "..." (see client._to_multiline_loglines). The prefixes are the connector's
# own, not Klipper's, so they have to go before OctoKlipper parses a line — and
# a command must never be parsed as an answer.
CONNECTOR_LOG_PREFIXES = (
    ("<<< ", "received"),
    (">>> ", "sent"),
    ("... ", "continued"),
)

# Every connector logs printer responses with this prefix; the wizard accepts
# any printer reply as proof and shows this one as the usual answer.
CONNECTOR_RESPONSE_PREFIX = "<<< "


def _mapping(value):
    """``value`` as a mapping, or an empty one for anything else."""
    return value if hasattr(value, "get") else {}


def _text(value):
    """``value`` when it is a non-empty string, otherwise ``None``."""
    return value if isinstance(value, str) and value.strip() else None


def _port(value):
    """``value`` as a port number, or ``None`` when it is not one."""
    try:
        port = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return port if 0 < port < 65536 else None


def connection_info(preferred, live_state=None):
    """Non-secret summary of the configured and the active connection.

    ``preferred`` is OctoPrint's ``printerConnection.preferred`` settings tree
    (``{"connector": "moonraker", "parameters": {"host": ..., "port": ...,
    "apikey": ...}}``), ``live_state`` the runtime
    ``Printer.connection_state``. The live values win, because they are what
    OctoKlipper actually talks to; the configured ones are shown while nothing
    is connected.

    The API key is only reported as set or unset — its value must never reach
    the browser, and copying unknown keys blindly would do exactly that.
    """
    preferred = _mapping(preferred)
    live = _mapping(live_state)
    parameters = _mapping(preferred.get("parameters"))

    connector = _text(live.get("connector")) or _text(preferred.get("connector"))
    host = _text(live.get("host")) or _text(parameters.get("host"))
    port = _port(live.get("port")) or _port(parameters.get("port"))
    state = _text(live.get("state"))
    connector = connector or SERIAL_CONNECTOR

    return {
        "connector": connector,
        # "Offline" is what OctoPrint reports while nothing is connected.
        "connected": bool(_text(live.get("connector"))) and state != "Offline",
        # Connector setups (e.g. Moonraker) do not use the virtual serial port,
        # so the wizard hides the serial diagnostics and fixes for them.
        "uses_serial": connector == SERIAL_CONNECTOR,
        "host": host,
        "port": port,
        "apikey_set": bool(parameters.get("apikey") or live.get("apikey")),
        "state": state,
    }


def moonraker_warning(version=None):
    """The experimental-Moonraker warning, translated for the active locale.

    Built per call so babel extracts the literal and the lookup uses the
    request's locale. The version is a format parameter, so a new connector
    release does not invalidate the translations.
    """
    return gettext(
        "The Moonraker Connector is experimental and unfinished. Version "
        "%(version)s requires OctoPrint 2.0 and is still under development. "
        "OctoKlipper works through it: printer responses are read from the "
        "connector's log instead of the serial port. Expect rough edges in both "
        "plugins and report connector problems to the connector's issue tracker."
    ) % {"version": version or MOONRAKER_CONNECTOR_VERSION}


def moonraker_version(plugin_info):
    """The connector's version from OctoPrint's plugin info, or ``None``.

    OctoPrint 2.0's ``PluginInfo`` exposes attributes; 1.11's (and plain mocks
    in tests) is a dict.
    """
    if not plugin_info:
        return None
    version = getattr(plugin_info, "version", None)
    if version is None and isinstance(plugin_info, dict):
        version = plugin_info.get("version")
    return version


def moonraker_startup_notice(plugin_info):
    """The one-off note shown when the Moonraker Connector is installed.

    ``None`` when the connector is not installed, so startup stays silent for
    everybody else. Kept apart from :func:`moonraker_warning` so the wizard's
    always-visible warning and the startup popup can differ.
    """
    info = check_moonraker(plugin_info)
    if not info["installed"]:
        return None
    return gettext(
        "The Moonraker Connector %(version)s is installed. OctoKlipper is "
        "supported with it: printer responses are read from the connector's log "
        "instead of the serial port. The connector is still under development, "
        "so both plugins may still show rough edges."
    ) % {"version": info["version"] or gettext("unknown version")}


def expected_status_response(connector):
    """The text the wizard shows as the usual answer over ``connector``.

    Any printer reply proves the connection — an error reply included — so this
    only labels what the user will probably see. The serial connector's
    handshake logs Klipper's "Unable to open config file" error after
    ``status``; connectors log the prefix of a printer response line instead.
    """
    if connector == SERIAL_CONNECTOR:
        return EXPECTED_STATUS_ERROR
    return CONNECTOR_RESPONSE_PREFIX


def connector_log_line(line):
    """Split a connector log line into ``(direction, text)``.

    ``direction`` is ``"received"`` for printer responses, ``"sent"`` for
    commands the connector logged and ``"continued"`` for the rest of a
    multi-line entry; ``None`` when the line carries no connector prefix. The
    text is ``None`` for an empty line, so callers can skip it.
    """
    if line is None:
        return None, None
    text = str(line)
    direction = None
    for prefix, kind in CONNECTOR_LOG_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix) :]
            direction = kind
            break
    if not text.strip():
        return None, None
    return direction, text


def strip_connector_log_prefix(line):
    """Drop a connector's log prefix from a printer log line.

    Returns ``None`` for an empty line, so callers can skip it. Leading blanks
    of unprefixed lines are kept: Klipper's own indentation is meaningful in the
    ``//`` response buffer.
    """
    return connector_log_line(line)[1]


# Klipper raises this when it cannot read printer.cfg. It is the usual answer
# over the virtual serial port, so the wizard shows it as a hint — it is not
# required, any reply from the printer verifies the connection.
EXPECTED_STATUS_ERROR = "Unable to open config file"


def resolve_path(value):
    """Expand ``~`` and environment variables in a configured path.

    Settings like ``configuration/klipper_path`` are stored as the user typed
    them (e.g. ``~/klipper09/klipper``). Every other part of the plugin expands
    them before touching the filesystem (see repo_handler.get_software_version),
    so the wizard must too — otherwise a perfectly valid path is reported as
    missing.

    Args:
        value (str): the raw setting value.

    Returns:
        str: the expanded, normalized path, or ``""`` for an empty value.
    """
    if not value:
        return ""
    return os.path.normpath(os.path.expandvars(os.path.expanduser(value)))


def additional_ports_path(octoprint_version):
    """Return the settings path holding OctoPrint's additional serial ports.

    OctoPrint 2.0 moved the serial settings to ``plugins.serial_connector.*``
    and installs a read-only compatibility overlay for the legacy ``serial.*``
    paths, so writes to the old path are silently dropped. Writing to the wrong
    path means the Klipper virtual serial port never shows up in the port list.

    Args:
        octoprint_version (str): the running OctoPrint version string, e.g.
            ``"2.0.0rc6"`` or ``"1.11.0"``.

    Returns:
        list: the settings path to read/write.
    """
    if octoprint_version and _is_octoprint_2(octoprint_version):
        return ["plugins", "serial_connector", "additionalPorts"]
    return ["serial", "additionalPorts"]


def is_octoprint_2(version):
    """True when ``version`` is OctoPrint 2.0.0 or newer.

    Parsed manually rather than via octoprint.util.version so this module stays
    free of OctoPrint imports (and therefore unit testable). Pre-release
    suffixes (``2.0.0rc6``) compare as their base version.
    """
    m = re.match(r"^\s*(\d+)\.(\d+)", str(version))
    if not m:
        return False
    return (int(m.group(1)), int(m.group(2))) >= (2, 0)


# Kept as a private alias for readability inside this module.
_is_octoprint_2 = is_octoprint_2


def find_missing_includes(baseconfig_path):
    """Find ``[include ...]`` directives whose target file does not exist.

    Walks the whole tree starting at ``baseconfig_path``, so missing includes in
    nested files are reported too.

    Args:
        baseconfig_path (str): absolute path to the base config (printer.cfg).

    Returns:
        list: dicts with ``line``, ``include``, ``startColumn``, ``endColumn``
        and ``chain`` for each missing include.
    """
    if not baseconfig_path or not os.path.isfile(baseconfig_path):
        return []
    return _find_missing_includes(
        read_config_file(baseconfig_path), os.path.dirname(baseconfig_path)
    )


def collect_sections(baseconfig_path):
    """Map every config section in the tree to the file that defines it.

    Starts at ``baseconfig_path`` (printer.cfg) and follows ``[include ...]``
    directives recursively, so a section defined in an included file counts as
    present.

    Args:
        baseconfig_path (str): absolute path to the base config (printer.cfg).

    Returns:
        dict: ``{section_name: realpath}``. Section names are lowercased;
        the first definition wins.
    """
    sections = {}
    for path, content in iter_config_tree(baseconfig_path):
        for _line_no, line in _iter_lines(content):
            if _INCLUDE_RE.match(line):
                continue
            m = _SECTION_RE.match(line)
            if not m:
                continue
            name = m.group(1).strip().lower()
            if name and name not in sections:
                sections[name] = path
    return sections


def check_required_sections(baseconfig_path_or_sections):
    """Report which sections an OctoPrint-driven Klipper setup is missing.

    Args:
        baseconfig_path_or_sections: either an absolute path to the base config
            (the tree is walked) or an already-collected sections dict.

    Returns:
        list: one dict per section, sorted errors first, with keys ``section``,
        ``present``, ``severity``, ``reason``, ``docs`` and ``source`` (the file
        defining it, or ``None``).
    """
    if isinstance(baseconfig_path_or_sections, dict):
        sections = baseconfig_path_or_sections
    else:
        sections = collect_sections(baseconfig_path_or_sections)

    result = []
    for section, severity, reason, docs in _required_sections():
        result.append(
            dict(
                section=section,
                present=section in sections,
                severity=severity,
                reason=reason,
                docs=docs,
                source=sections.get(section),
            )
        )
    result.sort(key=lambda e: _SEVERITY_ORDER.get(e["severity"], 99))
    return result


def preferred_serial_port(current_port, modern_exists, modern_port=None, legacy_port=None):
    """Return the serial port to switch to, or ``None`` to leave it alone.

    Modern Klipper installs write their virtual serial port to
    ``~/printer_data/comms/klippy.serial`` and never create ``/tmp/printer``, so
    the legacy default can only ever fail on such a host. Only the legacy
    default (or an empty value) is upgraded — a port the user picked is left
    untouched.

    Args:
        current_port (str): the port configured in OctoKlipper.
        modern_exists (bool): whether the modern port file exists.
        modern_port (str, optional): the modern path; defaults to
            :data:`MODERN_SERIAL_PORT`.
        legacy_port (str, optional): the legacy default; defaults to
            :data:`LEGACY_SERIAL_PORT`.

    Returns:
        str or None: the absolute modern path to store, or ``None``.
    """
    modern_port = modern_port or MODERN_SERIAL_PORT
    legacy_port = legacy_port or LEGACY_SERIAL_PORT
    if not modern_exists:
        return None

    modern_path = os.path.expanduser(modern_port)
    current = (current_port or "").strip()
    if current and current != legacy_port and current != modern_port:
        return None
    if os.path.expanduser(current) == modern_path:
        return None
    return modern_path


def with_serial_port(additional_ports, new_port, old_port=None):
    """Return the additional-ports list with ``new_port`` in place.

    The previous entry is removed so the port list does not accumulate dead
    paths, and the new one is appended unless it is already there.

    Args:
        additional_ports (list): OctoPrint's configured additional ports.
        new_port (str): the port to add; an empty value changes nothing.
        old_port (str, optional): the entry to drop, e.g. the legacy default.

    Returns:
        list: the new list (never ``None``).
    """
    ports = [port for port in (additional_ports or []) if port and port != old_port]
    if new_port and new_port not in ports:
        ports.append(new_port)
    return ports


def validate_detected_port(value, candidates):
    """Validate a detected serial port before it is written to the settings.

    Only a path from the server's own candidate list, resolving to an existing
    file, is accepted, so the wizard fix cannot be abused as a generic settings
    writer.

    Args:
        value (str): the port reported by the client.
        candidates (list): known candidates from the wizard payload.

    Returns:
        str or None: the absolute path to store, or ``None`` when rejected.
    """
    if not value or not candidates:
        return None

    expanded = os.path.expanduser(value)
    if not os.path.isabs(expanded):
        return None
    if expanded not in [os.path.expanduser(candidate) for candidate in candidates if candidate]:
        return None
    # lexists, not exists: Klipper's klippy.serial is a symlink to a pty that
    # only resolves while Klipper runs, so a dangling link is a valid port.
    if not os.path.lexists(expanded):
        return None
    return expanded


def describe_serial_port(path, exists, is_symlink=False, target=None):
    """Describe a serial port path from already-collected filesystem facts.

    Pure so the symlink cases can be unit tested without creating devices.

    Klipper writes ``~/printer_data/comms/klippy.serial`` as a symlink to a pty
    such as ``/dev/pts/0``. That target only exists while Klipper runs, so a
    dangling symlink is the normal state on a stopped Klipper and must not be
    reported as a missing port.

    Args:
        path (str): the port path as configured.
        exists (bool): whether the path resolves (``os.path.exists``).
        is_symlink (bool): whether the path itself is a symlink.
        target (str, optional): the link target, when known.

    Returns:
        dict: ``path``, ``exists``, ``is_symlink``, ``target``, ``dangling``
        and ``is_pty``.
    """
    return dict(
        path=path,
        exists=bool(exists),
        is_symlink=bool(is_symlink),
        target=target,
        dangling=bool(is_symlink and not exists),
        is_pty=bool(target and str(target).startswith("/dev/pts/")),
    )


def serial_port_state(path):
    """Read the filesystem facts for a serial port path.

    Uses ``os.path.islink`` (not ``exists``) so a dangling Klipper symlink is
    still recognised as a configured port.
    """
    expanded = resolve_path(path or "")
    is_link = bool(expanded) and os.path.islink(expanded)
    return describe_serial_port(
        expanded,
        os.path.exists(expanded),
        is_link,
        os.path.realpath(expanded) if is_link else None,
    )


def absolute_serial_port(port):
    """Return the absolute path for a configured serial port, or ``None``.

    OctoPrint passes additional ports to ``glob.glob()``, which expands neither
    ``~`` nor environment variables, so a tilde path never shows up in its port
    list. The stored value therefore has to be absolute.

    Args:
        port (str): the configured value.

    Returns:
        str or None: the expanded absolute path, or ``None`` for an empty or
        still-relative value.
    """
    if not port:
        return None
    expanded = os.path.expanduser(os.path.expandvars(str(port).strip()))
    # A leading "/" counts as absolute even on Windows, where ntpath.isabs()
    # wants a drive: the plugin only ever deals with POSIX device paths.
    if not (os.path.isabs(expanded) or expanded.startswith("/")):
        return None
    return expanded


def normalize_serial_ports(port, additional_ports):
    """Expand ``~``/env vars in the configured port and the additional list.

    Args:
        port (str): the configured port.
        additional_ports (list): OctoPrint's configured additional ports.

    Returns:
        tuple: ``(port, additional_ports, changed)``.
    """
    entries = list(additional_ports or [])
    normalized_port = absolute_serial_port(port) or port

    normalized = []
    for entry in entries:
        absolute = absolute_serial_port(entry) or entry
        if absolute not in normalized:
            normalized.append(absolute)

    changed = normalized_port != port or normalized != entries
    return normalized_port, normalized, changed


def find_kiauh_config_dirs(patterns=None, globber=None, isdir=None):
    """Absolute KIAUH ``printer_data/config`` directories on this host.

    Args:
        patterns (tuple, optional): glob patterns to search.
        globber (callable, optional): ``glob.glob`` replacement for tests.
        isdir (callable, optional): ``os.path.isdir`` replacement for tests.

    Returns:
        list: sorted, de-duplicated absolute directories that exist.
    """
    globber = globber or glob.glob
    isdir = isdir or os.path.isdir
    found = set()
    for pattern in patterns or MODERN_CONFIG_DIR_PATTERNS:
        for match in globber(pattern) or []:
            if match and isdir(match):
                found.add(match)
    return sorted(found)


def check_config_dir(
    config_path, baseconfig, config_path_exists, baseconfig_exists, candidates=None
):
    """Check the configured Klipper config directory and base config.

    Args:
        config_path (str): the configured config directory.
        baseconfig (str): the configured base config file.
        config_path_exists (bool): whether the directory exists.
        baseconfig_exists (bool): whether the base config file exists.
        candidates (list, optional): detected KIAUH config directories.

    Returns:
        dict: ``ok``, ``status`` (``ok``/``error``) and ``suggestion`` (a
        detected directory, or ``None``).
    """
    ok = bool(config_path_exists and baseconfig_exists)
    suggestion = None
    if not ok:
        current = os.path.normpath(config_path or "")
        for candidate in candidates or []:
            if candidate and os.path.normpath(candidate) != current:
                suggestion = candidate
                break
    return dict(
        ok=ok,
        status="ok" if ok else "error",
        suggestion=suggestion,
    )


def validate_detected_config_path(value, candidates):
    """Validate a detected config directory before it is written to the settings.

    Only a directory from the server's own candidate list is accepted, so the
    wizard fix cannot be used as a generic settings writer.

    Args:
        value (str): the directory reported by the client.
        candidates (list): known candidates from the wizard payload.

    Returns:
        str or None: the absolute directory to store, or ``None`` when rejected.
    """
    if not value or not candidates:
        return None

    expanded = os.path.expanduser(value)
    if not os.path.isabs(expanded) and not expanded.startswith("/"):
        return None
    if expanded not in [os.path.expanduser(c) for c in candidates if c]:
        return None
    if not os.path.isdir(expanded):
        return None
    return expanded


def preferred_config_path(config_path, baseconfig_exists, candidates=None):
    """Return the config directory to switch to, or ``None`` to leave it alone.

    Switches only when the configured base config is missing — OctoPrint creates
    the configured storage directory on startup, so "directory missing" is not a
    usable signal, and a working base config is never replaced.

    Args:
        config_path (str): the configured config directory.
        baseconfig_exists (bool): whether the configured base config file exists.
        candidates (list, optional): detected KIAUH config directories.

    Returns:
        str or None: the absolute directory to store, or ``None``.
    """
    if baseconfig_exists:
        return None
    current = os.path.normpath(config_path or "")
    for candidate in candidates or []:
        if candidate and os.path.normpath(candidate) != current:
            return candidate
    return None


def find_modern_serial_ports(patterns=None, globber=None):
    """Absolute ``klippy.serial`` paths found in other users' homes.

    KIAUH installs Klipper in the home of the user that ran it, which may not be
    the user OctoPrint runs as, so ``~`` can resolve to the wrong home. The
    matches are returned as absolute paths because OctoPrint's own serial port
    list passes additional ports through ``glob.glob``, which does not expand
    ``~``. A dangling symlink still counts (Klipper not running).

    Args:
        patterns (tuple, optional): glob patterns to search.
        globber (callable, optional): ``glob.glob`` replacement for tests.

    Returns:
        list: sorted, de-duplicated absolute paths.
    """
    globber = globber or glob.glob
    found = set()
    for pattern in patterns or MODERN_SERIAL_PORT_PATTERNS:
        for match in globber(pattern) or []:
            if match:
                found.add(match)
    return sorted(found)


def check_serial_port(port, additional_ports, port_state, candidates=None):
    """Check whether the Klipper virtual serial port is usable.

    Args:
        port (str): the port configured in OctoKlipper.
        additional_ports (list): OctoPrint's configured additional ports.
        port_state (dict or bool): the result of :func:`describe_serial_port`
            (a plain bool is accepted as the legacy "exists" shorthand).
        candidates (list, optional): other known Klipper serial ports to
            suggest when the configured one is not usable.

    Returns:
        dict: ``port``, ``registered``, ``port_exists``, ``status``
        (``ok``/``warning``/``error``), ``ok``, ``dangling``, ``target``,
        ``is_pty`` and ``suggestion`` (a better candidate, or ``None``).
    """
    if not isinstance(port_state, dict):
        port_state = describe_serial_port(port, bool(port_state))

    registered = bool(port) and port in (additional_ports or [])
    port_exists = bool(port_state.get("exists"))
    dangling = bool(port_state.get("dangling"))
    # A tilde/env-var path can never work: OctoPrint's port list goes through
    # glob.glob(), which does not expand it, and the port can never be opened.
    needs_expansion = bool(port) and absolute_serial_port(port) != port

    if needs_expansion:
        status = "error"
    elif registered and port_exists:
        status = "ok"
    elif registered and dangling:
        # Klipper's klippy.serial is a symlink to a pty that only exists while
        # Klipper runs, so this is expected on a stopped Klipper.
        status = "warning"
    else:
        status = "error"

    suggestion = None
    if status != "ok":
        for candidate in candidates or []:
            if candidate and candidate != port:
                suggestion = candidate
                break
    return dict(
        port=port,
        registered=registered,
        port_exists=port_exists,
        needs_expansion=needs_expansion,
        status=status,
        ok=status == "ok",
        dangling=dangling,
        target=port_state.get("target"),
        is_pty=bool(port_state.get("is_pty")),
        suggestion=suggestion,
    )


def check_error_handling(error_handling):
    """Check OctoPrint's "what to do on an unhandled printer error" setting.

    Klipper wants ``cancel``: keep the connection alive and cancel the print.

    Args:
        error_handling (str): the current value (``disconnect``/``cancel``/
            ``ignore``).

    Returns:
        dict: ``current``, ``expected`` and ``ok``.
    """
    return dict(
        current=error_handling,
        expected=EXPECTED_ERROR_HANDLING,
        ok=error_handling == EXPECTED_ERROR_HANDLING,
    )


def error_handling_to_settings(value):
    """Translate the 2.0 ``errorHandling`` enum into OctoPrint 1.11 settings.

    OctoPrint 1.11 has no ``serial.errorHandling``; it stores the same intent as
    two booleans. The mapping mirrors OctoPrint 2.0's own serial compatibility
    overlay (``init_serial_compat_overlay``).

    Args:
        value (str): ``disconnect``, ``cancel`` or ``ignore``.

    Returns:
        dict: the two 1.11 boolean settings, or ``{}`` for an unknown value.
    """
    mapping = {
        "disconnect": {"disconnectOnErrors": True, "ignoreErrorsFromFirmware": False},
        "cancel": {"disconnectOnErrors": False, "ignoreErrorsFromFirmware": False},
        "ignore": {"disconnectOnErrors": False, "ignoreErrorsFromFirmware": True},
    }
    return dict(mapping.get(value, {}))


def error_handling_from_settings(disconnect_on_errors, ignore_errors_from_firmware):
    """Derive the 2.0 ``errorHandling`` enum from OctoPrint 1.11's booleans.

    Inverse of :func:`error_handling_to_settings`. Either argument being ``None``
    (never saved) falls back to OctoPrint 1.11's default of disconnecting on
    errors.

    Args:
        disconnect_on_errors: the 1.11 ``serial.disconnectOnErrors`` value.
        ignore_errors_from_firmware: the ``serial.ignoreErrorsFromFirmware`` value.

    Returns:
        str: ``disconnect``, ``cancel`` or ``ignore``.
    """
    if ignore_errors_from_firmware:
        return "ignore"
    if disconnect_on_errors is None and ignore_errors_from_firmware is None:
        return "disconnect"
    if disconnect_on_errors:
        return "disconnect"
    return "cancel"


KLIPPER_SERVICE_CANDIDATES = ("klipper", "klippy")

# Tokens that are never the service name in a restart command.
_SERVICE_COMMAND_WORDS = frozenset(
    {
        "sudo",
        "doas",
        "service",
        "systemctl",
        "initctl",
        "restart",
        "start",
        "stop",
        "reload",
        "status",
        "is-active",
        "enable",
        "disable",
    }
)

KLIPPER_DOCS_URL = "https://www.klipper3d.org/Installation.html"


def parse_service_name(command):
    """Extract the systemd/SysV unit name from a configured service command.

    OctoKlipper's ``configuration/restart_service_system_command`` default is
    ``sudo service klipper restart``, but users may configure ``systemctl`` or a
    custom unit name. Rather than hardcoding "klipper", the name is taken from
    whatever that command references, so a renamed unit is still checked.

    Args:
        command (str): e.g. ``"sudo service klipper restart"``.

    Returns:
        str, optional: the unit name without any ``.service`` suffix, or
        ``None`` when nothing recognisable is present.
    """
    if not command:
        return None
    for raw in re.split(r"\s+", str(command).strip()):
        token = raw.strip().strip("'\"")
        if not token or token.startswith("-"):
            continue
        base = os.path.basename(token).lower()
        if base in _SERVICE_COMMAND_WORDS:
            continue
        if base.endswith(".service"):
            base = base[: -len(".service")]
        return base
    return None


def interpret_service_state(output):
    """Map ``systemctl is-active`` output onto a wizard service state.

    The command's exit code is not enough: it returns non-zero for anything
    that is not ``active``, so ``failed`` and ``inactive`` would be
    indistinguishable. The printed state is what matters.

    Args:
        output (str): the command's stdout.

    Returns:
        str: ``running``, ``stopped``, ``failed`` or ``unknown``.
    """
    lines = (output or "").strip().splitlines()
    state = lines[0].strip().lower() if lines else ""
    if state in ("active", "activating", "reloading"):
        return "running"
    if state in ("inactive", "deactivating", "dead"):
        return "stopped"
    if state == "failed":
        return "failed"
    return "unknown"


# Klippy writes a "Starting Klippy..." banner (whose second line is the exact
# Args line) before every configure attempt and never retries a failed one, so
# only the lines after the last banner describe the printer's current state.
KLIPPER_LOG_START_MARKERS = ("Starting Klippy...", "Args: ")
KLIPPER_LOG_TAIL_LINES = 200

# Lines that mean Klipper's configure attempt failed. The first match in a
# banner block is the cause; "Error configuring printer" only summarises it.
KLIPPER_LOG_START_ERRORS = (
    "Unable to connect",
    "Unable to open serial port",
    "configfile.error",
    "Error configuring printer",
)


def klipper_startup_error(lines):
    """Return the fatal line of Klipper's last start attempt, or ``None``.

    A running Klipper service does not mean Klipper configured the printer:
    ``mcu 'mcu': Unable to connect`` leaves Klippy in the error state, and it
    never retries by itself. The log keeps older failures too, so the lines are
    scanned from the last startup banner onwards — a later successful start
    therefore clears an older failure instead of reporting it.

    Args:
        lines (iterable): the tail of ``klippy.log``, newest last.

    Returns:
        str, optional: the first fatal line of the last start attempt, or
        ``None`` when that attempt did not fail (or no banner is in the tail).
    """
    lines = list(lines or [])
    start = 0
    for index, line in enumerate(lines):
        if any(line.startswith(marker) for marker in KLIPPER_LOG_START_MARKERS):
            start = index
    for line in lines[start:]:
        if any(marker in line for marker in KLIPPER_LOG_START_ERRORS):
            return line.strip()
    return None


def check_klipper_host(
    platform_name, path, path_exists, service_state, startup_error=None
):
    """Report whether a usable Klipper host is present on this machine.

    Klipper's host software (klippy) is **Linux-only** — its install docs assume
    "a Linux-based host". On Windows/macOS a ``~/klipper`` directory is only a
    source checkout: cloning and reading the git version work fine, so the
    Update tab looks healthy, but nothing can actually run and OctoPrint can
    never connect to it locally. Saying that plainly is the whole point of this
    check.

    Args:
        platform_name (str): ``platform.system()``, e.g. ``"Linux"``.
        path (str): the resolved Klipper install path.
        path_exists (bool): whether that directory exists.
        service_state (str): from :func:`interpret_service_state`.
        startup_error (str, optional): the fatal line of Klipper's last start
            attempt, from :func:`klipper_startup_error`. A running unit only
            means the process is alive; Klippy can have failed to configure the
            printer (and stays in that state until FIRMWARE_RESTART).

    Returns:
        dict: ``status`` (ok/warning/error/info), ``supported``, ``reason``,
        ``docs``, plus the echoed ``path``, ``path_exists``, ``service_state``
        and ``startup_error``.
    """
    supported = platform_name == "Linux"

    if not supported:
        status = "warning"
        reason = gettext(
            "Klipper's host software only runs on Linux, so it cannot run on "
            "this %(platform)s host. The Klipper path below may exist as a "
            "source checkout, but OctoPrint cannot connect to a Klipper "
            "instance running here."
        ) % {"platform": platform_name or gettext("non-Linux")}
    elif not path_exists:
        status = "warning"
        reason = gettext("No Klipper installation found at %(path)s.") % {"path": path}
    elif startup_error:
        status = "error"
        reason = gettext(
            "Klipper's last start attempt failed: %(error)s. Klipper does not "
            "retry by itself — fix the cause, then restart the Klipper service "
            "or run FIRMWARE_RESTART."
        ) % {"error": startup_error}
    elif service_state == "running":
        status = "ok"
        reason = gettext("The Klipper service is running.")
    elif service_state == "stopped":
        status = "warning"
        reason = gettext(
            "Klipper is installed but its service is not running. Start it "
            "before connecting."
        )
    elif service_state == "failed":
        status = "error"
        reason = gettext(
            "The Klipper service is in a failed state. Check the Klipper log "
            "for the reason it could not start."
        )
    else:
        status = "info"
        reason = gettext(
            "Klipper is installed, but the state of its service could not be "
            "determined."
        )

    return dict(
        status=status,
        supported=supported,
        reason=reason,
        docs=KLIPPER_DOCS_URL,
        path=path,
        path_exists=bool(path_exists),
        service_state=service_state,
        startup_error=startup_error,
    )


def check_moonraker(plugin_info):
    """Report the state of the experimental Moonraker Connector.

    Read-only: the wizard never writes the connector's settings. The result is
    always flagged experimental and always carries the warning text.

    Args:
        plugin_info (PluginInfo, optional): the plugin manager's info for
            ``MOONRAKER_CONNECTOR_ID``, or ``None`` when it is not installed.

    Returns:
        dict: ``installed``, ``version``, ``connector``, ``experimental``,
        ``warning`` and ``port``.
    """
    installed = bool(plugin_info)
    version = moonraker_version(plugin_info)
    return dict(
        installed=installed,
        version=version,
        connector=MOONRAKER_CONNECTOR_NAME,
        experimental=True,
        warning=moonraker_warning(version),
        port=MOONRAKER_DEFAULT_PORT,
    )


def _iter_lines(content):
    """Yield (line_no, line) for non-empty, non-comment lines."""
    for line_no, raw in enumerate(content.splitlines(), start=1):
        line = raw
        for marker in ("#", ";"):
            idx = line.find(marker)
            if idx != -1:
                line = line[:idx]
        line = line.rstrip()
        if line.strip():
            yield line_no, line
