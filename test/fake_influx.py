import http.server, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n).decode("utf-8")
        auth = self.headers.get("Authorization", "")
        if self.path.startswith("/api/v2/write") and auth == "Token testtoken":
            if os.path.exists(os.path.join(HERE, "fail429")):
                self.send_response(429); self.end_headers(); self.wfile.write(b"too many"); return
            with open(os.path.join(HERE, "received.txt"), "a", encoding="utf-8") as f:
                f.write(body)
            self.send_response(204); self.end_headers()
        else:
            self.send_response(401); self.end_headers(); self.wfile.write(b"unauthorized")
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", 8086), H).serve_forever()
