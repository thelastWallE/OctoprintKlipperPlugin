# Setup Wizard

The Setup Wizard is a step-by-step dialog that checks whether OctoPrint can talk
to your Klipper host and offers to fix what it can. It is a **diagnostic and
guided-fix** tool: it never rewrites your `printer.cfg`.

Open it from **Settings → OctoKlipper → Basic → Run Setup Wizard**.

## What it checks

| # | Step | What it looks at |
|---|---|---|
| 1 | Environment | OctoPrint version, host OS |
| 2 | Klipper host | Install path, the Klipper **service state**, the last start attempt from `klippy.log`, and whether this platform can run Klipper at all |
| 3 | Config directory | Whether the config directory and base config resolve and exist |
| 4 | Config tree | Walks `printer.cfg` and every `[include]`d file; reports missing includes |
| 5 | Required sections | Which recommended sections are missing, and where they were found |
| 6 | Serial port | Whether the Klipper virtual serial port is registered and present (**Skipped** when OctoPrint connects through another connector) |
| 7 | Error handling | Whether OctoPrint is set to `cancel` (**Skipped** on a connector setup) |
| 8 | Connect & verify | **Connect & send status** button with a **Connection method** selector: chooses the connector and sends `status` automatically |
| 9 | Slicer | Links to Klipper's slicer guidance |
| 10 | Optional: Moonraker (experimental) | Whether the Moonraker Connector is installed |

When OctoPrint connects through another connector (e.g. Moonraker), the
**Serial port** and **Error handling** steps are rendered as **Skipped**: there
is no virtual serial port and no serial connection, so their fixes would change
serial settings that have no effect. Startup follows the same rule: with a
connector configured, OctoKlipper leaves the serial port settings untouched, so
no dead `klippy.serial` entry appears in OctoPrint's connection dialog.

