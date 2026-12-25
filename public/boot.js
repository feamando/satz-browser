try {
  var t = localStorage.getItem("satz.ui.theme");
  if (t === "light" || t === "dark") {
    document.documentElement.setAttribute("data-theme", t);
  } else {
    document.documentElement.removeAttribute("data-theme");
  }
  var l = localStorage.getItem("satz.ui.layout");
  document.documentElement.setAttribute(
    "data-layout",
    l === "flush" ? "flush" : "floating"
  );
  var loc = localStorage.getItem("satz.ui.locale") || "en";
  var dir = localStorage.getItem("satz.ui.dir");
  document.documentElement.setAttribute("lang", loc);
  document.documentElement.setAttribute("dir", dir === "rtl" ? "rtl" : "ltr");
  var rw = Number(localStorage.getItem("satz.ui.railWidth"));
  if (Number.isFinite(rw) && rw >= 180 && rw <= 480) {
    document.documentElement.style.setProperty("--rail-w", Math.round(rw) + "px");
  }
  var aw = Number(localStorage.getItem("satz.ui.agentWidth"));
  if (Number.isFinite(aw) && aw >= 240 && aw <= 760) {
    document.documentElement.style.setProperty("--agent-w", Math.round(aw) + "px");
  }
} catch (_) {
  document.documentElement.setAttribute("data-layout", "floating");
}

// Prototype-pollution hardening for the Satz app UI only. This used to be Tauri's `freezePrototype`
// option, but Tauri injects that into every webview, including website tabs, where a frozen
// Object.prototype breaks real sites. boot.js is loaded only by the app's own index.html.
try {
  Object.freeze(Object.prototype);
} catch (_) {
  // Never block app start-up on hardening.
}
