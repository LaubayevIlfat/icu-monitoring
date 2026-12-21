#!/usr/bin/env python3
"""ИИ-соавтор для писателя: локальный запуск через API Claude с распаковкой RAR и 7z.

Страница открывается на http://127.0.0.1:8767. Запросы к модели идут через этот сервер.
Ключ API берётся из переменной окружения ANTHROPIC_API_KEY или из файла .env рядом с программой и в браузер не передаётся.
Тексты запросов и книг не сохраняются и не пишутся в журнал (только размеры).
Только стандартная библиотека Python 3.9+. Для .rar и .7z нужна программа 7-Zip (или tar с поддержкой libarchive, есть в Windows 10/11).
"""
import base64, json, os, shutil, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))


def load_env():
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8-sig"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ[k.strip()] = v.strip().strip('"').strip("'")


load_env()
API_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
BASE = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/")
PORT = int(os.environ.get("PORT", "8767"))
MAX_PROMPT_BYTES = int(os.environ.get("MAX_PROMPT_BYTES", "600000"))
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "8000"))
MAX_ARCHIVE_MB = int(os.environ.get("MAX_ARCHIVE_MB", "300"))
MODELS = {
    "complex": os.environ.get("MODEL_COMPLEX", "claude-opus-5-5"),
    "default": os.environ.get("MODEL_DEFAULT", "claude-sonnet-5-5"),
    "quick": os.environ.get("MODEL_QUICK", "claude-haiku-5-5"),
}
PAGE = os.path.join(HERE, "page.html")
LOCK = threading.Lock()
JOBS = {}
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(HERE, "data")
SAFE_ID = __import__("re").compile(r"^[A-Za-z0-9_-]{1,64}$")


def book_path(bid):
    return os.path.join(DATA_DIR, "books", bid + ".json") if SAFE_ID.match(bid or "") else None


def atomic_write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
STATS = {"requests": 0, "in_bytes": 0, "out_chars": 0}
OK_EXT = (".txt", ".md", ".docx", ".fb2", ".epub", ".pdf", ".zip", ".djvu", ".djv", ".mobi", ".azw", ".azw3", ".prc")
MAX_OCR_SEC = int(os.environ.get("MAX_OCR_SEC", "3600"))


