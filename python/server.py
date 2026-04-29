from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import app_api

HOST = "127.0.0.1"
PORT = 8765
MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024


def safe_filename(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip(".-")
    return cleaned or "apple-health-export.zip"


class RunnerRequestHandler(BaseHTTPRequestHandler):
    server_version = "RunnerCoachBackend/0.1"

    def log_message(self, fmt: str, *args: object) -> None:
        sys.stderr.write("%s - - [%s] %s\n" % (self.address_string(), self.log_date_time_string(), fmt % args))

    def end_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "http://127.0.0.1:1420")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")
        super().end_headers()

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            self.write_json({"ok": True, "dbPath": str(app_api.DB_PATH)})
            return
        if parsed.path == "/api/state":
            self.handle_backend_command("get_state", {})
            return
        self.write_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/backend":
            self.handle_backend_post()
            return
        if parsed.path == "/api/upload_health_export":
            self.handle_upload(parsed.query)
            return
        self.write_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    def read_json_body(self) -> dict[str, object]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        body = self.rfile.read(length)
        return json.loads(body.decode("utf-8"))

    def handle_backend_post(self) -> None:
        try:
            body = self.read_json_body()
            command = str(body.get("command") or "")
            payload = body.get("payload") or {}
            if not isinstance(payload, dict):
                raise ValueError("payload must be an object")
            self.handle_backend_command(command, payload)
        except Exception as error:
            self.write_json({"error": str(error)}, HTTPStatus.BAD_REQUEST)

    def handle_backend_command(self, command: str, payload: dict[str, object]) -> None:
        if command not in app_api.COMMANDS:
            self.write_json({"error": f"Unknown backend command: {command}"}, HTTPStatus.BAD_REQUEST)
            return
        try:
            result = app_api.COMMANDS[command](payload)
            self.write_json(result)
        except Exception as error:
            self.write_json({"error": str(error)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def handle_upload(self, query: str) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                raise ValueError("Upload request did not include a file body.")
            if length > MAX_UPLOAD_BYTES:
                raise ValueError("Upload is too large for the MVP importer.")

            params = parse_qs(query)
            original_name = params.get("filename", ["apple-health-export.zip"])[0]
            filename = safe_filename(original_name)
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            app_api.IMPORTS_DIR.mkdir(parents=True, exist_ok=True)
            upload_path = app_api.IMPORTS_DIR / f"browser-{timestamp}-{filename}"

            remaining = length
            with upload_path.open("wb") as output:
                while remaining > 0:
                    chunk = self.rfile.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        raise ValueError("Upload ended before all bytes were received.")
                    output.write(chunk)
                    remaining -= len(chunk)

            result = app_api.import_health_export({"filePath": str(upload_path)})
            self.write_json(result)
        except Exception as error:
            self.write_json({"error": str(error)}, HTTPStatus.BAD_REQUEST)

    def write_json(self, payload: object, status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), RunnerRequestHandler)
    print(f"Runner Python backend listening at http://{HOST}:{PORT}")
    print(f"SQLite database: {app_api.DB_PATH}")
    server.serve_forever()


if __name__ == "__main__":
    main()
