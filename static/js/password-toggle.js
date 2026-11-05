/**
 * Show/hide toggle for every password box on the page.
 *
 * Plain DOM, no framework, and nothing happens when a page has no password field - so the
 * storefront pages and the whole admin can share one file.
 */
(function () {
  "use strict";

  var EYE =
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
    '<path d="M2 12s3.6-6.5 10-6.5 10 6.5 10 6.5-3.6 6.5-10 6.5S2 12 2 12z" fill="none" stroke="currentColor" stroke-width="1.7"/>' +
    '<circle cx="12" cy="12" r="2.7" fill="none" stroke="currentColor" stroke-width="1.7"/></svg>';
  var EYE_OFF =
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
    '<path d="M2 12s3.6-6.5 10-6.5 10 6.5 10 6.5-3.6 6.5-10 6.5S2 12 2 12z" fill="none" stroke="currentColor" stroke-width="1.7"/>' +
    '<circle cx="12" cy="12" r="2.7" fill="none" stroke="currentColor" stroke-width="1.7"/>' +
    '<path d="M4 20 20 4" fill="none" stroke="currentColor" stroke-width="1.7"/></svg>';

  function enhance(input) {
    if (input.dataset.passwordToggle) { return; }
    input.dataset.passwordToggle = "done";

    var wrap = document.createElement("div");
    wrap.className = "password-wrap";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);

    var button = document.createElement("button");
    button.type = "button";
    button.className = "password-toggle";
    button.innerHTML = EYE;
    button.setAttribute("aria-controls", input.id || "");
    button.setAttribute("aria-label", "Show password");
    button.setAttribute("aria-pressed", "false");
    wrap.appendChild(button);

    button.addEventListener("click", function () {
      var revealed = input.type === "text";
      input.type = revealed ? "password" : "text";
      button.innerHTML = revealed ? EYE : EYE_OFF;
      button.setAttribute("aria-pressed", revealed ? "false" : "true");
      button.setAttribute("aria-label", revealed ? "Show password" : "Hide password");
      input.focus();
    });
  }

  function scan(root) {
    (root || document).querySelectorAll('input[type="password"]').forEach(enhance);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { scan(); });
  } else {
    scan();
  }
})();
