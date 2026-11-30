#!/usr/bin/env python3
"""Link mounted model files and report whether requested models are available."""

import json
import os
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


SERVER_HOST = os.environ.get("COMFYUI_SYNC_SERVER_HOST", "0.0.0.0")
SERVER_PORT = int(os.environ.get("COMFYUI_SYNC_SERVER_PORT", "8189"))
MODELS_DIR = (Path(os.environ.get("COMFYUI_DIR", "/ComfyUI")) / "models").resolve()
VOLUME_DIR = Path(os.environ.get("WORKSPACE_S3_DIR") or "/workspace/models").resolve()


def _normalize_file_path(file_name: str) -> Path:
    relative_path = Path(file_name.strip())
    if not file_name.strip():
        raise ValueError("path is empty")
    if relative_path.is_absolute():
        raise ValueError("absolute paths are not allowed")
    if not relative_path.parts or ".." in relative_path.parts:
        raise ValueError("path must name a file within the models directory")
    return relative_path


def _link_model(relative_path: Path) -> str:
    destination = MODELS_DIR / relative_path
    if not destination.parent.resolve().is_relative_to(MODELS_DIR):
        raise ValueError("destination escapes the models directory")
    if destination.is_file():
        return "skipped"

    source = (VOLUME_DIR / relative_path).resolve()
    if not source.is_relative_to(VOLUME_DIR):
        raise ValueError("source escapes the model volume")
    if not source.is_file():
        raise FileNotFoundError("model is missing from the mounted volume")

    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        destination.symlink_to(source)
    except FileExistsError:
        if destination.is_file():
            return "skipped"
        raise
    return "linked"


def _model_result(file_name: str) -> dict:
    try:
        status = _link_model(_normalize_file_path(file_name))
    except (ValueError, OSError, RuntimeError) as exc:
        return {"file": file_name, "status": "error", "detail": str(exc)}
    return {"file": file_name, "status": status}


def _link_volume() -> None:
    for source in VOLUME_DIR.rglob("*"):
        if source.is_file():
            relative_path = str(source.relative_to(VOLUME_DIR))
            result = _model_result(relative_path)
            if result["status"] == "error":
                print(f'Unable to link mounted model {relative_path}: {result["detail"]}', file=sys.stderr)


def _coerce_files(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return value
    raise ValueError("'files' must be a string or a list of strings")


def _parse_request_files(handler: BaseHTTPRequestHandler) -> list[str]:
    parsed = urlparse(handler.path)
    query = parse_qs(parsed.query, keep_blank_values=True)
    files: list[str] = query.get("files", [])

    content_length = int(handler.headers.get("Content-Length", "0") or "0")
    if content_length <= 0:
        return files

    body = handler.rfile.read(content_length)
    if not body:
        return files

    content_type = handler.headers.get("Content-Type", "")
    if "application/json" in content_type:
        payload = json.loads(body.decode("utf-8"))
        body_files = _coerce_files(payload.get("files") if isinstance(payload, dict) else payload)
    elif "application/x-www-form-urlencoded" in content_type:
        payload = parse_qs(body.decode("utf-8"), keep_blank_values=True)
        body_files = payload.get("files", [])
    else:
        try:
            payload = json.loads(body.decode("utf-8"))
            body_files = _coerce_files(payload.get("files") if isinstance(payload, dict) else payload)
        except json.JSONDecodeError as exc:
            raise ValueError(f"unsupported payload format: {exc}") from exc

    return files + body_files


class SyncRequestHandler(BaseHTTPRequestHandler):
    server_version = "ComfyUIModelVolumeServer/1.0"

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/status":
            self._send_json(HTTPStatus.OK, {
                "volume_directory": str(VOLUME_DIR),
                "volume_available": VOLUME_DIR.is_dir(),
            })
            return
        if path != "/":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return

        try:
            requested_files = _parse_request_files(self)
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if not requested_files:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "provide at least one 'files' entry"})
            return

        results = [_model_result(file_name) for file_name in dict.fromkeys(requested_files)]
        failed = any(item["status"] == "error" for item in results)
        self._send_json(
            HTTPStatus.MULTI_STATUS if failed else HTTPStatus.OK,
            {"models_directory": str(MODELS_DIR), "results": results},
        )

    def log_message(self, format: str, *args):
        print(format % args, flush=True)

    def _send_json(self, status_code: HTTPStatus, payload: dict):
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)



def main():
    if sys.argv[1:] == ["--link-models"]:
        _link_volume()
        return

    with ThreadingHTTPServer((SERVER_HOST, SERVER_PORT), SyncRequestHandler) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
