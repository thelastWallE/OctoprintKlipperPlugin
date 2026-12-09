# OctoKlipper 0.5.0

This release adds **printer.cfg macros with groups**, a **Setup Wizard** that
checks your setup and fixes what it safely can, **Save Variables**, new editor
tooling, and OctoKlipper's own dedicated settings dialog.

## ✨ New

- **Parsed printer.cfg macros** — gcode macros are parsed out of `printer.cfg` and its `[include]`d files (recursively, with cycle protection) and shown as clickable buttons.
- **Macro groups** — create, rename, reorder and delete groups; control display order (empty = alphabetical); groups are collapsible and the state is remembered across reloads.
- **Dedicated macro panels** — "Macros" and "Klipper Macros" sidebar panels below the connection panel, plus a "Klipper Macros" settings tab to assign each macro to a group and choose where it is shown. Each panel can be shown or hidden independently.
- **Macro runtime parameters** — macros using `{params.X}`, `{rawparams.X}` or `{input.X}` open a parameter dialog and are sent as `MACRONAME X=value` arguments. Macro buttons also work while disconnected (the command is logged and a hint is shown).
- **Setup Wizard** — a step-by-step diagnostic dialog (**Settings → OctoKlipper → Basic → Run Setup Wizard**) that checks the Klipper install path and service, the config tree and required sections, the virtual serial port, and OctoPrint's error-handling setting, with one-click fixes where safe. It never rewrites your `printer.cfg`. See [docs/setup-wizard.md](docs/setup-wizard.md).
  - **Service check** — the Klipper host step reads the service state with `systemctl is-active` (no privileges needed), deriving the unit name from the configured restart command, so a stopped or failed Klipper is obvious.
  - **Connect & send status** — one click connects (if needed) and sends `status`, watching the terminal for the expected "Unable to open config file" reply instead of just telling you to do it.
  - **Use detected port** — when the configured port is unusable but Klipper's virtual serial port was found elsewhere, the step switches to it **and** swaps that path into OctoPrint's additional serial ports, replacing the stale entry instead of adding a second one. Only paths from the server's own candidate list that actually exist are accepted.
  - **No more dead `/tmp/printer`** — modern Klipper installs never create `/tmp/printer`; a port still set to that legacy default (or left empty) is upgraded to `~/printer_data/comms/klippy.serial` once that file exists, and the switch is logged. A port you picked is left alone.
  - **Fixes show up immediately** — wizard fixes are saved forcibly and announced through OctoPrint's settings-updated event, so every open client reloads its settings tree; previously OctoPrint's own settings kept showing the pre-fix value and a later save could write it back.
- **Save Variables** — a dialog (**Klipper tab → Tools**) that reads the `[save_variables]` file, shows the current values, highlights which parsed macros use each variable, and updates values via `SAVE_VARIABLE` gcode.
- **Create file** — a **Create file…** button in the config editor creates an empty config file in the open folder; a missing extension gets `.cfg` appended.
- **Config path checks** — **Check path** buttons and resolved-path hints for the **Klipper Config Directory** and **Klipper Base Config Filename** settings.
- **Klipper documentation links** — a **Klipper Documentation** link in the config editor (`Config_Reference`) and `save_variables` / `SAVE_VARIABLE` links in the Save Variables dialog.
- **Editor integration** — `[include ...]` path autocomplete, squiggle markers under missing include targets, and macros re-parsed after saving in the editor.
- **Full Klipper language support** — the Monaco language definition now covers the full set of Klipper config sections from `Config_Reference` (eddy current probes, smart effector, fans, LEDs, TMC drivers, load cells, thermal adjustment, axis twist compensation, accelerometer chips, displays, carriage, angle, and more).

## 🎨 UI improvements

- **Own settings dialog** — OctoKlipper's settings moved into a larger dialog of their own, opened from the wrench on the Klipper tab, the gear on a macro panel, or the button in OctoPrint's settings; OctoPrint's plugin pane now only holds a launcher button.
- **Clearer macro tables** — every field is labelled on the item itself (Name, Group, Source, Params) instead of a header row, read-only values are visibly marked, the Tab/Sidebar/action columns are merged into one cell, and each parsed macro shows its command with syntax highlighting.
- **Macro button polish** — improved styling/colors, bordered group containers, and a grid layout for the parsed macro buttons; long names are truncated with an ellipsis and descriptions show as tooltips.
- **Wider Group column** — the macro Group column in the settings table is now wider and dynamic.
- **Group backgrounds** — macro groups get a subtle background to separate them visually.
- **Save Variables table** — long variable names and "Used by" macro lists wrap instead of being cut off.
- **Gear shortcuts** — small gears on the "Macros" and "Klipper Macros" panels open the matching settings tab directly, and are only shown to users allowed to change settings.
- **Gear in the panel heading** — the gear of both sidebar panels now sits in the panel heading next to the title instead of taking a row in the panel body, and its click no longer toggles the panel's collapse.

## 🐛 Fixes

