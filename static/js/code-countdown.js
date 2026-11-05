/**
 * Ticks the change-password page's emailed code down: minutes and seconds left, and a bar that
 * shrinks with them.
 *
 * The page already prints the same numbers once, so a browser that runs no script still learns how
 * long the code is good for; this only keeps the figures honest after the first paint and hands the
 * "Send another code" button back when its wait is over.
 */
(function () {
  "use strict";

  function clockText(seconds) {
    return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
  }

  function secondsUntil(from) {
    return Math.max(0, Math.ceil((from - Date.now()) / 1000));
  }

  function runCode(timer) {
    var left = parseInt(timer.dataset.codeLeft, 10) || 0;
    var total = parseInt(timer.dataset.codeWindow, 10) || left;
    var clock = timer.querySelector("[data-code-clock]");
    var note = timer.querySelector("[data-code-note]");
    var track = timer.querySelector("[data-code-track]");
    var bar = timer.querySelector("[data-code-bar]");
    var plain = document.querySelector("[data-code-plain]");
    var resend = document.querySelector("[data-code-resend]");
    var sendButton = document.querySelector('button[value="send"]');

    var expiresAt = Date.now() + left * 1000;
    var cooldownUntil = resend ? Date.now() + (parseInt(resend.dataset.codeResend, 10) || 0) * 1000 : 0;
    var ranOut = false;

    function draw() {
      var secondsLeft = secondsUntil(expiresAt);
      var cooling = secondsUntil(cooldownUntil);

      clock.textContent = clockText(secondsLeft);
      track.setAttribute("aria-valuenow", secondsLeft);
      track.setAttribute("aria-valuetext", secondsLeft ? clockText(secondsLeft) + " left" : "expired");
      bar.style.width = Math.min(100, total ? (secondsLeft / total) * 100 : 0) + "%";
      timer.classList.toggle("code-timer-low", secondsLeft > 0 && secondsLeft <= 60);

      if (secondsLeft === 0 && !ranOut) {
        // Once it is gone the box has to say so, otherwise it looks like a code still waiting for a
        // password.
        ranOut = true;
        timer.classList.add("code-timer-out");
        note.textContent = "That code has run out";
      }

      if (cooling === 0) {
        if (resend) { resend.hidden = true; }
        // The wait is the only thing holding the button down - the server runs its own, so
        // releasing this a second early costs nothing.
        if (sendButton) { sendButton.disabled = false; }
      } else if (resend) {
        resend.hidden = false;
        resend.textContent = "Ask again in " + cooling + "s.";
      }

      if (secondsLeft === 0 && cooling === 0) { clearInterval(loop); }
    }

    var loop = setInterval(draw, 1000);
    if (plain) { plain.hidden = true; }
    timer.hidden = false;
    draw();
  }

  function start() {
    document.querySelectorAll(".code-timer").forEach(runCode);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