def write_env_key(key):
    p = os.path.join(HERE, ".env")
    lines = open(p, encoding="utf-8-sig").read().splitlines() if os.path.exists(p) else []
    out, done = [], False
    for ln in lines:
        if ln.strip().startswith("ANTHROPIC_API_KEY") and "=" in ln:
            if not done:
                out.append("ANTHROPIC_API_KEY=" + key)
                done = True
        else:
            out.append(ln)
    if not done:
        out.insert(0, "ANTHROPIC_API_KEY=" + key)
    with open(p, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    os.environ["ANTHROPIC_API_KEY"] = key


# ---------- распаковка ----------
def find_unpacker():
    """Возвращает (вид, путь). 7-Zip надёжнее всего, запасной вариант: tar на libarchive (bsdtar)."""
    for n in ("7z", "7zz", "7za", "7zr"):
        p = shutil.which(n)
        if p:
            return "7z", p
    for p in (r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe", "/Applications/7z", "/opt/homebrew/bin/7zz", "/usr/local/bin/7zz"):
        if os.path.exists(p):
            return "7z", p
    for n in ("bsdtar", "tar"):
        p = shutil.which(n)
        if p:
            try:
                out = subprocess.run([p, "--version"], capture_output=True, text=True, timeout=10).stdout.lower()
            except Exception:
                continue
            if "bsdtar" in out or "libarchive" in out:
                return "tar", p
    return None, None


UNPACKER = find_unpacker()


def unpack(data, filename, password):
    """Возвращает dict: {'files': [{'name','b64'}], 'skipped': n} или {'error','message'}."""
    kind, tool = UNPACKER
    if not tool:
        return {"error": "no_tool", "message": "Для .rar и .7z нужна бесплатная программа 7-Zip (7-zip.org). Установите её и перезапустите программу."}
    if len(data) > MAX_ARCHIVE_MB * 1024 * 1024:
        return {"error": "too_big", "message": "Архив больше %d МБ." % MAX_ARCHIVE_MB}
    tmp = tempfile.mkdtemp(prefix="soavtor-")
    try:
        ext = os.path.splitext(filename)[1].lower() or ".bin"
        src = os.path.join(tmp, "in" + ext)
        out = os.path.join(tmp, "out")
        os.makedirs(out)
        with open(src, "wb") as f:
            f.write(data)
        if kind == "7z":
            cmd = [tool, "x", "-y", "-bd", "-o" + out, ("-p" + password) if password else "-p-", src]
            if not password:
                cmd = [tool, "x", "-y", "-bd", "-o" + out, src]
        else:
            cmd = [tool, "-xf", src, "-C", out]
        try:
            r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
        except subprocess.TimeoutExpired:
            return {"error": "timeout", "message": "Распаковка заняла слишком долго."}
        text = (r.stdout + r.stderr).decode("utf-8", "replace").lower()
        if r.returncode != 0:
            if "password" in text or "encrypted" in text or "wrong" in text and "pass" in text:
                return {"error": "password", "message": "Архив защищён паролем."}
            return {"error": "bad_archive", "message": "Не удалось распаковать архив (%s)." % (text.strip().splitlines()[-1][:120] if text.strip() else "ошибка %d" % r.returncode)}
        files, skipped, total = [], 0, 0
        base = os.path.realpath(out)
        for root, _, names in os.walk(out):
            for n in sorted(names):
                path = os.path.join(root, n)
                real = os.path.realpath(path)
                rel = os.path.relpath(path, out)
                if not real.startswith(base + os.sep):
                    continue
                if n.startswith(".") or "__MACOSX" in rel or not n.lower().endswith(OK_EXT):
                    skipped += 1
                    continue
                size = os.path.getsize(path)
                total += size
                if total > MAX_ARCHIVE_MB * 1024 * 1024 * 2:
                    return {"error": "too_big", "message": "Содержимое архива слишком велико."}
                with open(path, "rb") as f:
                    files.append({"name": rel.replace("\\", "/"), "b64": base64.b64encode(f.read()).decode("ascii")})
                if len(files) >= 300:
                    break
        return {"files": files, "skipped": skipped}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------- DjVu ----------
def find_tool(names, extra=()):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    for p in extra:
        if os.path.exists(p):
            return p
    return None


PF = [r"C:\Program Files", r"C:\Program Files (x86)"]
DJVUTXT = find_tool(["djvutxt"], [d + r"\DjVuLibre\djvutxt.exe" for d in PF])
DDJVU = find_tool(["ddjvu"], [d + r"\DjVuLibre\ddjvu.exe" for d in PF])
DJVUSED = find_tool(["djvused"], [d + r"\DjVuLibre\djvused.exe" for d in PF])
TESSERACT = find_tool(["tesseract"], [d + r"\Tesseract-OCR\tesseract.exe" for d in PF] + ["/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract"])


def reflow(text):
    """Склеивает строки в абзацы: перенос после предложения и короткой строки, реплики с тире начинаются с новой строки."""
    import re
    paras, cur, prev = [], "", ""
    for page in text.split("\f"):
        lines = [re.sub(r"\s+", " ", l).strip() for l in page.splitlines()]
        lines = [l for l in lines if l and not re.fullmatch(r"\d{1,4}", l)]
        mx = max([len(l) for l in lines] or [1])
        for t in lines:
            dash = bool(re.match(r"^[—–]\s?", t))
            if cur and (dash or (re.search(r"[.!?…»”)]$", prev) and len(prev) < 0.7 * mx)):
                paras.append(cur)
                cur = ""
            if not cur:
                cur = t
            elif re.search(r"[а-яa-z]-$", cur, re.I) and re.match(r"^[а-яa-z]", t, re.I):
                cur = cur[:-1] + t
            else:
                cur += " " + t
            prev = t
    if cur:
        paras.append(cur)
    return "\n\n".join(paras)


def read_djvu(data, progress=lambda m: None):
    """Сначала берётся готовый текстовый слой (djvutxt). Если его нет, скан распознаётся программой Tesseract (долго)."""
    if not DJVUTXT:
        return {"error": "no_tool", "message": "Для DjVu нужна бесплатная программа DjVuLibre (djvu.sourceforge.net). Установите её и перезапустите программу."}
    tmp = tempfile.mkdtemp(prefix="soavtor-")
    try:
        src = os.path.join(tmp, "in.djvu")
        with open(src, "wb") as f:
            f.write(data)
        progress("Читаю текстовый слой DjVu…")
        r = subprocess.run([DJVUTXT, src], capture_output=True, timeout=600)
        text = r.stdout.decode("utf-8", "replace")
        if r.returncode != 0 and not text.strip():
            err = r.stderr.decode("utf-8", "replace").strip().splitlines()
            return {"error": "bad_djvu", "message": "DjVuLibre не смогла открыть файл (%s). Возможно, он повреждён или это «индексный» DjVu из нескольких файлов." % (err[-1][:120] if err else "ошибка %d" % r.returncode)}
        if len(text.replace("\f", "").strip()) >= 200:
            return {"text": reflow(text), "ocr": False}
        if not (DDJVU and DJVUSED and TESSERACT):
            return {"error": "no_text", "message": "В файле DjVu нет текстового слоя (это скан). Для распознавания установите DjVuLibre и Tesseract OCR с русским языком (см. README.md), либо возьмите книгу в другом формате."}
        lr = subprocess.run([TESSERACT, "--list-langs"], capture_output=True)
        langs = (lr.stdout + lr.stderr).decode("utf-8", "replace")
        lang = "rus+eng" if "rus" in langs and "eng" in langs else ("rus" if "rus" in langs else "")
        if not lang:
            return {"error": "no_lang", "message": "В Tesseract нет русского языка. Установите rus.traineddata (см. README.md)."}
        try:
            n = int(subprocess.run([DJVUSED, src, "-e", "n"], capture_output=True, text=True).stdout.strip() or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {"error": "bad_djvu", "message": "Не удалось определить число страниц DjVu."}
        t0, parts, done = time.time(), [], 0
        sys.stderr.write("DjVu без текстового слоя: распознаю %d стр. (это долго)\n" % n)
        progress("В файле нет текстового слоя, распознаю %d стр. Это долго." % n)
        for i in range(1, n + 1):
            if time.time() - t0 > MAX_OCR_SEC:
                break
            img = None
            for fmt, ext in (("tiff", "tif"), ("pnm", "pnm")):
                cand = os.path.join(tmp, "p%d.%s" % (i, ext))
                subprocess.run([DDJVU, "-format=" + fmt, "-page=%d" % i, src, cand], capture_output=True, timeout=300)
                if os.path.exists(cand) and os.path.getsize(cand) > 0:
                    img = cand
                    break
            if img:
                o = subprocess.run([TESSERACT, img, "stdout", "-l", lang], capture_output=True, timeout=300)
                parts.append(o.stdout.decode("utf-8", "replace"))
                os.remove(img)
            done = i
            progress("Распознаю скан DjVu: %d из %d стр." % (i, n))
            if i % 10 == 0 or i == n:
                sys.stderr.write("  распознано %d из %d стр.\n" % (i, n))
        res = {"text": reflow("\f".join(parts)), "ocr": True}
        if done < n:
            res["note"] = "Распознано %d из %d страниц: вышло время (MAX_OCR_SEC)." % (done, n)
        if len(res["text"]) < 200:
            return {"error": "no_text", "message": "Распознать текст не удалось."}
        return res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------- страница ----------
def page_html():
    html = open(PAGE, encoding="utf-8").read()
    shim = open(os.path.join(HERE, "shim.js"), encoding="utf-8").read().replace("__MAX_PROMPT_BYTES__", str(MAX_PROMPT_BYTES))
    tag = "<script>" + shim + "</script>"
    i = html.find("<script")
    return (html[:i] + tag + html[i:]) if i >= 0 else (tag + html)


def classify(status, body):
    msg = ""
    try:
        msg = json.loads(body).get("error", {}).get("message", "")
    except Exception:
        msg = body[:200] if isinstance(body, str) else ""
    low = msg.lower()
    if status == 413 or "too long" in low or "too large" in low or ("exceed" in low and "token" in low):
        return "prompt_too_large", msg
    if status == 429:
        return "rate_limited", msg
    if status in (401, 403):
        return "not_granted", "Ключ API не принят или нет доступа к модели: " + msg
    if status == 400 and "credit" in low:
        return "not_granted", "Недостаточно средств на счёте API: " + msg
    return "api_error", "ответ API %s: %s" % (status, msg)


def to_messages(inp):
    if isinstance(inp, str):
        return [{"role": "user", "content": inp}]
    msgs = []
    for m in inp:
        role = "assistant" if m.get("role") == "assistant" else "user"
        c = str(m.get("content", ""))
        if msgs and msgs[-1]["role"] == role:
            msgs[-1]["content"] += "\n\n" + c
        else:
            msgs.append({"role": role, "content": c})
    if msgs and msgs[-1]["role"] != "user":
        msgs.append({"role": "user", "content": "Продолжай."})
    return msgs


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            try:
                self._send(200, page_html())
            except Exception as e:
                self._send(500, "Не удалось открыть страницу: %s" % e, "text/plain; charset=utf-8")
        elif path == "/api/backup":
            books = []
            bdir = os.path.join(DATA_DIR, "books")
            if os.path.isdir(bdir):
                for fn in sorted(os.listdir(bdir)):
                    if fn.endswith(".json"):
                        books.append({"id": fn[:-5], "size": os.path.getsize(os.path.join(bdir, fn))})
            self._send(200, json.dumps({"dir": DATA_DIR, "books": books, "state": os.path.exists(os.path.join(DATA_DIR, "state.json"))}, ensure_ascii=False), "application/json; charset=utf-8")
        elif path == "/api/backup/book":
            from urllib.parse import parse_qs, urlparse
            bp = book_path(parse_qs(urlparse(self.path).query).get("id", [""])[0])
            if not bp or not os.path.exists(bp):
                return self._send(404, "{}", "application/json")
            self._send(200, open(bp, "rb").read(), "application/json; charset=utf-8")
        elif path == "/api/backup/state":
            sp = os.path.join(DATA_DIR, "state.json")
            if not os.path.exists(sp):
                return self._send(404, "{}", "application/json")
            self._send(200, open(sp, "rb").read(), "application/json; charset=utf-8")
        elif path == "/api/djvu":
            from urllib.parse import parse_qs, urlparse
            jid = parse_qs(urlparse(self.path).query).get("job", [""])[0]
            job = JOBS.get(jid)
            if not job:
                return self._send(404, json.dumps({"error": "no_job"}), "application/json")
            out = {"state": job["state"], "msg": job["msg"]}
            if job["state"] == "done":
                out["result"] = job["result"]
                JOBS.pop(jid, None)
            self._send(200, json.dumps(out, ensure_ascii=False), "application/json; charset=utf-8")
        elif path == "/api/status":
            self._send(200, json.dumps({"key": bool(API_KEY), "models": MODELS, "unpacker": UNPACKER[1], "stats": STATS}), "application/json")
        else:
            self._send(404, "not found", "text/plain; charset=utf-8")

    def _line(self, obj):
        self.wfile.write(json.dumps(obj, ensure_ascii=False).encode("utf-8") + b"\n")
        self.wfile.flush()

    def do_POST(self):
        if self.path == "/api/unpack":
            return self.unpack_req()
        if self.path == "/api/key":
            return self.key_req()
        if self.path == "/api/djvu":
            return self.djvu_req()
        if self.path.startswith("/api/backup/"):
            return self.backup_req()
        if self.path != "/api/sample":
            return self._send(404, "not found", "text/plain; charset=utf-8")
        self.sample_req()

    def key_req(self):
        """Сохраняет ключ в .env рядом с программой, проверяет его пробным запросом. Сам ключ в ответ не возвращается."""
        global API_KEY
        n = int(self.headers.get("Content-Length") or 0)
        try:
            req = json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return self._send(400, json.dumps({"ok": False, "message": "непонятный запрос"}), "application/json; charset=utf-8")
        key = str(req.get("key", "")).strip()
        if req.get("clear"):
            key = ""
        if key and (len(key) < 20 or any(c.isspace() for c in key)):
            return self._send(200, json.dumps({"ok": False, "message": "Это не похоже на ключ API: он длинный, без пробелов, начинается с sk-ant-"}), "application/json; charset=utf-8")
        old = API_KEY
        API_KEY = key
        result = {"ok": True, "key": bool(key), "message": "Ключ удалён." if not key else ""}
        if key:
            try:
                r = urllib.request.Request(BASE + "/v1/messages", method="POST", data=json.dumps({"model": MODELS["default"], "max_tokens": 1, "messages": [{"role": "user", "content": "ок"}]}).encode("utf-8"),
                                           headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
                urllib.request.urlopen(r, timeout=60).read()
                result["message"] = "Ключ принят и сохранён в файле .env."
            except urllib.error.HTTPError as e:
                code, msg = classify(e.code, e.read().decode("utf-8", "replace"))
                if code in ("not_granted",) and e.code in (401, 403):
                    API_KEY = old
                    return self._send(200, json.dumps({"ok": False, "message": msg}, ensure_ascii=False), "application/json; charset=utf-8")
                result["message"] = "Ключ сохранён, но пробный запрос не прошёл (%s). Проверьте остаток на счёте API." % msg
            except Exception as e:
                result["message"] = "Ключ сохранён, но связаться с API не удалось: %s" % e
        try:
            write_env_key(key)
        except Exception as e:
            result["message"] += " Не удалось записать .env (%s): ключ действует до закрытия программы." % e
        self._send(200, json.dumps(result, ensure_ascii=False), "application/json; charset=utf-8")

    def backup_req(self):
        """Автосохранение: книги и состояние пишутся в папку data рядом с программой. Тексты в журнал не попадают."""
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        try:
            what = self.path.split("?")[0].rsplit("/", 1)[-1]
            if what == "state":
                json.loads(raw.decode("utf-8"))
                atomic_write(os.path.join(DATA_DIR, "state.json"), raw)
            elif what == "book":
                b = json.loads(raw.decode("utf-8"))
                bp = book_path(str(b.get("id", "")))
                if not bp or not isinstance(b.get("chunks"), list):
                    return self._send(400, '{"ok":false}', "application/json")
                atomic_write(bp, raw)
            elif what == "delete":
                bp = book_path(str(json.loads(raw.decode("utf-8")).get("id", "")))
                if bp and os.path.exists(bp):
                    os.remove(bp)
            else:
                return self._send(404, '{"ok":false}', "application/json")
            self._send(200, '{"ok":true}', "application/json")
        except Exception as e:
            sys.stderr.write("автосохранение не удалось: %s\n" % e)
            self._send(500, json.dumps({"ok": False, "message": str(e)}), "application/json")

    def djvu_req(self):
        """Чтение DjVu идёт в фоне: страница опрашивает ход работы, поэтому долгое распознавание не обрывается по тайм-ауту."""
        n = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(n)
        jid = "j%d" % int(time.time() * 1000)
        job = {"state": "running", "msg": "Принято, начинаю…"}
        JOBS[jid] = job

        def work():
            try:
                res = read_djvu(data, lambda m: job.__setitem__("msg", m))
            except subprocess.TimeoutExpired:
                res = {"error": "timeout", "message": "Чтение DjVu заняло слишком долго."}
            except Exception as e:
                res = {"error": "failed", "message": "Ошибка чтения DjVu: %s" % e}
            sys.stderr.write("djvu: %d КБ, %s\n" % (len(data) // 1024, res.get("error") or ("распознано" if res.get("ocr") else "текстовый слой")))
            job["result"] = res
            job["state"] = "done"
        threading.Thread(target=work, daemon=True).start()
        self._send(200, json.dumps({"job": jid}), "application/json")

    def unpack_req(self):
        n = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(n)
        from urllib.parse import unquote
        name = unquote(self.headers.get("X-Filename", "archive.bin"))
        pw = unquote(self.headers.get("X-Password", ""))
        try:
            res = unpack(data, name, pw)
        except Exception as e:
            res = {"error": "failed", "message": "Ошибка распаковки: %s" % e}
        sys.stderr.write("архив: %s, %d КБ, %s\n" % (os.path.splitext(name)[1], len(data) // 1024, res.get("error") or "%d файлов" % len(res["files"])))
        self._send(200, json.dumps(res, ensure_ascii=False), "application/json; charset=utf-8")

    def sample_req(self):
        n = int(self.headers.get("Content-Length") or 0)
        req = json.loads(self.rfile.read(n).decode("utf-8"))
        messages, tier = to_messages(req.get("input", "")), req.get("tier", "default")
        model = MODELS.get(tier, MODELS["default"])
        size = sum(len(m["content"].encode("utf-8")) for m in messages)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError):
            return
        self.close_connection = True
        if not API_KEY:
            return self._line({"error": "not_granted", "message": "Не задан ключ API: впишите ANTHROPIC_API_KEY в файл .env (см. README.md)"})
        if size > MAX_PROMPT_BYTES:
            return self._line({"error": "prompt_too_large", "message": "Запрос слишком велик (%d КБ). Отметьте меньше глав или книг." % (size // 1024)})
        body = json.dumps({"model": model, "max_tokens": MAX_OUTPUT_TOKENS, "stream": True, "messages": messages}).encode("utf-8")
        r = urllib.request.Request(BASE + "/v1/messages", data=body, method="POST", headers={
            "x-api-key": API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        t0, out_chars, stop = time.time(), 0, ""
        try:
            with urllib.request.urlopen(r, timeout=900) as resp:
                self._line({"meta": {"tier": tier, "model": model}})
                ev = ""
                for raw in resp:
                    line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if line.startswith("event:"):
                        ev = line[6:].strip()
                    elif line.startswith("data:"):
                        try:
                            d = json.loads(line[5:].strip())
                        except Exception:
                            continue
                        if ev == "content_block_delta" and d.get("delta", {}).get("type") == "text_delta":
                            t = d["delta"].get("text", "")
                            out_chars += len(t)
                            self._line({"t": t})
                        elif ev == "message_delta":
                            stop = d.get("delta", {}).get("stop_reason") or stop
                        elif ev == "error":
                            et = d.get("error", {}).get("type", "")
                            return self._line({"error": "rate_limited" if "rate" in et else "overloaded", "message": d.get("error", {}).get("message", et)})
            if stop == "max_tokens":
                self._line({"truncated": True})
            elif stop == "refusal":
                self._line({"t": "\n\n[Claude отказался продолжать этот ответ.]"})
        except urllib.error.HTTPError as e:
            code, msg = classify(e.code, e.read().decode("utf-8", "replace"))
            try:
                self._line({"error": code, "message": msg})
            except Exception:
                pass
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            try:
                self._line({"error": "network", "message": "нет связи с API: %s" % e})
            except Exception:
                pass
        finally:
            with LOCK:
                STATS["requests"] += 1
                STATS["in_bytes"] += size
                STATS["out_chars"] += out_chars
            sys.stderr.write("запрос: %s, вход %d КБ, ответ %d знаков, %.0f с, остановка: %s\n" % (model, size // 1024, out_chars, time.time() - t0, stop or "-"))


def main():
    if not API_KEY:
        sys.stderr.write("ВНИМАНИЕ: ключ API не задан. Создайте файл .env со строкой ANTHROPIC_API_KEY=... (см. README.md)\n")
    sys.stderr.write("Распаковка .rar/.7z: %s\n" % (UNPACKER[1] if UNPACKER[1] else "НЕ НАЙДЕНА (установите 7-Zip с 7-zip.org)"))
    sys.stderr.write("DjVu (текстовый слой): %s; распознавание сканов: %s\n" % (DJVUTXT or "НЕ НАЙДЕНО (DjVuLibre)", "есть" if (TESSERACT and DDJVU and DJVUSED) else "нет (нужны DjVuLibre и Tesseract)"))
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    sys.stderr.write("Автосохранение книг и канона: папка %s\n" % DATA_DIR)
    sys.stderr.write("Страница: http://127.0.0.1:%d  (остановка: Ctrl+C)\nМодели: %s\n" % (PORT, MODELS))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
