#!/usr/bin/env python3
"""Имитация API Claude (потоковый ответ) для проверки локального сервера без ключа и расходов. Запуск: python3 local/fake_anthropic.py"""
import json, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CANNED = "Вариант 1: «Пропущу, но только до рассвета», — сказал Асан.\nВариант 2: — До рассвета, не дольше.\n"


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        req = json.loads(self.rfile.read(n))
        size = sum(len(m["content"].encode("utf-8")) for m in req["messages"])
        if not (self.headers.get("x-api-key") or "").startswith("test"):
            return self._json(401, {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}})
        if size > int(sys.argv[1] if len(sys.argv) > 1 else 10**9):
            return self._json(400, {"type": "error", "error": {"type": "invalid_request_error", "message": "prompt is too long: 250000 tokens > 200000 maximum"}})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        def ev(name, d):
            self.wfile.write(("event: %s\ndata: %s\n\n" % (name, json.dumps(d, ensure_ascii=False))).encode("utf-8")); self.wfile.flush()
        ev("message_start", {"type": "message_start", "message": {"model": req["model"], "usage": {"input_tokens": 1}}})
        ev("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
        last = req["messages"][-1]["content"]
        canned = CANNED
        if "### Кратко" in last:
            canned = "### Кратко\nАсан ведёт караван.\n### Герои\nАсан: молчит.\n### Время и место\nПеревал, осень.\n### Сцены\n- Переход, действие.\n### Факты для канона\n- Асан хромает на левую ногу\n- Перевал закрывается в ноябре\n### Правки\n1. Где: «шёл через перевал»; что не так: повтор; предлагаю: заменить; важность: низкая.\n"
        elif "Сквозной разбор" in last or "сквозной разбор" in last:
            canned = "## О чём книга и общая арка\nКараван идёт через перевал.\n## Главные правки\n1. Глава 2: убрать повтор.\n"
        elif "JSON-объект" in last:
            canned = json.dumps({"title": "Перевал, исторический роман", "when": "Семиречье, 1880-е", "pov": "Третье лицо, прошедшее время", "tone": "Сдержанный, короткие фразы", "reader": "", "chars": "Асан, 34 года, проводник, говорит скупо\nМарфа, 28 лет, дочь переселенца", "plot": "Асан ведёт караван через перевал.", "struct": "", "lang": "Русский, современная орфография"}, ensure_ascii=False)
        elif "JSON-массив" in last:
            import re
            m = re.search(r"\((\d+) из (\d+)\):", last)
            canned = json.dumps(["Асан хромает на левую ногу", "Марфа родом из Верного", "Часть %s: перевал закрывается в ноябре" % (m.group(1) if m else "1")], ensure_ascii=False)
        for i in range(0, len(canned), 40):
            ev("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": canned[i:i + 40]}})
        ev("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 50}})
        ev("message_stop", {"type": "message_stop"})

    def _json(self, code, obj):
        b = json.dumps(obj).encode("utf-8")
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


ThreadingHTTPServer(("127.0.0.1", 9912), H).serve_forever()
