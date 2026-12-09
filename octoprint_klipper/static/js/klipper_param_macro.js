// <Octoprint Klipper Plugin>

// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU Affero General Public License as
// published by the Free Software Foundation, either version 3 of the
// License, or (at your option) any later version.

// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU Affero General Public License for more details.

// You should have received a copy of the GNU Affero General Public License
// along with this program.  If not, see <https://www.gnu.org/licenses/>.

$(function () {
  function KlipperMacroDialogViewModel(parameters) {
    var self = this;

    self.parameters = ko.observableArray();
    self.interpolatedCmd;
    self.macro;
    self.macroName = ko.observable();
    self.callerViewModel = undefined;

    var paramObjRegex = /{(.*?)}/g;
    // Value charset deliberately excludes "," (the entry separator) but
    // allows "-", "/", "+", "%" and "." so values like "my-value",
    // "path/to" or "190.5" parse correctly.
    var keyValueRegex = /(\w*)\s*:\s*([\w\s°"|\.\-/+%]*)/g;

    self.process = function (macro, callerViewModel) {
      self.macro = macro.macro();
      self.macroName(macro.name());
      self.callerViewModel = callerViewModel;
      self.isKlipperParams = false;
      // Settings macros carry their own placeholder syntax in the body; they
      // are substituted by position below.
      self.macroPlaceholders = null;

      var matches = self.macro.match(paramObjRegex);
      var params = [];

      for (var i = 0; i < matches.length; i++) {
        var obj = {};
        var res = keyValueRegex.exec(matches[i]);

        while (res != null) {
          if ("options" == res[1]) {
            obj["options"] = res[2].trim().split("|");
          } else {
            obj[res[1]] = res[2].trim();
          }
          res = keyValueRegex.exec(matches[i]);
        }

        if (!("label" in obj)) {
          obj["label"] = "Input " + (i + 1);
        }

        if (!("unit" in obj)) {
          obj["unit"] = "";
        }

        // Always provide a value observable (defaulting to "") so the dialog
        // binding and the substitution below never hit a missing value.
        obj["value"] = ko.observable("default" in obj ? obj["default"] : "");

        params.push(obj);
      }
      self.parameters(params);
    };

    // Same as process(), but for macros parsed out of printer.cfg. Those are
    // plain objects ({name, gcode, has_params, source}) instead of the
    // observable-based settings macros.
    self.processKlipperMacro = function (macro, callerViewModel) {
      self.macro = macro.gcode;
      self.macroName(macro.name);
      self.callerViewModel = callerViewModel;
      self.isKlipperParams = false;

      // Both lists come from the backend (klipper_params / param_placeholders)
      // so the frontend never re-scans the body. Scanning every {...} turned
      // Jinja2 expressions such as "{% set X = params.X|default(0) %}" and
      // references like "{Z}" into bogus "Input N" rows.
      var klipperNames = (macro.klipper_params || []).slice();
      var klipperDefaults = macro.klipper_param_defaults || {};
      var klipperTypes = macro.klipper_param_types || {};

      // Plugin placeholders ({label:..., default:..., options:...}) are
      // substituted into the gcode body before sending.
      var placeholders = macro.param_placeholders || [];
      self.macroPlaceholders = _.map(placeholders, function (p) {
        return p.raw;
      });
      var params = [];
      for (var i = 0; i < placeholders.length; i++) {
        var source = placeholders[i];
        var obj = {
          label: source.label || "Input " + (i + 1),
          unit: source.unit || "",
        };
        if (source.options && source.options.length) {
          obj.options = source.options;
        }
        // Always provide a value observable so the dialog binding and the
        // substitution below never hit a missing value.
        obj.value = ko.observable(
          source["default"] !== undefined ? source["default"] : "",
        );
        params.push(obj);
      }

      if (klipperNames.length) {
        self.isKlipperParams = true;
        // Klipper params first, then any plugin placeholders. The default from
        // {params.X|default(...)} preselects the field.
        var kparams = [];
        for (var j = 0; j < klipperNames.length; j++) {
          var name = klipperNames[j];
          kparams.push({
            label: name,
            value: ko.observable(
              klipperDefaults[name] !== undefined ? klipperDefaults[name] : "",
            ),
            unit: "",
            klipperParam: name,
            // Restricts the field to numbers when the macro uses |float/|int
            // or a numeric default; see klipper_param_macro_dialog.jinja2.
            inputType: klipperTypes[name] || "text",
          });
        }
        self.parameters(kparams.concat(params));
        return;
      }

      self.parameters(params);
    };

    self.executeMacro = function () {
      if (self.isKlipperParams) {
        // Klipper runtime params: send the macro invocation with the collected
        // values as arguments, e.g. "SET_RETRACTIONLENGTH LENGTH=5". Klipper
        // then evaluates {params.LENGTH} in the macro body. Plugin placeholders
        // (no klipperParam) can't be combined with Klipper params in a single
        // printer.cfg macro, so they are shown in the dialog but not sent.
        var args = [];
        _.each(self.parameters(), function (p) {
          if (!p.klipperParam) return;
          var v = p.value();
          if (v !== undefined && v !== "") {
            args.push(p.klipperParam + "=" + v);
          }
        });
        var cmd = self.macroName();
        if (args.length) cmd += " " + args.join(" ");
        self.callerViewModel._sendGcode([cmd], self.macroName(), args);
        return;
      }

      var i = -1;

      function replaceParams(match) {
        i++;
        return self.parameters()[i]["value"]();
      }

      var expanded;
      if (self.macroPlaceholders) {
        // Parsed printer.cfg macro: only the real placeholders (as reported by
        // the backend) are substituted, so Jinja2 expressions stay intact.
        expanded = self.macro;
        _.each(self.macroPlaceholders, function (raw, index) {
          var param = self.parameters()[index];
          expanded = expanded.split(raw).join(param ? param.value() : "");
        });
      } else {
        expanded = self.macro.replace(paramObjRegex, replaceParams);
      }
      // Use .split to create an array of strings which is sent to
      // OctoPrint.control.sendGcode instead of a single string.
      expanded = expanded.split(/\r\n|\r|\n/);
      // Describe the filled-in placeholders for the log line, skipping empty
      // ones so an untouched optional field does not clutter it.
      var described = [];
      _.each(self.parameters(), function (p) {
        var v = p.value();
        if (v !== undefined && v !== "") {
          described.push(p.label + "=" + v);
        }
      });
      self.callerViewModel._sendGcode(expanded, self.macroName(), described);
    };
  }

  OCTOPRINT_VIEWMODELS.push({
    construct: KlipperMacroDialogViewModel,
    dependencies: [],
    elements: ["#klipper_macro_dialog"],
  });
});