- **Empty config files** — saving or checking an empty file returned HTTP 500 because the client sent `[]` instead of an empty string; empty content is kept as text and list/`None` payloads are coerced backend-side.
- **Create file dialog** — the submit button was dead because the dialog element was missing from the view model's `elements` list.
- **Macro parameter dialog** — crashed when a placeholder had no `default:`; every parameter now always gets a `value` observable.
- **Setup Wizard path check** — a Klipper path using `~` or an environment variable was reported as missing because the raw setting was checked with `isdir()`; the path is now expanded first.
- **Moonraker detection** — the wizard looked the connector plugin up by its connector name (`moonraker`) instead of its plugin identifier (`moonraker_connector`), so an installed Moonraker Connector was always reported as not installed.
- **Backups list** — directories returned by the recursive glob are excluded, long backup names wrap instead of being cut off, and the live `current/` duplicates are shown in a dedicated **Current Configs** section.
- **Config upload progress** — the progress bar is hidden while nothing is uploading and now actually fills.
- **Log filter dialog** — no longer relies on the unreliable `fade` transition, so it opens instead of staying invisible.
- **Stray markup in the settings** — two stray closing divs broke the settings tab markup, pushing other plugins' panes to the bottom of the dialog; the plugin's auxiliary dialogs are also no longer bound twice.
- **Editor values are one string** — the key is highlighted, then everything after it up to an optional trailing comment is a single value token, so free-text values such as `sensor_type: ATC Semitec 104GT-2` are no longer split into keyword/number fragments and MCU alias lists (`EXP1_1=PB5, EXP1_3=PA9, …`) read as one value instead of a run of config keys. Keys are only recognised at the start of a line, so a `Hello:` inside a macro body is no longer taken for an option. Macro bodies keep their gcode highlighting.
- **Section names only inside a header** — known Klipper section names are highlighted only between `[` and `]`, so `printer` in `{% if printer.toolhead … %}` is no longer coloured like a section, a name that merely prefixes a longer one (`[extruder1]`) is no longer partly coloured, and `%}` now closes a jinja expression just like `}}`.
- **Macro bodies are gcode** — the indented body of a `gcode:` value (and of `press_gcode:`, `runout_gcode:` …) is highlighted with the same rules as the macro preview, ending at the first dedented line: `SAVE_GCODE_STATE NAME=M600_state` keeps `NAME=M600_state` together instead of splitting off `M600_`, `G1 E-.2 F2700` colours the parameter letters apart from the numbers, `P1000` is a parameter rather than a pin, `{z}` / `{params.X}` / `{% if %}` are highlighted as expressions, and comments keep their colour.

## 🔧 Compatibility & platform fixes

OctoPrint 2.0 moved connector and serial settings, so these fixes make the new
features work there while 1.11.x behaves as before:

- **Klipper serial port on OctoPrint 2.0** — OctoPrint 2.0 moved the serial settings to `plugins.serial_connector.*` and silently drops writes to the legacy `serial.*` paths, so the virtual serial port is now written to the correct path for the running version. Without this, the Klipper port never appeared in OctoPrint's port list on 2.0.
- **Connector options in the connection panel** — with "Replace Connection Panel" enabled, OctoPrint 2.0 could no longer render connector options because the plugin replaced the core template. OctoKlipper's panel now renders the `#connection_options_<connector>` / `data-connection-parameter` block itself, and the serial connector's own port and baudrate dropdowns are rendered too.
- **Setup Wizard error handling on 1.11** — OctoPrint 1.11 has no `serial.errorHandling` setting, so the wizard now translates between the 2.0 enum and the 1.11 `disconnectOnErrors` / `ignoreErrorsFromFirmware` booleans in both directions.
- **Non-Linux hosts** — the Setup Wizard's Klipper service check no longer reports a healthy install on platforms where Klipper's host software cannot run; it warns instead.
- **Moonraker Connector (experimental)** — the Setup Wizard detects it read-only and clearly labels it as experimental: version 0.1.0, no published release, requires OctoPrint 2.0, and OctoKlipper's serial-oriented features are unverified against it. It is never auto-selected, and the `status` verification step is skipped for it.

## 🌍 Translations

- **Spanish and French are now fully translated** — the plugin is completely available in both languages.
- **German is complete again** — every string added since the last release is now translated as well.
- **Gettext catalog refreshed** — the template now carries 397 strings (was 311, with 113 in-use strings missing and 24 dead ones); the previously hardcoded macro button styles, restart types, log filter tooltips, editor dialog title, probes table headers and Refresh file list tooltip are now translatable. `babel.cfg` was fixed for Jinja2 3.x.
- **Sidebar panel translated again** — `klipper_sidebar.jinja2` uses OctoPrint's `{% try %}` tag, which plain Jinja2 cannot parse, so Babel silently extracted nothing from the file; strings such as **Open Editor**, **Connect**, **Printer Profile**, **Connection Type** and **Go to OctoKlipper Tab** were missing from every catalogue. `babel.cfg` now loads `octoprint.util.jinja.ExceptionHandlerExtension`.

## 🛠 Under the hood

- **Shared `[include]` walker** — the `[include]`-walking logic was extracted into `KlipperMacroParser.iter*config_tree`, so the editor's include check and the Setup Wizard traverse `printer.cfg` and its includes without duplicating it. Macro parsing keeps its own inline walk, because macros must be collected in inline order. The parse route only walks the tree when "Parse macros from printer.cfg" is enabled.
- **Hardened API inputs** — `/checkConfig` include resolution is clamped to the configured config directory (a crafted `CurrentFile` can no longer point it elsewhere), and `/config/saveParsedMacros` payloads are shape- and size-validated.
- **Parameter names from the backend** — the frontend no longer carries its own copy of the Klipper runtime-parameter regex; the backend supplies `klipper_params`, so the two cannot drift apart.

## 📝 Notes

- Compatible with OctoPrint 1.11.x and OctoPrint 2.0 (verified against 2.0.0rc6).
- Python 3.10+.
- Ships translations for German, Spanish and French.
- The connection-panel and serial-port fixes are OctoPrint 2.0 only; 1.11 has no `connection_options` templates, so its panel is unchanged.
- The Setup Wizard's port upgrade only touches the legacy default or an empty port; any other port you configured is left untouched.
- A freshly installed plugin is only loaded when OctoPrint starts, so the wizard can only detect the Moonraker Connector after a restart.
- Covers every change made after the `0.4` tag.
