2026-12-20: host version log messages in the OctoKlipper Messages log now use the translated "Installed Host Version:" and "Available Host Version:" labels, replacing the raw version and "Firmware version:" lines
2026-12-20: errors from klippy.log such as "mcu 'mcu': Unable to open serial port" are now written to the OctoKlipper Messages log, so the actual cause is shown alongside OctoPrint's generic "Printer is not ready" message; the existing Klippy Log tail is reused and duplicate/stats lines are ignored
2026-12-20: the System menu's "Restart Klipper" command now runs the configured service restart command and prompts for the sudo password when one is required (#85)
2026-12-14: the OctoKlipper tab's Host and Firmware restart buttons also work when Klipper is in an error state (e.g. after "mcu 'mcu': Unable to connect"): OctoPrint's command API refuses to send anything while the printer is not operational, so the configured restart commands now go through OctoKlipper's own API and the active connector — and the Service restart no longer needs a connection
2026-12-13: the connection panel has OctoPrint's "Set as default connection settings" option again, so the chosen connector (e.g. Moonraker) and its parameters survive a browser restart instead of falling back to the serial default
2026-12-13: the Moonraker Connector notice is decided when the page is rendered instead of from the startup snapshot, so a connector installed while OctoKlipper is running still gets it (and a removed one loses it)
2026-12-13: the Setup Wizard's "Connect & verify" step carries its own "Connection method" selector (pre-set to the connector OctoKlipper reports), so the wizard no longer depends on the connection panel being set up first; it accepts any reply from Klipper — an error reply included — instead of waiting for the serial "Unable to open config file" text, and re-reads its state after connecting so the check describes the connection that is actually up
2026-12-13: the Setup Wizard's Klipper host check reports Klipper's last start failure from klippy.log (e.g. "mcu 'mcu': Unable to connect") instead of a green "The Klipper service is running" — Klippy stays in that error state, and connectors only report "Klipper experienced an error during startup", until the cause is fixed and the service restarted or FIRMWARE_RESTART is run
2026-12-13: error lines from connector logs are logged and shown without the leading space ("Klipper experienced an error during startup" instead of " Klipper experienced an error during startup")
2026-12-12: the Setup Wizard's "Connect & verify" also succeeds over the Moonraker Connector — it accepts any logged printer response instead of waiting for the serial-only config-file error
2026-12-12: on a Moonraker setup the Setup Wizard marks the serial-port and error-handling steps as skipped instead of reporting a missing virtual serial port and offering serial-only fixes
2026-12-12: a Moonraker setup no longer gets a dead Klipper serial port added to OctoPrint's port list at startup
2026-12-11: PID Tuning lists the heaters and extruders found in printer.cfg (including its includes) in a drop-down, so the HEATER= name no longer has to be typed; manual entry is still available when none are detected
v0.5.1
2026-12-11: the default macros now include a "Home" button that homes the printer with G28
2026-12-11: saving the Klipper service file works on Python 3.15 — the removed glob.glob1() call is replaced with a directory listing, so archiving the previous service file no longer fails (and the oldest backup is now the one deleted)
2026-12-11: every missing section in the Setup Wizard's "Required sections" step links to its own Klipper Config_Reference anchor (e.g. [virtual_sdcard] opens .../Config_Reference.html#virtual_sdcard), and the step links the reference as a whole
2026-12-11: the PayPal donation link is removed from the settings and backups dialogs
v0.5.0
2026-12-10: the "reload config after SAVE_CONFIG" prompt also appears over the Moonraker Connector now (the sent command is read from the connector's log, because OctoPrint only runs its gcode-sent hook on the serial connection)
2026-12-10: the Setup Wizard's Moonraker step shows which Moonraker OctoKlipper talks to (host:port, live while connected, plus whether an API key is set)
2026-12-10: OctoKlipper now works with the OctoPrint Moonraker Connector: printer responses are read from the connector's log, so macro responses, probe and SAVE_CONFIG messages, PID tuning and log analysis keep working over Moonraker
2026-12-10: the Moonraker Connector note states that OctoKlipper is supported with it (instead of "cannot be used together") and that the connector is still under development; connector problems belong in the connector's issue tracker
2026-12-09: OctoKlipper now defaults to Klipper's own config directory (~/printer_data/config, base config .../printer.cfg), so a fresh install points at the files Klipper actually reads
2026-12-09: the Moonraker Connector warning appears on every page load again (it stayed away after the first display, because the shown state was remembered in the browser), while still only showing once per load
2026-12-09: the OctoKlipper log shows the macro with the values you entered, e.g. "19:39:03 Execute Macro: M600 X=0 Y=0 Z=50", so the tab and "Copy all" record what was actually run (the copied log also no longer has a "null:" prefix)
2026-12-07: the config editor shows which directory it is browsing (absolute path, plus the current subfolder)
2026-12-07: macro parameter dialogs only ask for the parameters a macro really uses — Jinja2 expressions and value references no longer turn into empty extra fields (M600 now shows 3 fields instead of 9)
2026-12-07: macro parameter fields are pre-filled with the defaults from printer.cfg and limited to the right type: decimals for float parameters, whole numbers for int, text otherwise
2026-12-07: macros that ask for parameters are marked with a sliders icon on their buttons, and the tooltip lists the parameters with their defaults
2026-12-07: OctoKlipper now finds Klipper's own config directory (KIAUH's ~/printer_data/config, also when Klipper was installed by another user) — the Setup Wizard offers "Use detected config directory" and switches automatically when the configured printer.cfg is missing, so uploads no longer end up where Klipper never looks ("Unable to open config file")
2026-12-07: uploading config files works repeatedly again (after the first upload of a session every further upload did nothing until a page reload)
2026-12-07: the Klipper serial port is stored as an absolute path (OctoPrint cannot resolve "~"), existing settings are converted on startup and the Setup Wizard offers "Use absolute path"
2026-12-07: the Setup Wizard no longer reports klippy.serial as missing while Klipper is stopped — the link to the running pty is a warning with its target, and ports of a KIAUH install in another user's home are offered via "Use detected port"
2026-12-07: the Moonraker Connector warning in the Setup Wizard and the startup notice name the installed version and link to the connector's documentation; the notice now really appears in the web UI, on any page
2026-12-03: OctoKlipper reads the printer's responses over any connector, so the Setup Wizard's "Connect & verify" step works there too
2026-11-28: editor highlighting: gcode bodies in gcode: blocks follow gcode rules, section names are only coloured inside their brackets, and values such as "sensor_type: ATC Semitec 104GT-2" stay one value
2026-11-28: the Setup Wizard now detects an installed Moonraker Connector reliably (it was always reported as not installed)

