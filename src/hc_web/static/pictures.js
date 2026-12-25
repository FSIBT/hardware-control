// The newest pictures on the page of an experiment. Needs common.js.
"use strict";

(function () {
  const POLL_MS = 15000;

  async function refresh() {
    const box = document.getElementById("pictures");
    let status;
    try {
      status = await window.hc.getJSON("/api/v1/status");
    } catch (e) {
      return; // plots.js reports problems with the server
    }
    const name = box.dataset.experiment;
    const info = status.experiments[name];
    const pictures = info ? info.pictures : [];
    box.replaceChildren(window.hc.pictures(name, pictures, info && info.online, status.now));
    box.hidden = pictures.length === 0;
  }

  document.addEventListener("DOMContentLoaded", function () {
    refresh();
    window.setInterval(refresh, POLL_MS);
  });
})();