Each step shows a status (`OK`, `Warning`, `Problem`, `Info`, `Skipped`), a short
explanation, and a link to the relevant Klipper documentation. In the
**Required sections** step each missing section name is itself a link to that
section's anchor in Klipper's
[Config Reference](https://www.klipper3d.org/Config_Reference.html), e.g.
`[virtual_sdcard]` opens
<https://www.klipper3d.org/Config_Reference.html#virtual_sdcard>.

## The Klipper host check

Klipper's host software (`klippy`) is **Linux-only** — Klipper's own install
docs assume "a Linux-based host". Step 2 therefore reports both the install path
and the service state, and on a non-Linux host it says plainly that Klipper
cannot run there.

This matters because a `~/klipper` directory on Windows or macOS is usually just
a **source checkout**: cloning works fine (git is cross-platform), so the
*Klipper Update* tab happily reports an installed host version, but nothing can
actually run and OctoPrint can never connect to it locally. Reporting a green
"Klipper found" in that situation is misleading, so the step warns instead:

> Klipper's host software only runs on Linux, so it cannot run on this Windows
> host. The Klipper path below may exist as a source checkout, but OctoPrint
> cannot connect to a Klipper instance running here.

On Linux the service state is read with `systemctl is-active <unit>` (read-only,
no privileges needed), giving one of:

| Service state | Step status | Meaning |
|---|---|---|
| `running` | OK | Klipper is up; OctoPrint can connect |
| `stopped` | Warning | Installed but not running — start it before connecting |
| `failed` | Problem | Unit in a failed state — check the Klipper log |
| `unknown` | Info | Installed, but the service state could not be determined |

The unit name is **derived from the configured
`configuration/restart_service_system_command`** (default
`sudo service klipper restart`) rather than hardcoded, so a renamed unit
(`sudo systemctl restart myklipper` → `myklipper`) is still checked. On non-Linux
platforms no command is run at all and the service item reads
"not applicable on this platform".

A running unit only proves that Klippy is alive. Klippy can also be up and yet
in its **error** state — `mcu 'mcu': Unable to connect` leaves the printer in
error until the cause is fixed and Klipper restarts, and connectors then only
report "Klipper experienced an error during startup". The step therefore also
reads the tail of `klippy.log` from the configured
`configuration/logpath` and reports the fatal line of the **last** start
attempt:

| Last start attempt | Step status | Meaning |
|---|---|---|
| failed | Problem | e.g. `mcu 'mcu': Unable to connect` — fix the cause, then restart the service or run `FIRMWARE_RESTART` |
| succeeded | — | The service state decides |

Only the lines after the last `Starting Klippy...`/`Args:` banner are
considered, so a failure an older attempt logged is not reported after a later,
successful start (the log keeps it).

## The config tree check

The check **starts at `printer.cfg`** and follows `[include ...]` directives
recursively, resolving each include relative to the file that contains it
(matching Klipper). Wildcards are supported. A section defined in an included
file counts as present.

Sections are reported with a severity:

| Severity | Sections |
|---|---|
| **error** | `[mcu]`, `[printer]` — Klipper cannot start without these |
| **warning** | `[virtual_sdcard]`, `[pause_resume]` — recommended for an OctoPrint setup |
| **info** | `[exclude_object]`, `[save_variables]`, `[idle_timeout]`, `[respond]` |

## Step 8 — what proves the connection

Every connector funnels printer replies into OctoPrint's terminal log, so **any
reply proves the connection — an error reply included**. A printer whose config
failed still answers (`!! mcu 'mcu': Unable to connect`, `ok`), and waiting for
one specific text would report a working connection as a timeout.

On the **serial connector** the usual answer is still worth knowing: when it
sends `status`, Klipper runs its startup config load and, if `printer.cfg`
cannot be read, reports

```
Unable to open config file <path>
```

The wizard shows that text as a hint for serial setups, but does not require it.
Connector logs prefix every line with `<<< ` (response), `>>> ` (command) or
`... ` (continuation); sent commands do not count as replies. OctoPrint 1.11
logs bare reply lines.

### Automated "Connect & send status"

Rather than making the user do this manually in the Terminal tab, step 8 has a
**"Connect & send status"** button that runs the whole check automatically,
entirely in the browser (there is no backend endpoint for this — it drives
OctoPrint's existing connection and terminal APIs directly). The step also shows
a **Connection method** selector with OctoPrint's connectors. It starts with the
connector the wizard reports (live, else the saved default), so a configured
setup needs no action; a setup that was only ever connected manually can be
switched right there instead of closing the dialog and hunting for the connection
panel first.

1. If the connection is currently closed/in error, it connects with the selected
   method and reads that connector's parameters (host, port, the Moonraker API
   key) from the connection form in the panel — the key never reaches the wizard
   state. The step waits up to 20 seconds for OctoPrint to report
   `isOperational`.
2. If a print is already in progress, nothing is sent — `status` would queue
   behind the print's g-code and could take a very long time to arrive,
   making a working connection look like a failure. The wizard reports this
   instead of waiting.
3. Once connected, it re-reads its state so the rest of the check describes the
   connection that is actually up (serial connector vs. another connector).
4. It then sends `status` via `OctoPrint.control.sendGcode("status")` and
   watches the terminal's live data stream (the same `logs` the core Terminal
   tab renders, via a `fromCurrentData` hook) for up to 10 seconds.
5. As soon as a reply arrives, the check finishes immediately and reports
   success — it does not wait out the rest of the timeout.
6. If no reply arrives within 10 seconds, it reports a timeout instead (hinting
   to check the Klipper service and the connection settings); if the initial
   connect attempt never reaches `isOperational` within 20 seconds, it reports a
   connect failure instead.

The captured terminal lines are shown live in the step so the raw exchange is
visible, not just the final verdict.

## Fixes the wizard can apply

The wizard only writes settings through a whitelisted action list. It cannot be
used as a generic settings writer.

| Action | What it changes |
|---|---|
| **Add port** | Adds the configured Klipper port to OctoPrint's additional serial ports |
| **Use detected port** | Switches to a Klipper port that actually exists (the modern `~/printer_data/comms/klippy.serial`), stores it as the configured port **and** swaps it into the additional serial ports, so no dead entry is left behind |
| **Set to cancel** | Sets OctoPrint's "on unhandled error" behaviour to `cancel` |

