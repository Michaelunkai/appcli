from __future__ import annotations

import http.server
import json
import socketserver
import threading
import urllib.parse
from datetime import datetime
from typing import Callable

from .models import FileRecord


class ReusableTCPServer(socketserver.TCPServer):
    allow_reuse_address = True


class HTTPSearchServer:
    def __init__(self, search_provider: Callable[[str], list[FileRecord]], port: int) -> None:
        self.search_provider = search_provider
        self.port = int(port)
        self.httpd: ReusableTCPServer | None = None
        self.thread: threading.Thread | None = None

    def start(self) -> str:
        provider = self.search_provider

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/search":
                    query = urllib.parse.parse_qs(parsed.query).get("q", [""])[0]
                    items = provider(query)
                    body = json.dumps(
                        [
                            {
                                "name": item.name,
                                "path": item.path,
                                "size": item.size,
                                "dateModified": datetime.fromtimestamp(item.modified).isoformat(),
                                "isDirectory": item.is_dir,
                            }
                            for item in items
                        ]
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = html_page().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args) -> None:
                return

        self.httpd = ReusableTCPServer(("127.0.0.1", self.port), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return f"HTTP on http://127.0.0.1:{self.port}/"

    def stop(self) -> None:
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        self.thread = None


def html_page() -> str:
    return """<!doctype html>
<meta charset="utf-8">
<title>PSEverything</title>
<style>
body{margin:32px;background:#08111f;color:#e2e8f0;font:16px Consolas,monospace}
h1{margin:0 0 12px}
input{width:100%;padding:12px;background:#10213b;color:#fff;border:1px solid #38bdf8;border-radius:8px;box-sizing:border-box}
ul{padding-left:18px}
li{margin:10px 0}
small{color:#94a3b8}
</style>
<h1>PSEverything</h1>
<input id="q" autofocus placeholder="Search files">
<ul id="results"></ul>
<script>
const input=document.getElementById('q');
const list=document.getElementById('results');
async function run(){
  const query=input.value;
  const data=await fetch('/search?q='+encodeURIComponent(query)).then(r=>r.json());
  list.innerHTML=data.map(item=>`<li><strong>${item.name}</strong><br><small>${item.path}</small></li>`).join('');
}
input.addEventListener('input',run);
run();
</script>"""
