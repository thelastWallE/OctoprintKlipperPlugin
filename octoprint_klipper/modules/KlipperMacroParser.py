# -*- coding: utf-8 -*-
"""Parse gcode macros out of Klipper config files.

Klipper config files are INI-like: sections ``[name]`` with ``key: value``
parameters. Macros are defined in ``[gcode_macro NAME]`` sections with a
``gcode:`` parameter holding the macro body (which may span multiple indented
continuation lines). Config files can include other files via
``[include path]`` directives (plain filenames or glob patterns).

This module is pure logic (no OctoPrint dependencies) so it can be unit tested
directly.
"""

from __future__ import absolute_import, division, print_function, unicode_literals

import glob
import os
import re

# Matches the plugin's parameter placeholder syntax used in the macro dialog,
# e.g. {label:Heater, default:extruder, options:extruder|extruder1}. Requires
# one of the known keys so plain Jinja2 expressions ({bed_temp}, {{ ... }}) are
# not mistaken for parameters.
_PARAM_PLACEHOLDER_RE = re.compile(
    r"\{[^{}]*\b(?:label|default|options|unit)\s*:[^{}]*\}"
)

# Matches Klipper's runtime parameters used in macro bodies, e.g.
# {params.LENGTH}, {rawparams.X}, {input.Y}. These are collected via the macro
# dialog and sent as MACRONAME X=value arguments. Only single-brace
# expressions match — {{ params.X }} (double braces) is a plain Jinja2
# expression and is not treated as a parameter.
# NOTE: keep in sync with klipperParamRegex in klipper_param_macro.js.
_KLIPPER_PARAM_RE = re.compile(
    r"(?<!\{)\{[^{}]*\b(?:params|rawparams|input)\.(\w+)[^{}]*\}"
)

# Matches a Klipper runtime parameter that carries a Jinja2 default, e.g.
# {params.X|default(0)} or {% set Z = params.Z|default(50)|float %}. The
# default preselects the dialog field.
_KLIPPER_PARAM_DEFAULT_RE = re.compile(
    r"\b(?:params|rawparams|input)\.(\w+)\s*\|\s*default\(\s*([^()]*?)\s*\)"
)

_INCLUDE_RE = re.compile(r"^\s*\[include\s+(.+?)\s*\]\s*$", re.IGNORECASE)
_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_GCODE_MACRO_RE = re.compile(r"^gcode_macro\s+(.+)$", re.IGNORECASE)
_KEY_VALUE_RE = re.compile(r"^\s*([^:#\s][^:]*?)\s*[:=]\s*(.*)$")


def _strip_comment(line):
    """Remove trailing comments (# or ;) from a config line."""
    for marker in ("#", ";"):
        idx = line.find(marker)
        if idx != -1:
            line = line[:idx]
    return line.rstrip()


def _iter_config_lines(content):
    """Yield (line_no, line) for non-empty, non-comment lines.

    ``line`` keeps leading whitespace so indented continuation lines can be
    distinguished from new sections/keys.
    """
    for line_no, raw in enumerate(content.splitlines(), start=1):
        line = _strip_comment(raw)
        if line.strip():
            yield line_no, line


def _resolve_include(include, base_dir):
    """Resolve an ``[include ...]`` value to a list of absolute file paths.

    Supports plain filenames and glob patterns. Relative paths are resolved
    against ``base_dir`` (the directory of the including file).
    """
    include = include.strip().strip('"').strip("'")
    if not include:
        return []
    if os.path.isabs(include):
        pattern = include
    else:
        pattern = os.path.join(base_dir, include)
    matches = sorted(glob.glob(pattern))
    return [os.path.realpath(m) for m in matches if os.path.isfile(m)]


def find_missing_includes(content, base_dir, _seen=None):
    """Find ``[include ...]`` directives whose target file does not exist.

    Recursively follows includes (with cycle protection), so missing files in
    nested includes are reported too. For a missing include in a nested file,
    the returned ``line``/``startColumn``/``endColumn`` point at the
    ``[include ...]`` directive in the ROOT content that leads to it, and
    ``chain`` lists the files (basenames) from the root to the file containing
    the missing include.

    Args:
        content (str): Config file content.
        base_dir (str): Directory to resolve relative includes against.
        _seen (set, optional): internal set of already-visited files for cycle
            protection.

    Returns:
        list: dicts with ``line``, ``include``, ``startColumn``, ``endColumn``
        (1-based) and ``chain`` for each missing include.
    """
    errors = []
    seen = _seen if _seen is not None else set()

    for line_no, raw in enumerate(content.splitlines(), start=1):
        line = _strip_comment(raw)
        m = _INCLUDE_RE.match(line)
        if not m:
            continue
        include = m.group(1).strip().strip('"').strip("'")
        if not include:
            continue
        resolved = _resolve_include(include, base_dir)
        if not resolved:
            start, end = m.span(1)
            errors.append(
                dict(
                    line=line_no,
                    include=include,
                    startColumn=start + 1,
                    endColumn=end + 1,
                    chain=[],
                )
            )
            continue
        # Recurse into each resolved file to catch missing includes deeper in
        # the include tree.
        for resolved_path in resolved:
            real = os.path.realpath(resolved_path)
            if real in seen:
                continue
            seen.add(real)
            nested_content = _read_file(real)
            nested_dir = os.path.dirname(real)
            for err in find_missing_includes(nested_content, nested_dir, seen):
                # Attribute the nested missing include to this include line in
                # the root content.
                start, end = m.span(1)
                errors.append(
                    dict(
                        line=line_no,
                        include=err["include"],
                        startColumn=start + 1,
                        endColumn=end + 1,
                        chain=[os.path.basename(real)] + err["chain"],
                    )
                )
    return errors