Both require an explicit click. The wizard shows the current value first.

**Use detected port** only appears when the configured port is not usable and
another Klipper serial port was found on the host. Only paths from the server's
own candidate list are accepted, so the action cannot be used to point OctoPrint
at an arbitrary path; a candidate may be a **dangling symlink** (Klipper's
`klippy.serial` only resolves while Klipper runs).

### The legacy `/tmp/printer` default

Older Klipper setups created the virtual serial port at `/tmp/printer`. Modern
installs (with `~/printer_data`) write it to
`~/printer_data/comms/klippy.serial` instead and never create `/tmp/printer`,
so the old default can never work there. OctoKlipper therefore upgrades the
configured port on startup **once that path exists** — but only if the port is
still the legacy default; a port the user chose is left alone. The switch is
logged as:

```
Switched the klipper serial port from /tmp/printer to /home/pi/printer_data/comms/klippy.serial.
```

### `klippy.serial` is a symlink to a pty

Klipper (e.g. installed with KIAUH) writes `klippy.serial` as a **symlink** to a
pty such as `/dev/pts/0`. That target only exists while Klipper runs, so the
link is **dangling** whenever Klipper is stopped. `os.path.exists()` returns
`False` for it, which used to be reported as a missing port and marked the step
as an error.

The wizard now distinguishes the cases (`SetupWizard.serial_port_state()` /
`describe_serial_port()`):

| State | Step status | Meaning |
|---|---|---|
| registered and resolves | OK | the port can be opened |
| registered, symlink, target missing | Warning | Klipper is not running; the link is fine |
| not registered, or path missing | Problem | nothing points at Klipper's port |

`os.path.lexists()` is used wherever "does this port exist" is decided
(candidates, the startup upgrade, `validate_detected_port`), because a dangling
symlink is a valid Klipper port. OctoPrint's own port list uses `glob.glob()`,
which also keeps dangling links.

### The port must be an absolute path — no `~`

OctoPrint passes additional ports straight to `glob.glob()`, which expands
neither `~` nor environment variables. A port stored as
`~/printer_data/comms/klippy.serial` therefore **never appears** in OctoPrint's
port list and can never be opened — the wizard used to report it as missing.

- `connection.port`'s default is now the **expanded** absolute path
  (`SetupWizard.absolute_serial_port()`).
- `on_after_startup` normalises existing settings once
  (`SetupWizard.normalize_serial_ports()`): a `~`/env-var port and every such
  entry in the additional-ports list is rewritten to its absolute path.
- The wizard's **Add port** action stores the expanded path, and a port that
  still needs expansion is reported as a problem with an
  **Use absolute path** fix.
- Discovered candidates are always absolute, so **Use detected port** writes a
  usable path.

### KIAUH installs under another user's home

KIAUH installs Klipper in the home of the user that ran it, which is not
necessarily the user OctoPrint runs as (e.g. OctoPi runs OctoPrint as `pi` while
Klipper was installed by `sven`). In that case `~` resolves to the wrong home
and the configured port looks missing. The wizard therefore also searches
`MODERN_SERIAL_PORT_PATTERNS` (`/home/*/printer_data/comms/klippy.serial`,
`/root/printer_data/comms/klippy.serial`) and offers the found port through
**Use detected port**. Discovered paths are absolute, because OctoPrint's
`glob.glob()` does not expand `~`.

### Klipper's config directory (KIAUH)

Klipper reads `printer.cfg` from `~/printer_data/config`, which is also
OctoKlipper's default. Older OctoKlipper versions used `~/klipper_configs`, so a
config uploaded through them landed where Klipper never looks and Klipper
reported `Unable to open config file .../printer_data/config/printer.cfg` (or a
missing `[include]`).

