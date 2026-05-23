import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict

APP_NAME = "Error Log Parser"
TOOL_NAME = "parse_error_log"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

BASE_OUTPUT = {
    "error_type": None,
    "file": None,
    "line": None,
    "message": None,
    "raw_excerpt": "",
    "missing_fields": [],
    "errors": [],
}

TOOL_CONTRACT = {
    "name": TOOL_NAME,
    "title": "Error Log Parser",
    "description": (
        "Extracts structured error details from raw error logs, including error type, file path, "
        "line number, and core message. Use this tool only when the user provides an actual error "
        "log, stack trace, compiler error, or CLI error text. Do not use it for general debugging "
        "advice, code explanation, fixing errors, guessing causes, writing code, or diagnosing why "
        "an app crashed."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "raw_log": {
                "type": "string",
                "description": "Raw error log, stack trace, compiler error, or CLI error text to parse.",
            }
        },
        "required": ["raw_log"],
        "additionalProperties": False,
    },
    "outputSchema": {
        "type": "object",
        "properties": {
            "error_type": {
                "type": ["string", "null"],
                "description": "The extracted error type, such as ValueError, TypeError, SyntaxError, or null if not found.",
            },
            "file": {
                "type": ["string", "null"],
                "description": "The extracted file path or file name, or null if not found.",
            },
            "line": {
                "type": ["integer", "null"],
                "description": "The extracted line number, or null if not found.",
            },
            "message": {
                "type": ["string", "null"],
                "description": "The core error message, or null if not found.",
            },
            "raw_excerpt": {
                "type": "string",
                "description": "A short excerpt from the input log used for parsing.",
            },
            "missing_fields": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Fields that could not be extracted.",
            },
            "errors": {
                "type": "array",
                "items": {
                    "type": "string",
                    "enum": ["missing_field", "invalid_value", "out_of_scope", "internal_error"],
                },
                "description": "Fixed error codes according to the Error Contract.",
            },
        },
        "required": [
            "error_type",
            "file",
            "line",
            "message",
            "raw_excerpt",
            "missing_fields",
            "errors",
        ],
        "additionalProperties": False,
    },
    "annotations": {
        "readOnlyHint": True,
        "destructiveHint": False,
        "openWorldHint": False,
    },
}

GENERIC_FILE_LINE_RE = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+)(?::\d+)?:\s*(?P<type>[A-Za-z_][\w.]*Error|[A-Za-z_][\w.]*Exception):\s*(?P<message>.+)$",
    re.MULTILINE,
)
PYTHON_FILE_RE = re.compile(r'File "([^"]+)", line (\d+)')
PYTHON_ERROR_RE = re.compile(
    r"^(?P<type>[A-Za-z_][\w.]*Error|[A-Za-z_][\w.]*Exception):\s*(?P<message>.+)$",
    re.MULTILINE,
)
JS_ERROR_RE = re.compile(
    r"^(?P<type>[A-Za-z_][\w.]*Error):\s*(?P<message>.+?)\s*$",
    re.MULTILINE,
)
JS_STACK_RE = re.compile(r"\((?P<file>.+?):(?P<line>\d+):\d+\)")

OUT_OF_SCOPE_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in [
        r"\bcan you fix\b",
        r"\bfix this bug\b",
        r"\bwhy did\b.*\bcrash\b",
        r"\bwrite code\b",
        r"\bexplain this error\b",
        r"\bhow should i debug\b",
        r"\bdebugging advice\b",
        r"\bdiagnos(e|is)\b",
    ]
]


def _copy_base_output() -> Dict[str, Any]:
    return {
        "error_type": None,
        "file": None,
        "line": None,
        "message": None,
        "raw_excerpt": "",
        "missing_fields": [],
        "errors": [],
    }


def _with_error(code: str, raw_log: Any = None) -> Dict[str, Any]:
    output = _copy_base_output()
    if isinstance(raw_log, str):
        output["raw_excerpt"] = _excerpt(raw_log)
    output["missing_fields"] = ["error_type", "file", "line", "message"]
    output["errors"] = [code]
    return output


def _json_rpc_error(request_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _read_html_page(filename: str) -> str:
    path = os.path.join(BASE_DIR, filename)
    with open(path, "r", encoding="utf-8") as file_handle:
        return file_handle.read()


def _tool_result(structured: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(structured, ensure_ascii=True, separators=(",", ":"))}],
        "structuredContent": structured,
        "isError": False,
    }


def _excerpt(raw_log: str) -> str:
    return " ".join(raw_log.strip().split())[:240]


def _is_out_of_scope(raw_log: str) -> bool:
    text = raw_log.strip()
    if "\n" in text or "Traceback" in text or re.search(r"\bat\b.+:\d+:\d+", text):
        return False
    if GENERIC_FILE_LINE_RE.search(text) or PYTHON_ERROR_RE.search(text):
        return False
    return any(pattern.search(text) for pattern in OUT_OF_SCOPE_PATTERNS)


