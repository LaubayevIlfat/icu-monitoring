/* Подмена возможностей Claude Artifact для локального запуска: sample, sample.json, downloads и распаковка архивов. */
(function () {
  function mkErr(code, message) { var e = new Error(message || code); e.code = code; return e; }
  var LIMITS = { maxPromptBytes: __MAX_PROMPT_BYTES__, webSearch: false, images: false };

  async function sample(input, opts) {
    opts = opts || {};
    var ctrl = new AbortController();
    if (opts.signal) {
      if (opts.signal.aborted) throw mkErr("cancelled", "Остановлено");
      opts.signal.addEventListener("abort", function () { ctrl.abort(); });
    }
    var resp;
    try {
      resp = await fetch("/api/sample", {
        method: "POST", headers: { "Content-Type": "application/json" }, signal: ctrl.signal,
        body: JSON.stringify({ input: input, tier: opts.modelTier || "default" })
      });
    } catch (e) {
      if (ctrl.signal.aborted) throw mkErr("cancelled", "Остановлено");
      throw mkErr("network", "нет связи с локальным сервером (он запущен?)");
    }
    if (!resp.ok || !resp.body) throw mkErr("server", "локальный сервер ответил кодом " + resp.status);
    var reader = resp.body.getReader(), dec = new TextDecoder("utf-8"), buf = "", text = "", err = null, truncated = false;
    var last = 0, timer = null, finished = false;
    function fire() { last = Date.now(); try { opts.onText({ text: text }); } catch (e) {} }
    function push() {
      if (typeof opts.onText !== "function" || finished) return;
      var now = Date.now();
      if (now - last >= 200) fire();
      else if (!timer) timer = setTimeout(function () { timer = null; if (!finished) fire(); }, 200 - (now - last));
    }
    function stop() { finished = true; if (timer) { clearTimeout(timer); timer = null; } }
    function handle(line) {
      if (!line.trim()) return;
      var m; try { m = JSON.parse(line); } catch (e) { return; }
      if (m.t) { text += m.t; push(); }
      else if (m.truncated) truncated = true;
      else if (m.error) err = m;
    }
    try {
      for (;;) {
        var r = await reader.read();
        if (r.done) break;
        buf += dec.decode(r.value, { stream: true });
        var i;
        while ((i = buf.indexOf("\n")) >= 0) { handle(buf.slice(0, i)); buf = buf.slice(i + 1); }
      }
      buf += dec.decode(); handle(buf); stop();
    } catch (e) {
      stop();
      if (ctrl.signal.aborted) throw mkErr("cancelled", "Остановлено");
      throw mkErr("network", "соединение с локальным сервером прервано");
    }
    if (err) { var ee = mkErr(err.error, err.message || err.error); ee.text = text; throw ee; }
    return { text: text, truncated: truncated };
  }
  sample.limits = async function () { return LIMITS; };
  sample.json = async function (input, opts) {
    var r = await sample(input, opts), t = (r.text || "").replace(/```(?:json)?/gi, "");
    var a = t.search(/[\[{]/); if (a < 0) throw mkErr("invalid_json", "ответ не содержит JSON");
    var close = t[a] === "[" ? "]" : "}", b = t.lastIndexOf(close);
    try { return JSON.parse(t.slice(a, b + 1)); } catch (e) { throw mkErr("invalid_json", "ответ не удалось разобрать как JSON"); }
  };

  var downloads = {
    save: async function (o) {
      var data = o.data, isJson = /\.json$/i.test(o.filename || "");
      var blob = new Blob([data], { type: isJson ? "application/json;charset=utf-8" : (typeof data === "string" ? "text/plain;charset=utf-8" : "application/octet-stream") });
      var a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = o.filename; document.body.appendChild(a); a.click();
      setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 1500);
      return { status: "saved" };
    }
  };

  window.SOAVTOR_LOCAL = {
    unpack: async function (file, password) {
      var resp;
      try {
        resp = await fetch("/api/unpack", { method: "POST", body: file, headers: { "X-Filename": encodeURIComponent(file.name), "X-Password": encodeURIComponent(password || "") } });
      } catch (e) { return { error: "network", message: "нет связи с локальным сервером" }; }
      try { return await resp.json(); } catch (e) { return { error: "bad_response", message: "сервер вернул непонятный ответ" }; }
    }
  };

  window.claude = { use: async function (name) {
    if (name === "sample") return sample;
    if (name === "downloads") return downloads;
    return null;
  } };
})();