`SetupWizard.find_kiauh_config_dirs()` searches
`MODERN_CONFIG_DIR_PATTERNS` (`/home/*/printer_data/config`,
`/root/printer_data/config`). Only directories that actually contain a
`printer.cfg` are offered, via `_config_path_candidates()`. The wizard's
**Config directory** step reports a `suggestion` when the config is not usable
and offers **Use detected config directory**
(`useDetectedConfigPath`), which writes `configuration/config_path` and, when
it exists, `configuration/baseconfig` to `<dir>/printer.cfg`.

On startup `preferred_config_path()` switches automatically, but **only when
the configured base config is missing** — OctoPrint creates the configured
storage directory itself, so "directory missing" is not a usable signal, and a
working setup is never touched. The switch is logged as:

```
Switched the klipper config directory from /home/sven/klipper_configs to /home/sven/printer_data/config.
```

### OctoPrint 2.0 and the additional serial ports

OctoPrint 2.0 moved the serial settings to `plugins.serial_connector.*` and
installs a **read-only compatibility overlay** for the legacy `serial.*` paths.
Writes to the old path are silently dropped:

```
[Deprecation] Prevented write of `['/tmp/printer']` to deprecated settings path ['serial', 'additionalPorts'].
```

OctoKlipper writes to the correct path for the running OctoPrint version
(`plugins.serial_connector.additionalPorts` on 2.0, `serial.additionalPorts` on
1.11.x). Without this, the Klipper virtual serial port never appears in
OctoPrint's port list on 2.0.

### 1.11 stores error handling as two booleans

OctoPrint 2.0's `errorHandling` enum **does not exist on 1.11** — there the same
intent is stored as two independent booleans:

| `errorHandling` (2.0) | `serial.disconnectOnErrors` (1.11) | `serial.ignoreErrorsFromFirmware` (1.11) |
|---|---|---|
| `disconnect` | `true` | `false` |
| `cancel` | `false` | `false` |
| `ignore` | `false` | `true` |

OctoKlipper translates between the two forms, mirroring OctoPrint 2.0's own
`init_serial_compat_overlay` mapping. Writing `serial.errorHandling` on 1.11
appears to succeed but has no effect — nothing reads that key — so the wizard
would report success while the step stayed unchanged.

The wizard derives the enum from the booleans on 1.11, so the step shows the
real current value (1.11 defaults to `disconnect`) rather than `unset`.

## Optional: Moonraker (experimental)

