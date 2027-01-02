/* Lightweight admin editors for site settings: markup write/preview + visual opening hours. */
(function () {
  "use strict";

  var WEEKDAYS = [
    "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday",
  ];

  function defaultHours() {
    var days = {};
    WEEKDAYS.forEach(function (day) {
      days[day] = { open: "11:00", close: "23:00", closed: false };
    });
    return { mode: "everyday", everyday: { open: "11:00", close: "23:00", closed: false }, days: days };
  }

  function safePreviewMarkup(html) {
    var box = document.createElement("div");
    box.innerHTML = html || "";
    box.querySelectorAll("script, iframe, object, embed, style").forEach(function (node) {
      node.remove();
    });
    box.querySelectorAll("*").forEach(function (node) {
      Array.prototype.slice.call(node.attributes).forEach(function (attr) {
        var name = attr.name.toLowerCase();
        var value = (attr.value || "").trim().toLowerCase();
        if (name.indexOf("on") === 0 || (name === "href" && value.indexOf("javascript:") === 0)) {
          node.removeAttribute(attr.name);
        }
      });
    });
    return box.innerHTML;
  }

  function initMarkup(root) {
    var textarea = root.querySelector("textarea");
    var preview = root.querySelector("[data-sc-preview]");
    if (!textarea) { return; }

    textarea.addEventListener("keydown", function (event) {
      if (event.key === "Tab" && !event.ctrlKey && !event.metaKey && !event.altKey) {
        event.preventDefault();
        var start = textarea.selectionStart;
        var end = textarea.selectionEnd;
        var value = textarea.value;
        textarea.value = value.slice(0, start) + "  " + value.slice(end);
        textarea.selectionStart = textarea.selectionEnd = start + 2;
      }
    });

    root.querySelectorAll("[data-sc-markup-tab]").forEach(function (tab) {
      tab.addEventListener("click", function () {
        var name = tab.getAttribute("data-sc-markup-tab");
        root.querySelectorAll("[data-sc-markup-tab]").forEach(function (t) {
          t.classList.toggle("is-active", t === tab);
        });
        root.querySelectorAll("[data-sc-markup-pane]").forEach(function (pane) {
          pane.hidden = pane.getAttribute("data-sc-markup-pane") !== name;
        });
        if (name === "preview" && preview) {
          preview.innerHTML = safePreviewMarkup(textarea.value);
        }
      });
    });
  }

  function initHours(root) {
    var textarea = root.querySelector("textarea[data-sc-json]");
    if (!textarea) { return; }

    var status = root.querySelector("[data-sc-status]");
    var everydayRow = root.querySelector("[data-sc-everyday] .sc-hours-row");
    var everydayBlock = root.querySelector("[data-sc-everyday]");
    var daysBlock = root.querySelector("[data-sc-days]");
    var modeRadios = root.querySelectorAll(".sc-hours-mode input[type=radio]");
    var visualInputs = root.querySelectorAll(".sc-pane[data-sc-pane=visual] .sc-hours-row input");

    function setStatus(message, isError) {
      if (!status) { return; }
      status.textContent = message || "";
      status.classList.toggle("is-error", !!isError);
    }
    function readJson() {
      try {
        return { data: JSON.parse(textarea.value || "{}") };
      } catch (err) {
        return { error: err.message };
      }
    }
    function applySlot(row, slot) {
      var data = slot && typeof slot === "object" ? slot : {};
      row.querySelector("[data-sc-open]").value = typeof data.open === "string" ? data.open : "";
      row.querySelector("[data-sc-close]").value = typeof data.close === "string" ? data.close : "";
      row.querySelector("[data-sc-closed]").checked = data.closed === true;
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
      var everyday = data.everyday || defaultHours().everyday;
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
      textarea.value = JSON.stringify(data, null, 2);
      setStatus("Saved into the form.", false);
    }
    function switchTab(name) {
      root.querySelectorAll("[data-sc-tab]").forEach(function (tab) {
        tab.classList.toggle("is-active", tab.getAttribute("data-sc-tab") === name);
      });
      root.querySelectorAll("[data-sc-pane]").forEach(function (pane) {
        pane.hidden = pane.getAttribute("data-sc-pane") !== name;
      });
      if (name === "visual" && !syncVisualFromJson(false)) {
        switchTab("code");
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

    textarea.addEventListener("input", function () {
      var visualPane = root.querySelector("[data-sc-pane=visual]");
      if (visualPane && !visualPane.hidden) { syncVisualFromJson(false); }
    });

    var formatButton = root.querySelector("[data-sc-format]");
    if (formatButton) {
      formatButton.addEventListener("click", function () {
        var parsed = readJson();
        if (parsed.error) {
          setStatus("Cannot format: " + parsed.error, true);
          return;
        }
        textarea.value = JSON.stringify(parsed.data, null, 2);
        setStatus("JSON formatted.", false);
      });
    }

    var resetButton = root.querySelector("[data-sc-reset]");
    if (resetButton) {
      resetButton.addEventListener("click", function () {
        textarea.value = JSON.stringify(defaultHours(), null, 2);
        syncVisualFromJson(false);
        setStatus("Default hours loaded.", false);
      });
    }

    if (!textarea.value.trim()) {
      textarea.value = JSON.stringify(defaultHours(), null, 2);
    }
    if (!syncVisualFromJson(false)) {
      switchTab("code");
    }
  }

  function init() {
    document.querySelectorAll("[data-markup-editor]").forEach(initMarkup);
    document.querySelectorAll("[data-hours-editor]").forEach(initHours);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
