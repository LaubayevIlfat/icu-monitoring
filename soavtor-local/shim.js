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

  // Автосохранение в папку data рядом с программой (с задержкой, чтобы не писать файл на каждое нажатие клавиши)
  var bTimers = {}, sTimer = null;
  function post(path, body) { return fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: body }).catch(function () {}); }
  window.SOAVTOR_LOCAL = {
    backupBook: function (b) {
      clearTimeout(bTimers[b.id]);
      bTimers[b.id] = setTimeout(function () { post("/api/backup/book", JSON.stringify(b)); }, 2500);
    },
    backupDelete: function (id) { clearTimeout(bTimers[id]); post("/api/backup/delete", JSON.stringify({ id: id })); },
    backupState: function (get) {
      clearTimeout(sTimer);
      sTimer = setTimeout(function () { post("/api/backup/state", JSON.stringify(get())); }, 3000);
    },
    backupList: async function () { try { return await (await fetch("/api/backup")).json(); } catch (e) { return null; } },
    backupGet: async function (id) { try { return await (await fetch("/api/backup/book?id=" + encodeURIComponent(id))).json(); } catch (e) { return null; } },
    backupLoadState: async function () { try { var r = await fetch("/api/backup/state"); return r.ok ? await r.json() : null; } catch (e) { return null; } },
    djvu: async function (file, onProgress) {
      var start;
      try { start = await (await fetch("/api/djvu", { method: "POST", body: file })).json(); }
      catch (e) { return { error: "network", message: "нет связи с локальным сервером" }; }
      if (!start.job) return { error: "bad_response", message: "сервер не принял файл" };
      for (;;) {
        await new Promise(function (r) { setTimeout(r, 1500); });
        var st;
        try { st = await (await fetch("/api/djvu?job=" + start.job)).json(); }
        catch (e) { return { error: "network", message: "потеряна связь с локальным сервером" }; }
        if (st.error) return { error: st.error, message: "задача не найдена: перезапустите программу" };
        if (st.state === "done") return st.result;
        if (onProgress) onProgress(st.msg);
      }
    },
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

  /* Панель «Ключ API»: ввод ключа прямо на странице, без правки файла .env */
  function keyPanel() {
    var css = document.createElement("style");
    css.textContent = "#kp-btn{position:fixed;right:max(12px,env(safe-area-inset-right,0px));bottom:12px;z-index:9999;font:13px system-ui,sans-serif;padding:7px 12px;border-radius:18px;border:1px solid #8a98a5;background:#fff;color:#1c2630;cursor:pointer;box-shadow:0 1px 6px rgba(0,0,0,.2)}" +
      "#kp-btn.bad{background:#fbe4df;border-color:#a8321f;color:#a8321f}#kp-btn.ok::before{content:'';display:inline-block;width:8px;height:8px;border-radius:4px;background:#1f7a45;margin-right:6px}" +
      "#kp-box{position:fixed;right:12px;bottom:56px;z-index:9999;width:min(360px,calc(100vw - 24px));background:#fff;color:#1c2630;border:1px solid #8a98a5;border-radius:10px;padding:12px;font:14px/1.4 system-ui,sans-serif;box-shadow:0 4px 18px rgba(0,0,0,.25)}" +
      "#kp-box input{width:100%;box-sizing:border-box;padding:7px 9px;margin:6px 0;border:1px solid #8a98a5;border-radius:6px;font:14px monospace}#kp-box button{padding:6px 11px;border-radius:6px;border:1px solid #8a98a5;background:#fff;cursor:pointer;margin-right:6px}" +
      "#kp-box button.p{background:#1d6a73;color:#fff;border-color:#1d6a73}#kp-msg{margin-top:6px;font-size:13px}";
    document.head.appendChild(css);
    var btn = document.createElement("button"); btn.id = "kp-btn"; btn.type = "button"; btn.textContent = "Ключ API";
    var box = document.createElement("div"); box.id = "kp-box"; box.hidden = true;
    box.innerHTML = '<b>Ключ API Claude</b><div style="font-size:13px;color:#5d6b78">Создайте ключ в консоли platform.claude.com (Settings, API keys). Он сохранится в файле .env на этом компьютере и никуда, кроме API Claude, не уходит.</div>' +
      '<input id="kp-in" type="password" autocomplete="off" placeholder="sk-ant-..."><div><button class="p" id="kp-save" type="button">Сохранить и проверить</button><button id="kp-clear" type="button">Удалить ключ</button></div><div id="kp-msg"></div>';
    document.body.appendChild(btn); document.body.appendChild(box);
    var msg = box.querySelector("#kp-msg"), inp = box.querySelector("#kp-in");
    function status() {
      fetch("/api/status").then(function (r) { return r.json(); }).then(function (j) {
        btn.className = j.key ? "ok" : "bad"; btn.textContent = j.key ? "Ключ API: задан" : "Ключ API: не задан";
        if (!j.key && !window.__kpOpened) { window.__kpOpened = true; box.hidden = false; }
      }).catch(function () {});
    }
    function post(body) {
      msg.textContent = "Проверяю…";
      return fetch("/api/key", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
        .then(function (r) { return r.json(); }).then(function (j) { msg.textContent = j.message || ""; msg.style.color = j.ok ? "#1f7a45" : "#a8321f"; if (j.ok) inp.value = ""; status(); })
        .catch(function () { msg.textContent = "нет связи с локальным сервером"; msg.style.color = "#a8321f"; });
    }
    btn.onclick = function () { box.hidden = !box.hidden; };
    box.querySelector("#kp-save").onclick = function () { if (inp.value.trim()) post({ key: inp.value.trim() }); else { msg.textContent = "Вставьте ключ."; msg.style.color = "#a8321f"; } };
    box.querySelector("#kp-clear").onclick = function () { post({ clear: true }); };
    status();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", keyPanel); else keyPanel();
})();
