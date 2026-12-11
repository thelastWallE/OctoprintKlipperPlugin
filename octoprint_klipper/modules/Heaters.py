# -*- coding: utf-8 -*-
"""Detect the heaters Klipper's ``PID_CALIBRATE`` command can target.

Klipper addresses heaters by name, which is not always the section name:

* ``[extruder]``, ``[extruder1]``, ... -> ``HEATER=extruder``, ``extruder1``
* ``[heater_bed]`` -> ``HEATER=heater_bed``
* ``[heater_generic chamber]`` -> ``HEATER=chamber``

Heaters are scraped from the whole config tree (the base config and every file
it includes), matching what Klipper itself loads. This module is pure logic (no
OctoPrint dependencies) so it can be unit tested directly.
"""

from __future__ import absolute_import, division, print_function, unicode_literals

import re

from octoprint_klipper.modules.KlipperMacroParser import iter_section_names

_EXTRUDER_RE = re.compile(r"^extruder(\d*)$", re.IGNORECASE)
_HEATER_GENERIC_RE = re.compile(r"^heater_generic\s+(.+)$", re.IGNORECASE)


def _parse_section(section):
    """Return ``(heater_name, kind)`` for a PID heater section.

    ``kind`` is ``"extruder"``, ``"bed"`` or ``"generic"``. Returns ``None``
    for sections that are not PID-tunable heaters (sensors, extruder steppers,
    ``heater_generic`` without a name, ...).
    """
    name = section.strip()
    lower = name.lower()

    if _EXTRUDER_RE.match(lower):
        return lower, "extruder"

    if lower == "heater_bed":
        return "heater_bed", "bed"

    match = _HEATER_GENERIC_RE.match(name)
    if match:
        heater_name = match.group(1).strip()
        if heater_name:
            return heater_name, "generic"

    return None


def list_heaters(baseconfig_path):
    """List the heaters ``PID_CALIBRATE`` can target in a config tree.

    Follows ``[include ...]`` directives recursively (see
    :func:`KlipperMacroParser.iter_config_tree`), so heaters defined in included
    files are found too.

    Args:
        baseconfig_path (str): absolute path to the base config (printer.cfg).

    Returns:
        list: dicts with ``name`` (the value to pass as ``HEATER=``) and
        ``kind`` (``"extruder"``, ``"bed"`` or ``"generic"``), in config
        order. The first definition of a name wins.
    """
    heaters = []
    seen = set()

    for section in iter_section_names(baseconfig_path):
        parsed = _parse_section(section)
        if not parsed:
            continue
        name, kind = parsed
        if name in seen:
            continue
        seen.add(name)
        heaters.append(dict(name=name, kind=kind))

    return heaters
