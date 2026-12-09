// csrf.js — Sisipkan X-CSRF-Token otomatis ke fetch same-origin dan form POST.
(function () {
  function readToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? (meta.getAttribute("content") || "").trim() : "";
  }

  function isSameOrigin(input) {
    try {
      var raw = typeof input === "string" ? input : (input && input.url) || "";
      if (!raw || raw.charAt(0) === "/") return true;
      return new URL(raw, window.location.origin).origin === window.location.origin;
    } catch (_) {
      return false;
    }
  }

  if (typeof window.fetch === "function") {
    var nativeFetch = window.fetch.bind(window);
    window.fetch = function (input, init) {
      var opts = init ? Object.assign({}, init) : {};
      var method = String(opts.method || (input && input.method) || "GET").toUpperCase();
      if (["POST", "PUT", "PATCH", "DELETE"].indexOf(method) !== -1 && isSameOrigin(input)) {
        var token = readToken();
        if (token) {
          var headers = new Headers(opts.headers || (input instanceof Request ? input.headers : undefined));
          if (!headers.has("X-CSRF-Token")) {
            headers.set("X-CSRF-Token", token);
          }
          opts.headers = headers;
        }
      }
      return nativeFetch(input, opts);
    };
  }

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || form.tagName !== "FORM") return;
    if (String(form.getAttribute("method") || "get").toUpperCase() !== "POST") return;
    if (form.querySelector('input[name="csrf_token"]')) return;
    var token = readToken();
    if (!token) return;
    var hidden = document.createElement("input");
    hidden.type = "hidden";
    hidden.name = "csrf_token";
    hidden.value = token;
    form.appendChild(hidden);
  }, true);
})();
