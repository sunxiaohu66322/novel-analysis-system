#!/usr/bin/env python3
"""WSL 宿主上的零依赖转发器：把本机 127.0.0.1:8010 的请求转给 app 容器里的
progress_service.py（容器内 :8010）。

为什么不直接在宿主跑采集：宿主没装 psycopg，装它要联网+污染环境；
容器里 psycopg 3.3.5 现成，数据也在同一网络里。所以重活留在容器，宿主只做管道。
"""
from __future__ import annotations

import http.client
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM_HOST = os.environ.get("UPSTREAM_HOST", "172.19.0.3")
UPSTREAM_PORT = int(os.environ.get("UPSTREAM_PORT", "8010"))
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "8010"))


def _discover() -> tuple[str, int]:
    """自动找出 app 容器 IP，容器重启后 IP 会变。"""
    import subprocess

    try:
        out = subprocess.run(
            ["docker", "inspect", "novel-rag-app-1",
             "--format", "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
        for ip in out.split():
            if ip.count(".") == 3:
                return ip, UPSTREAM_PORT
    except Exception:  # noqa: BLE001
        pass
    return UPSTREAM_HOST, UPSTREAM_PORT


class Proxy(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _forward(self, method: str, body: bytes | None = None):
        host, port = _discover()
        try:
            conn = http.client.HTTPConnection(host, port, timeout=25)
            conn.request(method, self.path, body=body,
                         headers={"Accept": "application/json"})
            resp = conn.getresponse()
            data = resp.read()
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.getheader("Content-Type")
                             or "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            conn.close()
        except Exception as exc:  # noqa: BLE001
            msg = ('{"detail":"upstream %s:%s unreachable: %s"}'
                   % (host, port, str(exc).replace('"', "'"))).encode("utf-8")
            self.send_response(502)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(msg)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(msg)

    def do_GET(self):  # noqa: N802
        self._forward("GET")

    def do_OPTIONS(self):  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("0.0.0.0", LISTEN_PORT), Proxy)
    h, p = _discover()
    print(f"proxy 0.0.0.0:{LISTEN_PORT} -> container {h}:{p}", flush=True)
    srv.serve_forever()
