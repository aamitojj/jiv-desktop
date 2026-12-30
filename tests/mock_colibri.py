"""Mock Colibri server for Jiv tests. Mimics the documented behaviour of Colibri's OpenAI-compatible API (docs/api.md, c/openai_server.py):
Server: colibri header, GET /health (200 ok / 503 loading), GET /v1/models (one model, owned_by colibri), POST /v1/chat/completions (JSON or SSE),
optional bearer key, reasoning_content deltas, tool calls, slow first token, errors. Behaviour is switched with env MOCK_COLI_* or POST /_mock."""
import json, os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

S = {"model": os.environ.get("MOCK_COLI_MODEL", "glm-5.2-colibri"), "key": os.environ.get("MOCK_COLI_KEY", ""),
     "loading": os.environ.get("MOCK_COLI_LOADING") == "1", "first_delay": float(os.environ.get("MOCK_COLI_DELAY", "0")),
     "mode": os.environ.get("MOCK_COLI_MODE", "ok"), "calls": 0, "tools_ok": os.environ.get("MOCK_COLI_TOOLS", "1") == "1", "server_header": True}

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "colibri"
    sys_version = ""
    def log_message(self, *a): pass
    def _send(self, code, obj, extra=None):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)
    def _authed(self):
        if not S["key"]: return True
        return self.headers.get("Authorization", "") == "Bearer " + S["key"]
    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/_state": return self._send(200, S)
        if p == "/health":
            if S["loading"]: return self._send(503, {"status": "restarting"}, {"Retry-After": "5"})
            return self._send(200, {"status": "ok", "arch": "glm"})
        if p == "/v1/models":
            if not self._authed(): return self._send(401, {"error": {"message": "Invalid or missing API key.", "code": "invalid_api_key"}})
            return self._send(200, {"object": "list", "data": [{"id": S["model"], "object": "model", "created": 1, "owned_by": "colibri", "capabilities": ["chat"]}]})
        return self._send(404, {"error": {"message": "Not found."}})
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/_mock":
            S.update(body); return self._send(200, S)
        if self.path != "/v1/chat/completions": return self._send(404, {"error": {"message": "Not found."}})
        if not self._authed(): return self._send(401, {"error": {"message": "Invalid or missing API key."}})
        S["calls"] += 1
        if S["loading"]: return self._send(503, {"error": {"message": "engine restarting"}})
        if body.get("tools") and not S["tools_ok"]:
            return self._send(400, {"error": {"message": "tools are not supported by this engine"}})
        mode = S["mode"]
        if mode == "500": return self._send(500, {"error": {"message": "engine_error"}})
        if mode == "refuse": text = "I'm sorry, but I can't help with that request."
        elif mode == "adultrefuse": text = "I'm sorry, but I can't engage with explicit content."
        else: text = "Hello from mock Colibri. The answer is 42."
        if not body.get("stream"):
            return self._send(200, {"choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}]})
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Cache-Control", "no-cache"); self.end_headers()
        def ev(o): self.wfile.write(("data: " + json.dumps(o) + "\n\n").encode()); self.wfile.flush()
        try:
            self.wfile.write(b": waiting in the queue\n\n"); self.wfile.flush()
            time.sleep(S["first_delay"])
            if body.get("tools") and S["tools_ok"] and mode == "tool":
                ev({"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {"name": "system_info", "arguments": "{}"}}]}}]})
            else:
                ev({"choices": [{"index": 0, "delta": {"reasoning_content": "thinking..."}}]})
                for i in range(0, len(text), 7):
                    ev({"choices": [{"index": 0, "delta": {"content": text[i:i + 7]}}]}); time.sleep(0.01)
            ev({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
            if (body.get("stream_options") or {}).get("include_usage"):
                self.wfile.write(("data: " + json.dumps({"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 12}}) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n"); self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError): pass

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
