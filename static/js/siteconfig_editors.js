/* Admin editors for site settings: CodeMirror for markup/JSON plus a visual opening-hours form. */
(function () {
  "use strict";

  var WEEKDAYS = [
    "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday",
  ];

  var DEFAULT_EVERYDAY = { open: "11:00", close: "23:00", closed: false };

  function defaultHours() {
    var days = {};
    WEEKDAYS.forEach(function (day) {
      days[day] = { open: "11:00", close: "23:00", closed: false };
    });
    return { mode: "everyday", everyday: { open: "11:00", close: "23:00", closed: false }, days: days };
  }

  function initMarkup(textarea) {
    if (typeof CodeMirror === "undefined") { return; }
    CodeMirror.fromTextArea(textarea, {
      mode: "htmlmixed",
      lineNumbers: true,
      lineWrapping: true,
      indentUnit: 2,
      tabSize: 2,
      matchTags: { bothTags: true },
      autoCloseTags: true,
      foldGutter: true,
      gutters: ["CodeMirror-linenumbers", "CodeMirror-foldgutter"],
    });
  }

  function initHours(root) {
    var textarea = root.querySelector("textarea[data-sc-json]");
    if (!textarea) { return; }

    var cm = typeof CodeMirror === "undefined" ? null : CodeMirror.fromTextArea(textarea, {
      mode: "application/json",
      lineNumbers: true,
      indentUnit: 2,
      tabSize: 2,
      autoCloseBrackets: true,
      matchBrackets: true,
      foldGutter: true,
      gutters: ["CodeMirror-linenumbers", "CodeMirror-foldgutter"],
    });

    var status = root.querySelector("[data-sc-status]");
    var everydayRow = root.querySelector("[data-sc-everyday] .sc-hours-row");
    var everydayBlock = root.querySelector("[data-sc-everyday]");
    var daysBlock = root.querySelector("[data-sc-days]");
    var modeRadios = root.querySelectorAll(".sc-hours-mode input[type=radio]");
    var visualInputs = root.querySelectorAll(".sc-pane[data-sc-pane=visual] .sc-hours-row input");

    function getValue() { return cm ? cm.getValue() : textarea.value; }
    function setValue(value) {
      if (cm) { cm.setValue(value); } else { textarea.value = value; }
      textarea.value = value;
    }
    function setStatus(message, isError) {
      if (!status) { return; }
      status.textContent = message || "";
      status.classList.toggle("is-error", !!isError);
    }
    function readJson() {
      try {
        return { data: JSON.parse(getValue() || "{}") };
      } catch (err) {
        return { error: err.message };
      }
    }
    function applySlot(row, slot) {
      var data = slot && typeof slot === "object" ? slot : {};
      var open = row.querySelector("[data-sc-open]");
      var close = row.querySelector("[data-sc-close]");
      var closed = row.querySelector("[data-sc-closed]");
      open.value = typeof data.open === "string" ? data.open : "";
      close.value = typeof data.close === "string" ? data.close : "";
      closed.checked = data.closed === true;
    }
    function slotValue(row) {
      return {
        open: row.querySelector("[data-sc-open]").value.trim(),
        close: row.querySelector("[data-sc-close]").value.trim(),
        closed: row.querySelector("[data-sc-closed]").checked,
      };
    }
    function currentMode() {
      for (var i = 0; i < modeRadios.length; i += 1) {
        if (modeRadios[i].checked) { return modeRadios[i].value; }
      }
      return "everyday";
    }
    function toggleMode(mode) {
      everydayBlock.hidden = mode !== "everyday";
      daysBlock.hidden = mode !== "daywise";
    }
    function syncVisualFromJson(announce) {
      var parsed = readJson();
      if (parsed.error) {
        setStatus("Invalid JSON: " + parsed.error + " (fix it in the JSON code tab)", true);
        return false;
      }
      var data = parsed.data && typeof parsed.data === "object" ? parsed.data : {};
      var mode = data.mode === "daywise" ? "daywise" : "everyday";
      for (var i = 0; i < modeRadios.length; i += 1) {
        modeRadios[i].checked = modeRadios[i].value === mode;
      }
      toggleMode(mode);
      var everyday = data.everyday || DEFAULT_EVERYDAY;
      applySlot(everydayRow, everyday);
      root.querySelectorAll("[data-sc-day]").forEach(function (row) {
        var key = row.getAttribute("data-sc-day");
        applySlot(row, (data.days && data.days[key]) || everyday);
      });
      if (announce) { setStatus("Visual editor updated from JSON.", false); }
      return true;
    }
    function syncJsonFromVisual() {
      var mode = currentMode();
      var everyday = slotValue(everydayRow);
      var data = { mode: mode, everyday: everyday, days: {} };
      root.querySelectorAll("[data-sc-day]").forEach(function (row) {
        data.days[row.getAttribute("data-sc-day")] = mode === "daywise" ? slotValue(row) : {
          open: everyday.open,
          close: everyday.close,
          closed: everyday.closed,
        };
      });
      setValue(JSON.stringify(data, null, 2));
      setStatus("Saved into the form.", false);
    }
    function switchTab(name) {
      root.querySelectorAll("[data-sc-tab]").forEach(function (tab) {
        tab.classList.toggle("is-active", tab.getAttribute("data-sc-tab") === name);
      });
      root.querySelectorAll("[data-sc-pane]").forEach(function (pane) {
        pane.hidden = pane.getAttribute("data-sc-pane") !== name;
      });
      if (name === "visual") {
        syncVisualFromJson(false);
      } else if (cm) {
        cm.refresh();
      }
    }

    root.querySelectorAll("[data-sc-tab]").forEach(function (tab) {
      tab.addEventListener("click", function () {
        switchTab(tab.getAttribute("data-sc-tab"));
      });
    });

    modeRadios.forEach(function (radio) {
      radio.addEventListener("change", function () {
        toggleMode(radio.value);
        syncJsonFromVisual();
      });
    });

    visualInputs.forEach(function (input) {
      input.addEventListener("change", syncJsonFromVisual);
      if (input.type === "time") {
        input.addEventListener("input", syncJsonFromVisual);
      }
    });

    if (cm) {
      cm.on("change", function () {
        textarea.value = cm.getValue();
        var visualPane = root.querySelector("[data-sc-pane=visual]");
        if (visualPane && !visualPane.hidden) { syncVisualFromJson(false); }
      });
    }

    var formatButton = root.querySelector("[data-sc-format]");
    if (formatButton) {
      formatButton.addEventListener("click", function () {
        var parsed = readJson();
        if (parsed.error) {
          setStatus("Cannot format: " + parsed.error, true);
          return;
        }
        setValue(JSON.stringify(parsed.data, null, 2));
        setStatus("JSON formatted.", false);
      });
    }

    var resetButton = root.querySelector("[data-sc-reset]");
    if (resetButton) {
      resetButton.addEventListener("click", function () {
        setValue(JSON.stringify(defaultHours(), null, 2));
        syncVisualFromJson(false);
        setStatus("Default hours loaded.", false);
      });
    }

    if (!syncVisualFromJson(false)) {
      switchTab("code");
    }
  }

  function init() {
    document.querySelectorAll(".siteconfig-markup-input").forEach(initMarkup);
    document.querySelectorAll("[data-hours-editor]").forEach(initHours);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