v0.5rc2
2026-11-01: the Setup Wizard offers a one-click "Use detected port" for the Klipper serial port, and a leftover /tmp/printer is switched to the modern port automatically; fixes applied by the wizard are visible in all open browser tabs at once
2026-11-01: the settings gear of the "Macros" and "Klipper Macros" sidebar panels sits in the panel heading instead of taking a row in the panel
2026-10-26: the Klipper sidebar panel is translated (German, Spanish, French)

v0.5rc1
2026-10-25: OctoKlipper has its own, wider settings dialog again, so the macro tables fit without horizontal scrolling; the OctoPrint plugin pane only holds a launcher, and the gear shortcuts open the matching tab
2026-10-25: the macro tables in the settings are easier to read — per-field labels instead of a header row, one cell for tab/sidebar/actions, marked read-only fields, wider name and group columns
2026-10-25: parsed macros show their gcode in the settings (read-only and syntax-highlighted) next to name, source and a parameters marker
2026-10-25: gear shortcuts on the macro panels open the matching OctoKlipper settings tab
2026-10-25: the config upload progress bar only shows while uploading and actually fills
2026-10-25: the "Klipper Documentation" link moved into the editor footer and is easier to spot
2026-10-25: editor highlighting fixes for MCU pins (P0.2), gcode parameter letters (X/Y/Z) and values containing spaces
2026-10-25: the path checks in the Basic tab show their result next to the button
2026-10-25: the settings template no longer breaks the settings dialog, the Log Filters dialog opens again, and spacing/help-text glitches are fixed
2026-10-17: the Setup Wizard checks the Klipper service state and offers "Connect & send status", which connects and verifies the connection automatically; on non-Linux hosts it warns that Klipper cannot run there
2026-10-17: the Setup Wizard's "Set to cancel" action works on OctoPrint 1.11
2026-10-16: new Setup Wizard (Settings > OctoKlipper > Basic) that checks the Klipper install, config directory, printer.cfg and its includes, serial port and error handling, and offers one-click fixes
2026-10-16: the Klipper virtual serial port is registered correctly on OctoPrint 2.0 again
2026-10-16: with "Replace Connection Panel" enabled, the connection panel now shows the parameters of non-serial connectors (e.g. Moonraker host/port/API key), so connecting works
2026-10-16: a Klipper path using ~ or environment variables is no longer reported as missing
2026-10-16: the Setup Wizard detects the Moonraker Connector (experimental warning, never auto-selected)
2026-10-07: the editor keeps file paths and [include] targets as one token and knows more Klipper sections
2026-10-07: direct links to the Klipper documentation in the editor and in the Save Variables dialog
2026-10-07: new "Create file..." button in the config editor (its dialog button was dead before); saving or checking an empty config no longer fails
2026-10-07: new "Save Variables" dialog (Klipper tab > Tools) showing the current values, which macros use them, and allowing updates; long names wrap instead of being cut off
2026-10-06: the Backups dialog wraps long names, lists the live configs separately and only lists files
2026-10-06: "Check path" buttons with a resolved-path hint for the config directory and the base config
2026-10-06: the macro parameter dialog no longer crashes when a parameter has no default
2026-10-06: hardened the config path checks so a manipulated request cannot read files outside the config directory
2026-10-06: "Parse macros from printer.cfg" is honoured, and the config files are only read when it is enabled
2026-10-06: the "Klipper Macros" sidebar panel can be shown independently of the "Macros" panel
2026-10-06: many previously hardcoded texts are translatable; Spanish and French are complete
2026-09-30: macro groups can be created, renamed, reordered and deleted, are sorted alphabetically by default and are collapsible; the collapse state is remembered
2026-09-30: long macro names are truncated with an ellipsis, the macro description shows as tooltip, and parsed macros show their source file
2026-09-27: macros with parameters open a dialog and are sent as MACRO X=value; macro buttons work without a connected printer (with a hint instead of silence)
2026-09-27: new "Klipper Macros" settings tab and sidebar panel with per-macro group and visibility settings that survive a reload
2026-09-26: new "Macros" sidebar panel right below the connection panel, optionally collapsed by default
2026-09-26: the editor autocompletes [include] paths, marks missing includes and re-reads the macros after saving
2026-09-25: macros from printer.cfg are shown as buttons; collapsible macro groups and a collapsible connection panel -closes #70 #93 #91

2021-05-06: work on the config highlighter
2021-05-04: highlighter work for the ACE and the AD597 sensor
2021-05-04: shortStatus styling on the sidebar
2021-04-26: validate XYZ offset values; more highlighting work -closes #48
2021-04-15: add a Z-endstop probe button
2021-04-14: fix config lines that use "="
2021-04-13: more syntax highlighting
2021-04-12: improve syntax highlighting
2021-04-11: CSS fixes and editor zooming
2021-04-07: add a "check parsing" checkbox and rework the debug messages
2021-04-01: work on the offset dialog
