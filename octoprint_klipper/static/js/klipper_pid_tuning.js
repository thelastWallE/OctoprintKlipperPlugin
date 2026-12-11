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
  function KlipperPidTuningViewModel(parameters) {
    var self = this;

    self.heaterName = ko.observable();
    self.targetTemperature = ko.observable();
    self.heaters = ko.observableArray();
    self.manualEntry = ko.observable(false);
    self.targetTouched = false;

    self.onStartup = function () {
      self.heaterName("");
      self.targetTemperature(190);
    };

    self.markTargetTouched = function () {
      self.targetTouched = true;
    };

    self._defaultTargetFor = function (name) {
      var kind;
      ko.utils.arrayForEach(self.heaters(), function (heater) {
        if (heater.name === name) {
          kind = heater.kind;
        }
      });
      return kind === "bed" || kind === "generic" ? 60 : 190;
    };

    self._applyDefaultTarget = function (name) {
      if (!self.targetTouched) {
        self.targetTemperature(self._defaultTargetFor(name));
      }
    };

    // Read the heaters from the Klipper config tree (printer.cfg and its
    // includes) so the dialog can offer them instead of asking for a name.
    self.loadHeaters = function () {
      var settings = {
        crossDomain: true,
        url: OctoPrint.getSimpleApiUrl("klipper"),
        method: "POST",
        headers: OctoPrint.getRequestHeaders("POST"),
        contentType: "application/json; charset=UTF-8",
        processData: false,
        dataType: "json",
        data: JSON.stringify({ command: "getHeaters" }),
      };

      $.ajax(settings)
        .done(function (response) {
          var heaters = (response && response.heaters) || [];
          self.heaters(heaters);

          var names = ko.utils.arrayMap(heaters, function (heater) {
            return heater.name;
          });
          if (names.indexOf(self.heaterName()) === -1) {
            var first = names.length ? names[0] : "";
            self.heaterName(first);
            if (first) {
              self._applyDefaultTarget(first);
            }
          }
        })
        .fail(function () {
          // Keep the manual text field as the fallback.
          self.heaters([]);
        });
    };

    self.onHeaterSelect = function (_data, event) {
      // Read the value from the element: the select's value binding and this
      // change handler run in an unspecified order.
      self._applyDefaultTarget(event.target.value);
    };

    self.startTuning = function () {
      OctoPrint.control.sendGcode(
        "PID_CALIBRATE HEATER=" +
          self.heaterName() +
          " TARGET=" +
          self.targetTemperature()
      );
    };
  }

  OCTOPRINT_VIEWMODELS.push({
    construct: KlipperPidTuningViewModel,
    dependencies: [],
    elements: ["#klipper_pid_tuning_dialog"],
  });
});