> **The Moonraker Connector is experimental and unfinished.** Version 0.1.2
> requires OctoPrint 2.0 and is still under development. **OctoKlipper works
> through it**: printer responses are read from the connector's log instead of
> the serial port, so macro responses, probe/`SAVE_CONFIG` messages and PID
> tuning keep working. Expect rough edges in both plugins and report connector
> problems to the connector's issue tracker. The warning names the installed
> connector version, or the latest release (`MOONRAKER_CONNECTOR_VERSION`) when
> the connector is not installed, and the step links to the connector's
> [README](https://github.com/OctoPrint/OctoPrint-MoonrakerConnector#readme),
> which lists its features (connect, print start & monitoring, file management,
> macro and webcam access) and the printers it was tested against (Qidi Q1 Pro,
> Snapmaker U1).

The wizard's Moonraker step is collapsed and de-emphasised, carries a
non-dismissible warning, and is **never auto-selected**. Detection is read-only:
the wizard reports whether the plugin is installed and its version, and does not
write its settings.

### What the step shows about the connection

`_get_setup_wizard_state()` adds `SetupWizard.connection_info()` to the
`connection` block, built from `printerConnection.preferred` (the configured
connector and its `parameters`) and `Printer.connection_state` (the live target):

| Field | Meaning |
|---|---|
| `connector` | live connector when connected, otherwise the configured one (`serial` when unset) |
| `connected` | whether a printer is connected at all (`{"state": "Offline"}` means no) |
| `host`, `port` | live target when connected, otherwise the configured one |
| `apikey_set` | whether an API key is configured — **the key itself is never sent to the browser** |
| `uses_serial` | `true` only for the serial connector; the wizard then runs the serial-port step instead of skipping it |
| `state` | OctoPrint's connection state string (`Operational`, `Offline`, …) |

The step renders that as *"Moonraker Connector 0.1.2 is installed. Connected to
10.0.0.5:7125. An API key is set."* (or *"Configured for …"* while offline), so
the user can see which Moonraker OctoKlipper actually talks to. Only an allowlist
of fields is copied; unknown connector parameters are dropped on purpose, so a
future connector cannot leak a secret through this block.

### What stays on the OctoPrint host

The connector only carries the printer connection. The config editor, macro
parsing, "Save Variables" and the config/log path checks read files on the
OctoPrint host (the configured `config_path` / `logpath`). When Moonraker runs
on another machine, those files are not local and the editor cannot see them;
sending macros, reading responses and restarting Klipper through gcode still
work, because those go through the connection.

### Startup notice

`on_after_startup` looks the connector up once (`_notify_about_moonraker_connector`)
and stays silent unless it is installed. When it is, OctoKlipper logs the notice
and shows a one-off message stating that the plugin is supported with the
connector and that the connector is still under development, with a
Documentation link to the connector's README. The message is sent to
already-connected clients and also rendered into `klipper_navbar.jinja2`, so
clients that connect after the server started still see it. The client shows it
**on every page load** (a reload brings it back) but only once per load, so a
duplicate trigger does not stack popups; the wizard keeps the full,
always-visible warning.

OctoPrint prefixes every template variable with the plugin identifier
(`plugin_vars["plugin_" + identifier + "_" + name]` in `octoprint.server.views`),
so the template must read `plugin_klipper_moonraker_notice` and
`plugin_klipper_moonraker_notice_version` — reading the bare names renders
nothing and leaves the notice invisible (`tests/test_navbar_template.py` guards
this). The popup itself is the plugin's global `showPopUp()` notice, so it shows
up on any page, not only inside the Setup Wizard dialog.

### Connector responses

OctoPrint fires `octoprint.comm.protocol.gcode.received` / `.sent` in the
**serial** connector's `MachineCom` only. Other connectors bypass it: the
Moonraker Connector forwards `notify_gcode_response` from Moonraker to
`ConnectedPrinter.on_printer_logs`, which lands in the terminal and the state
monitor but never reaches a plugin hook.

OctoKlipper therefore listens to both paths:

* `on_parse_gcode` is the serial connector's received hook (unchanged) — it
  hands over the exact raw line and only real responses.
* `KlipperPrinterCallback.on_printer_add_log` receives everything a connector
  logs. It is registered once in `on_after_startup` on the printer wrapper
  (`Printer.register_callback`) and removed in `on_shutdown`; the wrapper keeps
  its callbacks across reconnects, so no re-registration is needed.
  `handle_printer_log_line()` asks `SetupWizard.connector_log_line()` for the
  line's direction and drops the prefix: `<<< ` is a printer response and goes
  through `_handle_response_line()`, `>>> ` is a command the user sent and goes
  through `_handle_sent_line()` (the same handling as the
  `octoprint.comm.protocol.gcode.sent` hook, which only the serial connector
  runs — without it `SAVE_CONFIG` would never be noticed over a connector), and
  `... ` continues a multi-line entry and is treated as a response.

Serial lines are ignored in the callback because the hook already parsed them —
otherwise every message would appear twice in the OctoKlipper log. The guard
reads `Printer.connection_state["connector"]`, which is `serial` for the serial
connector (`ConnectedSerialPrinter.connector`) and e.g. `moonraker` for the
connector plugin.

Because *every* connector reaches OctoKlipper this way (the serial connector
also logs `<<< ` / `>>> `, verified in OctoPrint 2.0.3), there is no such thing
as a connector whose responses never arrive: **Connect & verify** always runs,
and there is no per-connector warning. Its success token comes from
`SetupWizard.expected_status_response()`: the serial handshake error for the
serial connector, the `<<< ` response prefix otherwise. The serial hook is kept because the log
line is `sanitize_ascii()`-cleaned (non-ASCII becomes `?`, trailing blanks are
stripped) and also carries terminal chatter such as `Changing monitoring state`.

The `Connected` handler does not assume a serial payload: only the serial
connector reports `baudrate`, while Moonraker reports `host`/`port` instead.

Detection uses the plugin **identifier** `moonraker_connector`, which is the
entry point name `OctoPrint-MoonrakerConnector` registers itself under and
therefore the only key `get_plugin_info()` accepts. The **connector** name is a
different string, `moonraker`: it is what the connector class declares and what
OctoPrint stores in `printerConnection.preferred.connector`. Passing the
connector name to `get_plugin_info()` returns `None`, which the wizard would
otherwise report as "not installed".

A plugin that has just been installed is only loaded (and therefore detectable)
after OctoPrint has been restarted.

### Why the connection panel had to change

OctoPrint 2.0 renders connector options (the "Connection Type" selector plus each
connector's own parameters, such as Moonraker's host/port/apikey) **only** inside
the core `sidebar/connection/connection.jinja2`. OctoKlipper's *Replace Connection
Panel* setting replaces that template, so those inputs were never rendered and
connecting to a non-serial connector sent empty parameters.

OctoKlipper's connection panel now renders the `connection_options` block itself,
mirroring the core markup. This preserves the DOM contract OctoPrint's connection
view model depends on: `doOnAllInputsForConnector()` looks up
`#connection_options_<connector>` and collects the `[data-connection-parameter]`
inputs inside it.

As a side effect, the serial connector's own port and baudrate dropdowns are now
rendered in the panel too.

The panel also carries OctoPrint's **Set as default connection settings**
checkbox. The core dialog has it, and without it the chosen connector and its
parameters (e.g. Moonraker's host/port) are forgotten with the next browser
session: OctoPrint then falls back to the default connector, and the Setup
Wizard would describe and verify that one instead of the setup that is actually
used. Like OctoPrint, the checkbox clears itself after a successful connect, so
saving stays a one-off choice.

OctoPrint 1.11 has no `connection_options` templates at all, so the block is
skipped there and the panel is unchanged.

## API

The wizard is backed by two simple-API commands. See
[api.md](api.md) for the general conventions.

### `getSetupWizardState`

Method: POST

Returns the full read-only diagnostic snapshot. Writes nothing.

Example Response (abridged):

    {
      "environment": { "octoprint_version": "2.0.0rc6", "is_linux": true },
      "klipper": { "path": "~/klipper/", "installed": true },
      "config": {
        "config_path": "~/printer_data/config",
        "config_path_exists": true,
        "baseconfig": "~/printer_data/config/printer.cfg",
        "baseconfig_exists": true,
        "tree": ["printer.cfg", "mcu.cfg"],
        "missing_includes": [],
        "sections": { "mcu": "printer.cfg" },
        "missing_sections": [
          { "section": "virtual_sdcard", "present": false, "severity": "warning", "reason": "...", "docs": "..." }
        ]
      },
      "serial": {
        "port": "/tmp/printer",
        "port_exists": false,
        "additional_ports": ["/tmp/printer"],
        "additional_ports_path": ["plugins", "serial_connector", "additionalPorts"],
        "check": { "registered": true, "port_exists": false, "ok": false, "suggestion": null },
        "error_handling": { "current": "disconnect", "expected": "cancel", "ok": false }
      },
      "connection": { "replace_connection_panel": true, "connector": "serial", "uses_serial": true },
      "moonraker": { "installed": false, "version": null, "experimental": true, "warning": "...", "port": 7125 },
      "expected_status_response": "Unable to open config file"
    }

### `applySetupWizard`

Method: POST

Applies one whitelisted fix.

| Parameter | Type | Description |
|---|---|---|
| `action` | string | One of `addPort`, `setErrorHandling`, `setPort` |
| `value` | string | Required for `setErrorHandling` (`disconnect`/`cancel`/`ignore`) and `setPort` (an absolute path) |

Example Response:

    {
      "status": "ok",
      "path": ["plugins", "serial_connector", "additionalPorts"]
    }

An unknown action or an invalid value returns `{"status": "error", "message": "..."}`.
