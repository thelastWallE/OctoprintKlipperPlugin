// Klipper Config language definition for Monaco (Monarch)
// Loaded as a plain script AFTER vs/editor/editor.main so `monaco` is global.
// NOTE: Uses ARRAY rule syntax ([/regex/, "token"]) which is the only form
// that works reliably in Monaco 0.52. The object syntax ({regex, token}) and
// escaped brackets (\[ \]) are buggy in 0.52, so we use \x5B/\x5D and simple
// character classes instead.

// Gcode rules, shared by the indented body of a config gcode value and by the
// standalone klipper_gcode language (the read-only macro preview in the
// settings). Returns a fresh array because each tokenizer compiles its own copy.
function klipperGcodeRules() {
  return [
    // comments
    [/#.*$/, "comment.line.number-sign"],
    [/;.*$/, "comment.line.gcode"],
    // jinja blocks/expressions and Klipper runtime parameters ({z}, {params.X})
    [/\{%[^{}]*%\}/, "variable.parameter"],
    [/\{[^{}]*\}/, "variable.parameter"],
    // named arguments: NAME=M600_state, SPEED=0.5. One token, so the "M600" in
    // a state name is not taken for a command.
    [/\b[A-Z][A-Z0-9_]*=[^\s;{}]*/, "variable.parameter"],
    // a state name such as M600_state is a name, not the M600 command
    [/\b[GMT]\d+_[A-Za-z0-9_]*/, "variable"],
    // command words: G1, G90, M300, T0 (no trailing boundary, so "G1Z10" splits)
    [/\b[GMT]\d+/, "keyword"],
    // a parameter letter with its value: X10, E-.2, P1000, Z{z}
    [/\b[A-Z](?=[-+]?[.\d{])/, "variable.name"],
    // a bare parameter letter: "G1 X"
    [/\b[A-Z]\b/, "variable.name"],
    // long command words: SAVE_GCODE_STATE, FILAMENT_UNLOAD
    [/\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b/, "keyword"],
    // short command words: PAUSE, M117
    [/\b[A-Z][A-Z0-9_]*\b/, "keyword"],
    // numbers, including gcode's leading-dot form (-.2)
    [/-?\d*[.]?\d+/, "constant.numeric"],
    // bare words (names, free text)
    [/[a-zA-Z_][a-zA-Z0-9_]*/, "variable"],
  ];
}

monaco.languages.register({ id: "klipper_config" });

// Monokai theme matching the old Ace theme-monokai.
monaco.editor.defineTheme("klipper-monokai", {
  base: "vs-dark",
  inherit: true,
  rules: [
    { token: "comment", foreground: "75715E", fontStyle: "italic" },
    { token: "comment.line.number-sign", foreground: "75715E", fontStyle: "italic" },
    { token: "comment.line.gcode", foreground: "75715E", fontStyle: "italic" },
    { token: "keyword", foreground: "F92672" },
    { token: "keyword.control", foreground: "F92672" },
    { token: "keyword.operator", foreground: "F92672" },
    { token: "storage.type", foreground: "66D9EF" },
    { token: "support.type", foreground: "66D9EF" },
    { token: "constant.language", foreground: "AE81FF" },
    { token: "constant.numeric", foreground: "AE81FF" },
    { token: "variable", foreground: "FD971F" },
    { token: "variable.name", foreground: "A6E22E" },
    { token: "variable.parameter", foreground: "FD971F" },
    { token: "entity.name.function", foreground: "A6E22E" },
    { token: "string", foreground: "E6DB74" },
    { token: "string.unquoted", foreground: "E6DB74" },
  ],
  colors: {
    "editor.background": "#272822",
    "editor.foreground": "#F8F8F2",
    "editorLineNumber.foreground": "#90908A",
    "editorCursor.foreground": "#F8F8F0",
    "editor.selectionBackground": "#49483E",
    "editor.inactiveSelectionBackground": "#3D3D35",
    "editor.lineHighlightBackground": "#3E3D32",
    "editorIndentGuide.background1": "#3E3D32",
    "editorWidget.background": "#272822",
    "editorWidget.border": "#49483E",
  },
});

monaco.languages.setMonarchTokensProvider("klipper_config", {
  defaultToken: "",
  tokenPostfix: ".klipper",

  tokenizer: {
    root: [
      // Section headers are the only place a section name is highlighted. The
      // "[" pushes the section state (popped by "]") so the name list cannot
      // colour the same words elsewhere — "printer" in {% if printer.toolhead... %}
      // used to turn teal. Entry requires a closing "]" on the same line: the
      // tokenizer loop stops at the end of a line, so a rule that popped on
      // end-of-line would never run and an unclosed "[" would leak the state
      // into every following line.
      [/^(\s*)\x5B(?=[^\n\x5D]*\x5D)/, "storage.type", "@section"],
      // stray or still-open brackets
      [/\x5B/, "storage.type"],
      [/\x5D/, "storage.type"],
      // comments
      [/#.*$/, "comment.line.number-sign"],
      [/;.*$/, "comment.line.gcode"],
      // An alias list ([board_pins] aliases): "EXP1_1=PB5, EXP1_3=PA9, ..." is a
      // value made of NAME=pin pairs, so the whole line is one string. Colouring
      // each "EXP1_1=" as a config key and "PB5" by the pin rule made the list
      // look like a series of options.
      // Monarch requires the groups of a multi-token rule to cover the whole
      // match and every group to participate, hence the separate comment and
      // no-comment variants (an optional group would be undefined and throw).
      [/^(\s*)((?:[a-zA-Z_][a-zA-Z0-9_]*=[^\s,#]+[,\s]*)+)(#.*)$/, ["", "string.unquoted", "comment.line.number-sign"]],
      [/^(\s*)((?:[a-zA-Z_][a-zA-Z0-9_]*=[^\s,#]+[,\s]*)+)$/, ["", "string.unquoted"]],
      // A multi-line gcode value ("gcode:", but also "press_gcode:",
      // "runout_gcode:", ...) switches to the gcode rules below for its indented
      // body, so commands, parameter letters, numbers and named arguments are
      // coloured as gcode instead of as config keys/pins.
      [/^\s*(?:[a-zA-Z0-9_]*_)?gcode\s*:\s*$/i, "variable.name", "@gcode"],
      // An option line: the key, then everything up to an optional trailing
      // comment as ONE string value. Klipper values are free text — sensor types
      // such as "ATC Semitec 104GT-2", pin lists, paths, jinja — and tokenizing
      // them piecemeal split them into keyword/pin/number fragments ("104GT-2"
      // alone became number + keyword + number).
      [/^(\s*)([a-zA-Z_][a-zA-Z0-9_]*\s*[:=])([^#]*)(#.*)$/, ["", "variable.name", "string.unquoted", "comment.line.number-sign"]],
      [/^(\s*)([a-zA-Z_][a-zA-Z0-9_]*\s*[:=])([^#]*)$/, ["", "variable.name", "string.unquoted"]],
      // numbers
      [/\-?\d+(?:[.]\d+)?/, "constant.numeric"],
      // booleans
      [/true|false/i, "constant.language"],
      // file-path values (./ ../ ~/ /) — keep the whole path one token so it
      // doesn't get re-coloured as separate variable words; never swallow a
      // closing bracket
      [/[.]{1,2}\/[^\s\]]*|~[^\s\]]*|\/[^\s\]]*/, "string.unquoted"],
      // multi-segment paths / [include ...] targets ("a/b.cfg",
      // "Neuertest/Sub/file.cfg") — one token
      [/[a-zA-Z0-9_.~-]+(?:\/[a-zA-Z0-9_.~\-]+)+/, "string.unquoted"],
      // MCU pin names (P0.2, PA1, P1.28, PC13): the port letter is an identifier
      // and the pin number is a number. This only applies outside an option
      // value — inside one the pin is part of the value string (see above) — so
      // it mainly covers bare pin lists on continuation lines. Must come before
      // the gcode-command rule below, which would otherwise swallow "P0" as one
      // uppercase word. variable.parameter (not variable.name) so the port letter
      // doesn't share the colour of the config keys.
      [/\bP[A-Z]?(?=[-+]?\d)/, "variable.parameter"],
      // gcode commands
      [/[A-Z][A-Z0-9_]+/, "keyword.operator"],
      // jinja template markers ({% ... %} and {{ ... }})
      [/[{][{%]/, "string.unquoted"],
      [/[}%][}]/, "string.unquoted"],
      // generic words
      [/[a-zA-Z_][a-zA-Z0-9_]*/, "variable"],
    ],
    // Inside a section header: "[gcode_macro PRINT_START]", "[tmc2209 stepper_x]",
    // "[include a/b.cfg]". Only reachable from the "[" rule in root, and always
    // popped by "]" on the same line.
    section: [
      [/\x5D/, "storage.type", "@pop"],
      // known section names
      // Ordered so that a name that is a prefix of another comes later
      // (e.g. fan_generic before fan, probe_eddy_current before probe,
      // display_data/display_template/display_glyph before display); the
      // lookahead stops the prefix of a longer, unknown name from being
      // coloured ([extruder1], [display_status]).
      // Source: https://www.klipper3d.org/Config_Reference.html
      [/(?:axis_twist_compensation|ad5206|adc_scaled|adc_temperature|ads1x1x|adxl345|angle|bed_mesh|bed_screws|bed_tilt|bltouch|board_pins|bmi160|carriage|controller_fan|delta_calibrate|delayed_gcode|display_data|display_glyph|display_template|display|dotstar|dual_carriage|duplicate_pin_override|endstop_phase|exclude_object|extruder_stepper|extruder|fan_generic|fan|filament_motion_sensor|filament_switch_sensor|firmware_retraction|force_move|gcode_arcs|gcode_button|gcode_macro|hall_filament_width_sensor|heater_bed|heater_fan|heater_generic|homing_heaters|homing_override|icm20948|idle_timeout|input_shaper|led|lis2dw|lis3dh|load_cell_probe|load_cell|manual_stepper|mcp4018|mcp4451|mcp4728|mcu|menu|mpu9250|multi_pin|neopixel|output_pin|palette2|pause_resume|pca9533|pca9632|printer|probe_eddy_current|probe|pwm_cycle_time|pwm_tool|quad_gantry_level|replicape|resonance_tester|respond|safe_z_home|samd_sercom|save_variables|screws_tilt_adjust|sdcard_loop|servo|skew_correction|smart_effector|static_digital_output|static_pwm_clock|stepper_[a-z0-9]+|sx1509|temperature_fan|temperature_probe|temperature_sensor|thermistor|tmc2130|tmc2208|tmc2209|tmc2240|tmc2660|tmc5160|tsl1401cl_filament_width_sensor|verify_heater|virtual_sdcard|z_thermal_adjust|z_tilt)(?=[\s\x5D])/i, "storage.type"],
      // an [include ...] target keeps its string colour
      [/[.]{1,2}\/[^\s\x5D]*|~[^\s\x5D]*|\/[^\s\x5D]*/, "string.unquoted"],
      [/[a-zA-Z0-9_.~-]+(?:\/[a-zA-Z0-9_.~\-]+)+/, "string.unquoted"],
      // a macro name (the second word of "[gcode_macro NAME]")
      [/[A-Z][A-Z0-9_]+/, "keyword.operator"],
      [/[a-zA-Z_][a-zA-Z0-9_]*/, "variable"],
      [/[^\s\x5D]+/, "variable"],
    ],
    // The indented body of a gcode value. A line that is not indented ends it:
    // a multi-line value in a Klipper config always continues with indentation,
    // so the first dedented line is a new option or section again.
    gcode: [
      [/^(?=[^\s;])/, "", "@pop"],
      [/^(?=\s*\x5B[^\n\x5D]*\x5D)/, "", "@pop"],
      ...klipperGcodeRules(),
    ],
  },
});
// Standalone gcode tokenizer, used for the read-only preview of a parsed macro's
// body in the settings (monaco.editor.tokenize). The config language marks every
// uppercase word as a keyword, which is right for [section] files but flattens a
// gcode block, so this language uses the same gcode rules the config editor
// applies to the body of a gcode value.
monaco.languages.register({ id: "klipper_gcode" });

monaco.languages.setMonarchTokensProvider("klipper_gcode", {
  defaultToken: "",
  tokenPostfix: ".klipper-gcode",

  tokenizer: {
    root: klipperGcodeRules(),
  },
});