# OctoKlipper 0.5.0

Everything since **0.4** in one release: macros parsed from your config, a Setup
Wizard that actually checks your setup — and can fix the most common reasons a
Klipper connection never appears — new editor tools, and OctoKlipper's own
dedicated settings dialog. KIAUH installations are recognised out of the box.

## 🧩 Macros

- **Macros from printer.cfg** — your gcode macros (including `[include]`d files) appear as buttons on the Klipper tab and in a sidebar panel.
- **Groups** — create, rename, reorder and collapse groups; choose per macro whether it shows on the tab, the sidebar or both.
- **Parameters** — macros with runtime parameters ask for them in a dialog before running. The fields are pre-filled with the defaults from your config and limited to the matching type: float parameters accept decimals, `|int` parameters whole numbers, everything else stays text. Macros that ask for parameters carry a small sliders icon on their button, and the tooltip lists the parameters with their defaults.
- **Logged with its values** — the OctoKlipper log records the invocation including the values you entered, e.g. `19:39:03 Execute Macro: M600 X=0 Y=0 Z=50`, so you can see afterwards what was sent.

## ⚙️ Settings

- **Own settings dialog** — OctoKlipper's settings moved into a larger dialog of their own, opened from the wrench on the Klipper tab, the gear on a macro panel, or the button in OctoPrint's settings.
- **Clearer macro tabs** — every field is labelled on the item itself, read-only values are visibly marked, and each parsed macro shows its command with syntax highlighting.

## 🧭 Setup Wizard

A step-by-step check that tells you what is already right, what is wrong, and
fixes what it safely can — it never rewrites your `printer.cfg`.

- Checks the config tree (includes and required sections), the Klipper host and service, the serial port and OctoPrint's error handling.
- Connects and verifies with a single click, and explains the messages Klipper sends back.
- **Use detected port** — when the configured port is not usable but Klipper's virtual serial port was found, the step offers this action instead of the old "Add port". It switches the configured port to `~/printer_data/comms/klippy.serial` **and** swaps that path into OctoPrint's additional serial ports, replacing the old entry instead of adding a second one, so no dead path is left behind. Only paths from the server's own candidate list are accepted, so the action cannot point OctoPrint at an arbitrary file. Ports from other users' homes are found too, because KIAUH installs Klipper under the home of the user that ran it — which is not necessarily the user OctoPrint runs as.
- **The port is a symlink, not a missing file** — Klipper writes `klippy.serial` as a link to a pty (`/dev/pts/0`) that only exists while Klipper runs. A dangling link is now a warning — "only exists while Klipper is running", with the link target shown — instead of a problem.
- **The port must be an absolute path** — OctoPrint does not expand `~` or environment variables in a serial port, so `~/printer_data/comms/klippy.serial` never appeared in its port list. The default is now an absolute path, a stored `~` path is converted automatically on startup, and the step offers **Use absolute path** for it.
- **No more dead `/tmp/printer`** — modern Klipper installs (the `~/printer_data` layout) never create `/tmp/printer`; the virtual port is `~/printer_data/comms/klippy.serial`. OctoKlipper now upgrades a configured port that is still the legacy default as soon as that file exists. An empty setting is upgraded as well; a port you picked is left alone. The switch is logged as `Switched the klipper serial port from /tmp/printer to /home/pi/printer_data/comms/klippy.serial.`
- **Use detected config directory** — Klipper (KIAUH) reads `printer.cfg` from `~/printer_data/config`, which is now also OctoKlipper's default (older versions used `~/klipper_configs`). Configs uploaded through those landed where Klipper never looks, leaving it halted with "Unable to open config file". The Config directory step offers this action for an existing setup, which switches the directory and its `printer.cfg`; on startup OctoKlipper switches automatically when the configured base config is missing. A working setup is never touched.
- **Fixes show up immediately** — wizard fixes are written with a forced save and announced through OctoPrint's settings-updated event, so every open client reloads its settings tree. Previously the in-memory value could already match while the settings file still held the old one, so OctoPrint's own serial settings kept showing the pre-fix port — and a later Save from that stale tree wrote it back.

## 🎨 UI

- **Gear moved into the panel heading** — the settings gear of the "Macros" and "Klipper Macros" sidebar panels was a row inside the panel body, taking vertical space above the macro buttons. It now sits in the panel heading next to the title. OctoPrint renders that heading itself, so the gear is injected at startup; it stays hidden for users without settings permission, and its click no longer toggles the panel's collapse.

## 🛠 Editor & tools

- **Where am I?** — the editor shows the directory it is browsing above the file list: the absolute config path, plus the current subfolder, with the full path in the tooltip.
- **Save Variables** — read and update the values in your `[save_variables]` file, with the macros that use each one highlighted.
- **Create file**, better path checks that show the resolved path right away, and a Klipper Documentation link.
- Autocomplete for `[include ...]` paths, hints for missing includes, and the full Klipper configuration reference in the editor.

## 🔧 Fixes

- **Klipper's serial port now appears on OctoPrint 2.0.**
- **Config uploads work repeatedly** — previously only the first upload per page load worked; every later upload silently did nothing until a reload.
- **Connector options are usable again** with "Replace Connection Panel" enabled.
- **Saving an empty config file works** instead of failing.
- **Backups list** no longer shows folders, and long names wrap.
- **Upload progress** only appears while uploading.
- **Log filter dialog** now opens.
- **Editor highlighting** — config values are highlighted as a single string, so model names like `ATC Semitec 104GT-2` stay together and MCU alias lists (`EXP1_1=PB5, …`) read as one value; section names are only highlighted inside `[ … ]`; and the body of a `gcode:` value uses gcode rules (commands, parameter letters, numbers, `NAME=…` arguments, `{…}` expressions).

## 🔗 Moonraker Connector

**OctoKlipper and the Moonraker Connector cannot be used together**, and
OctoKlipper is not yet designed for it: OctoKlipper takes over the connection
dialog the connector needs, and its macros, config editor, Save Variables and
log analysis are built around the serial connection.

- The Setup Wizard's Moonraker step and a startup notice in the web UI (shown on every page load, on any page) name the installed version, state the incompatibility and link to the connector's documentation.
- If you connect through a connector whose printer responses never reach OctoKlipper, the plugin now says so and names the features that will not work; the wizard skips "Connect & verify" for such connectors instead of failing there.

## 🌍 Translations

- **Klipper sidebar panel is translated again** — `klipper_sidebar.jinja2` uses OctoPrint's `{% try %}` tag, which plain Jinja2 cannot parse, so Babel silently extracted nothing from the file and strings such as **Open Editor**, **Connect**, **Printer Profile**, **Connection Type** and **Go to OctoKlipper Tab** were missing from every catalogue. `babel.cfg` now loads `octoprint.util.jinja.ExceptionHandlerExtension`, and those strings are translated for German, Spanish and French.

## 📝 Notes

- Works with OctoPrint 1.11.x and 2.0 (verified against 2.0.0rc6), Python 3.10+.
- German, Spanish and French translations included.
- See [setup-wizard.md](setup-wizard.md) for the Setup Wizard in detail.
- KIAUH installs are detected: Klipper's config directory (`~/printer_data/config`) and serial port are found even when Klipper was installed under another user's home.
- The startup port upgrade only touches a `~`-based path or the legacy `/tmp/printer` default: any other port you configured is left untouched.
- A plugin that has just been installed is only loaded when OctoPrint starts, so the Setup Wizard can only detect the Moonraker Connector after a restart.