def _read_file(path):
    """Read a config file as text, tolerating encoding issues."""
    for encoding in ("utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=encoding) as f:
                return f.read()
        except (IOError, UnicodeDecodeError):
            continue
    return ""


# Public alias: other modules (e.g. SetupWizard) read config files the same way.
read_config_file = _read_file


def _clean_default(value):
    """Strip the surrounding quotes from a Jinja2 default value."""
    value = (value or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _param_type(filters, default):
    """Guess the input type from the Jinja2 filters and the default value.

    ``|float``/``|round`` accept decimals, ``|int`` only whole numbers, and a
    numeric default (even without a filter) wants a number field. Everything
    else stays free text, because Klipper params are strings and a macro may
    accept words.
    """
    filters = filters or ""
    if re.search(r"\b(?:float|round)\b", filters):
        return "number"
    if re.search(r"\bint\b", filters):
        return "integer"
    value = _clean_default(default) if default is not None else ""
    if re.fullmatch(r"[-+]?\d+", value):
        return "number"
    if re.fullmatch(r"[-+]?(?:\d+\.\d*|\.\d+)", value):
        return "number"
    return "text"


def _klipper_param_types(gcode, names):
    """Map each collected Klipper param to its dialog input type.

    Looks at the filter chain that follows ``params.NAME|`` and at the default
    from ``params.NAME|default(...)``.
    """
    types = {}
    for name in names:
        chain_re = re.compile(
            r"\b(?:params|rawparams|input)\." + re.escape(name) + r"\s*\|([^}%]*)"
        )
        match = chain_re.search(gcode or "")
        filters = match.group(1) if match else ""
        default = None
        default_match = re.search(
            r"\b(?:params|rawparams|input)\."
            + re.escape(name)
            + r"\s*\|\s*default\(\s*([^()]*?)\s*\)",
            gcode or "",
        )
        if default_match:
            default = default_match.group(1)
        types[name] = _param_type(filters, default)
    return types


def _parse_param_placeholders(gcode):
    """Extract the plugin's ``{label:..., default:...}`` placeholders in order.

    Returns a list of dicts with ``label``/``default``/``unit``, ``options``
    (a list) and ``raw`` (the placeholder as written), so the frontend can
    build the dialog from this instead of re-scanning every ``{...}`` in the
    body — which turned Jinja2 expressions like ``{% set X = ... %}`` into
    bogus input rows.
    """
    placeholders = []
    for raw in _PARAM_PLACEHOLDER_RE.findall(gcode or ""):
        fields = {"raw": raw}
        for part in raw.strip()[1:-1].split(","):
            if ":" not in part:
                continue
            key, _sep, value = part.partition(":")
            key = key.strip().lower()
            value = value.strip()
            if key == "options":
                fields["options"] = [o.strip() for o in value.split("|") if o.strip()]
            elif key in ("label", "default", "unit"):
                fields[key] = value
        placeholders.append(fields)
    return placeholders


def _parse_macro_section(lines, section_name, source_file):
    """Extract a macro dict from a ``[gcode_macro NAME]`` section's lines."""
    name = section_name.strip()
    gcode_lines = []
    description = ""
    in_gcode = False
    for _line_no, line in lines:
        if in_gcode:
            # Continuation lines are indented; a non-indented line ends the
            # body (e.g. a following "description:" key or new section).
            if line.startswith((" ", "\t")):
                gcode_lines.append(line.strip())
                continue
            in_gcode = False
        m = _KEY_VALUE_RE.match(line)
        if m:
            key = m.group(1).strip().lower()
            value = m.group(2).strip()
            if key == "gcode":
                in_gcode = True
                if value:
                    gcode_lines.append(value)
            elif key == "description" and not description:
                description = value
    gcode = "\n".join(gcode_lines)
    placeholders = _parse_param_placeholders(gcode)
    klipper_names = list(dict.fromkeys(_KLIPPER_PARAM_RE.findall(gcode)))
    param_defaults = {}
    for param_name, default in _KLIPPER_PARAM_DEFAULT_RE.findall(gcode):
        # Only real single-brace params get a default; {{ params.X|default() }}
        # is a plain Jinja2 expression and not part of the dialog. First
        # occurrence wins, matching the order the dialog shows them.
        if param_name in klipper_names:
            param_defaults.setdefault(param_name, _clean_default(default))
    return dict(
        name=name,
        gcode=gcode,
        description=description,
        has_params=bool(placeholders or klipper_names),
        # Klipper runtime parameter names ({params.X}, {rawparams.X},
        # {input.X}), deduplicated in order of appearance. The frontend builds
        # its parameter dialog from these instead of re-deriving them with a
        # second, drifted regex.
        klipper_params=klipper_names,
        # Defaults from {params.X|default(...)}, used to preselect the fields.
        klipper_param_defaults=param_defaults,
        # Input type per param ("number"/"integer"/"text") for the dialog.
        klipper_param_types=_klipper_param_types(gcode, klipper_names),
        # Plugin placeholders ({label:..., default:..., options:...}).
        param_placeholders=placeholders,
        source=source_file,
    )


def iter_config_tree(baseconfig_path):
    """Walk a Klipper config tree, yielding every file reachable from the base.

    Starts at ``baseconfig_path`` (printer.cfg) and follows ``[include ...]``
    directives depth-first, with cycle protection. Includes are resolved
    relative to the directory of the file that contains the directive
    (matching Klipper), and wildcards are supported.

    Args:
        baseconfig_path (str): absolute path to the base config (printer.cfg).

    Yields:
        tuple: ``(realpath, content)`` for the base config and each included
        file, in file/definition order. Yields nothing when the base config
        does not exist.
    """
    if not baseconfig_path or not os.path.isfile(baseconfig_path):
        return

    seen = set()

    def _walk(path):
        real = os.path.realpath(path)
        if real in seen:
            return
        seen.add(real)
        content = _read_file(real)
        yield real, content
        file_dir = os.path.dirname(real)
        for _line_no, line in _iter_config_lines(content):
            inc = _INCLUDE_RE.match(line)
            if not inc:
                continue
            for inc_path in _resolve_include(inc.group(1), file_dir):
                yield from _walk(inc_path)

    yield from _walk(baseconfig_path)


def iter_section_names(baseconfig_path):
    """Yield every config section name in include-expanded order.

    ``[include ...]`` directives are followed by :func:`iter_config_tree`, so
    sections defined in included files are yielded too. ``[include ...]``
    directives themselves are not returned as sections.

    Args:
        baseconfig_path (str): absolute path to the base config (printer.cfg).

    Yields:
        str: section name without the surrounding brackets, e.g.
        ``"extruder"`` or ``"heater_generic chamber"``.
    """
    for _path, content in iter_config_tree(baseconfig_path):
        for _line_no, line in _iter_config_lines(content):
            if _INCLUDE_RE.match(line):
                continue
            match = _SECTION_RE.match(line)
            if match:
                name = match.group(1).strip()
                if name:
                    yield name


def parse_macros(baseconfig_path):
    """Parse all gcode macros from a Klipper config tree.

    Reads ``baseconfig_path`` and follows ``[include ...]`` directives
    (recursively, with cycle protection). Includes are resolved relative to
    the directory of the file that contains the directive (matching Klipper).
    Returns a list of macro dicts with keys: ``name``, ``gcode``,
    ``has_params``, ``klipper_params``, ``source``.

    Args:
        baseconfig_path (str): absolute path to the base config (printer.cfg).

    Returns:
        list: macro dicts in file/definition order.
    """
    if not baseconfig_path or not os.path.isfile(baseconfig_path):
        return []

    seen_files = set()
    macros = []

    # NOTE: this walk is deliberately NOT iter_config_tree(). Macros must be
    # collected in *inline* order — an [include] is expanded at the exact point
    # it appears, so a macro defined in an included file can precede one defined
    # later in the including file. iter_config_tree() yields whole files
    # depth-first, which is what the setup wizard needs but would reorder macros.
    def _walk(path):
        real = os.path.realpath(path)
        if real in seen_files:
            return
        seen_files.add(real)
        content = _read_file(real)
        lines = list(_iter_config_lines(content))
        file_dir = os.path.dirname(real)
        current_section = None
        section_lines = []

        def _flush_section():
            if current_section:
                m = _GCODE_MACRO_RE.match(current_section)
                if m:
                    macros.append(_parse_macro_section(section_lines, m.group(1), real))

        for _line_no, line in lines:
            inc = _INCLUDE_RE.match(line)
            if inc:
                _flush_section()
                current_section = None
                section_lines = []
                for inc_path in _resolve_include(inc.group(1), file_dir):
                    _walk(inc_path)
                continue
            sec = _SECTION_RE.match(line)
            if sec:
                _flush_section()
                current_section = sec.group(1)
                section_lines = []
                continue
            if current_section:
                section_lines.append((_line_no, line))
        _flush_section()

    _walk(baseconfig_path)
    return macros