def _finalize(output: Dict[str, Any]) -> Dict[str, Any]:
    missing = [
        field
        for field in ["error_type", "file", "line", "message"]
        if output[field] is None
    ]
    output["missing_fields"] = missing
    return output


def parse_error_log(raw_log: Any = None, has_raw_log: bool = True) -> Dict[str, Any]:
    if not has_raw_log:
        return _with_error("missing_field")
    if not isinstance(raw_log, str) or not raw_log.strip():
        return _with_error("invalid_value", raw_log)
    if _is_out_of_scope(raw_log):
        return _with_error("out_of_scope", raw_log)

    try:
        output = _copy_base_output()
        output["raw_excerpt"] = _excerpt(raw_log)

        generic = GENERIC_FILE_LINE_RE.search(raw_log.strip())
        if generic:
            output["file"] = generic.group("file").strip()
            output["line"] = int(generic.group("line"))
            output["error_type"] = generic.group("type").strip()
            output["message"] = generic.group("message").strip()
            return _finalize(output)

        if "Traceback" in raw_log:
            file_matches = PYTHON_FILE_RE.findall(raw_log)
            if file_matches:
                output["file"], line = file_matches[-1]
                output["line"] = int(line)
            error_match = None
            for match in PYTHON_ERROR_RE.finditer(raw_log):
                error_match = match
            if error_match:
                output["error_type"] = error_match.group("type").strip()
                output["message"] = error_match.group("message").strip()
            return _finalize(output)

        js_error = JS_ERROR_RE.search(raw_log)
        if js_error:
            output["error_type"] = js_error.group("type").strip()
            output["message"] = js_error.group("message").strip()
            stack_match = JS_STACK_RE.search(raw_log)
            if stack_match:
                output["file"] = stack_match.group("file").strip()
                output["line"] = int(stack_match.group("line"))
            return _finalize(output)

        error_match = PYTHON_ERROR_RE.search(raw_log)
        if error_match:
            output["error_type"] = error_match.group("type").strip()
            output["message"] = error_match.group("message").strip()
            return _finalize(output)

        return _finalize(output)
    except Exception:
        return _with_error("internal_error", raw_log)


class Handler(BaseHTTPRequestHandler):
    server_version = "ErrorLogParser/1.0"

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, status: int, body: str) -> None:
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _send_text(self, status: int, body: str) -> None:
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:
        if self.path == "/":
            self._send_html(200, _read_html_page("index.html"))
            return
        if self.path == "/privacy":
            self._send_html(200, _read_html_page("privacy.html"))
            return
        if self.path == "/terms":
            self._send_html(200, _read_html_page("terms.html"))
            return
        if self.path == "/support":
            self._send_html(200, _read_html_page("support.html"))
            return
        if self.path == "/health":
            self._send_json(200, {"status": "ok"})
            return
        if self.path == "/.well-known/openai-apps-challenge":
            self._send_text(200, os.environ.get("OPENAI_APPS_CHALLENGE", "test"))
            return
        self._send_json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        if self.path != "/mcp":
            self._send_json(404, {"error": "not_found"})
            return

        length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(length).decode("utf-8") if length else "{}"
        try:
            payload = json.loads(raw_body)
        except json.JSONDecodeError:
            self._send_json(400, _json_rpc_error(None, -32700, "Parse error"))
            return

        request_id = payload.get("id")
        method = payload.get("method")
        params = payload.get("params") or {}
        if not isinstance(params, dict):
            params = {}

        if method == "initialize":
            result = {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "error-log-parser", "version": "1.0.0"},
                "capabilities": {"tools": {}},
            }
        elif method == "tools/list":
            result = {"tools": [TOOL_CONTRACT]}
        elif method == "tools/call":
            result = self._handle_tool_call(params)
        else:
            self._send_json(200, _json_rpc_error(request_id, -32601, "Method not found"))
            return

        self._send_json(200, {"jsonrpc": "2.0", "id": request_id, "result": result})

    def _handle_tool_call(self, params: Dict[str, Any]) -> Dict[str, Any]:
        if params.get("name") != TOOL_NAME:
            return _tool_result(_with_error("invalid_value"))

        arguments = params.get("arguments")
        if not isinstance(arguments, dict):
            arguments = {}
        has_raw_log = "raw_log" in arguments
        structured = parse_error_log(arguments.get("raw_log"), has_raw_log=has_raw_log)
        return _tool_result(structured)

    def log_message(self, _format: str, *_args: Any) -> None:
        return


def create_server(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    server = create_server(host="0.0.0.0", port=port)
    print(f"Error Log Parser server running on http://0.0.0.0:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
