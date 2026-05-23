import json
import os
import threading
import urllib.request

from server import TOOL_NAME, create_server

server = None
port = None


def setup_module(_module):
    global server, port
    server = create_server("127.0.0.1", 0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()


def teardown_module(_module):
    server.shutdown()
    server.server_close()


def request(method, url, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req) as resp:
        return resp.status, resp.read().decode("utf-8"), dict(resp.headers)


def rpc(method, params=None, req_id=1):
    payload = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        payload["params"] = params
    status, raw, _headers = request("POST", f"http://127.0.0.1:{port}/mcp", payload)
    return status, json.loads(raw)


def call_tool(arguments, req_id=1):
    return rpc("tools/call", {"name": TOOL_NAME, "arguments": arguments}, req_id)


def structured(data):
    return data["result"]["structuredContent"]


def assert_tool_result_shape(data):
    assert set(data["result"]) == {"content", "structuredContent", "isError"}
    assert data["result"]["isError"] is False
    assert data["result"]["content"]
    assert data["result"]["content"][0]["type"] == "text"
    assert json.loads(data["result"]["content"][0]["text"]) == data["result"]["structuredContent"]


def assert_output_shape(content):
    assert set(content) == {
        "error_type",
        "file",
        "line",
        "message",
        "raw_excerpt",
        "missing_fields",
        "errors",
    }
    assert isinstance(content["raw_excerpt"], str)
    assert isinstance(content["missing_fields"], list)
    assert isinstance(content["errors"], list)


def test_get_health_works():
    status, body, _headers = request("GET", f"http://127.0.0.1:{port}/health")
    assert status == 200
    assert json.loads(body) == {"status": "ok"}


def test_get_home_page_works():
    status, body, headers = request("GET", f"http://127.0.0.1:{port}/")
    assert status == 200
    assert "text/html" in headers["Content-Type"]
    assert "Error Log Parser" in body
    assert "Read-Only MCP App" in body
    assert "Payload Completeness Checker" not in body


def test_get_privacy_page_works():
    status, body, headers = request("GET", f"http://127.0.0.1:{port}/privacy")
    assert status == 200
    assert "text/html" in headers["Content-Type"]
    assert "Privacy Policy" in body
    assert "does not store submitted error logs" in body
    assert "sidcraigau@gmail.com" in body


def test_get_terms_page_works():
    status, body, headers = request("GET", f"http://127.0.0.1:{port}/terms")
    assert status == 200
    assert "text/html" in headers["Content-Type"]
    assert "Terms of Use" in body
    assert "structured parsing of raw error logs" in body
    assert "sidcraigau@gmail.com" in body


def test_get_support_page_works():
    status, body, headers = request("GET", f"http://127.0.0.1:{port}/support")
    assert status == 200
    assert "text/html" in headers["Content-Type"]
    assert "Support" in body
    assert "Error Log Parser app usage" in body
    assert "sidcraigau@gmail.com" in body


def test_get_openai_apps_challenge_works():
    previous = os.environ.get("OPENAI_APPS_CHALLENGE")
    os.environ["OPENAI_APPS_CHALLENGE"] = "review-token"
    try:
        status, body, headers = request(
            "GET", f"http://127.0.0.1:{port}/.well-known/openai-apps-challenge"
        )
    finally:
        if previous is None:
            os.environ.pop("OPENAI_APPS_CHALLENGE", None)
        else:
            os.environ["OPENAI_APPS_CHALLENGE"] = previous
    assert status == 200
    assert "text/plain" in headers["Content-Type"]
    assert body == "review-token"


def test_post_mcp_initialize_works():
    status, data = rpc("initialize")
    assert status == 200
    assert data["result"] == {
        "protocolVersion": "2024-11-05",
        "serverInfo": {"name": "error-log-parser", "version": "1.0.0"},
        "capabilities": {"tools": {}},
    }


def test_post_mcp_tools_list_works():
    status, data = rpc("tools/list")
    assert status == 200
    tools = data["result"]["tools"]
    assert len(tools) == 1
    assert tools[0]["name"] == "parse_error_log"


def test_tools_list_includes_complete_contract():
    _status, data = rpc("tools/list")
    tool = data["result"]["tools"][0]
    assert tool["name"] == "parse_error_log"
    assert tool["title"] == "Error Log Parser"
    assert "Extracts structured error details" in tool["description"]
    assert "inputSchema" in tool
    assert "outputSchema" in tool
    assert "annotations" in tool
    assert tool["inputSchema"]["required"] == ["raw_log"]
    assert tool["inputSchema"]["additionalProperties"] is False
    assert tool["outputSchema"]["required"] == [
        "error_type",
        "file",
        "line",
        "message",
        "raw_excerpt",
        "missing_fields",
        "errors",
    ]
    assert tool["outputSchema"]["additionalProperties"] is False
    assert tool["annotations"] == {
        "readOnlyHint": True,
        "destructiveHint": False,
        "openWorldHint": False,
    }


def test_python_traceback_passes():
    log = """Traceback (most recent call last):
  File "app.py", line 12, in <module>
    int("abc")
ValueError: invalid literal for int() with base 10: 'abc'"""
    _status, data = call_tool({"raw_log": log})
    content = structured(data)
    assert_output_shape(content)
    assert content["error_type"] == "ValueError"
    assert content["file"] == "app.py"
    assert content["line"] == 12
    assert content["message"] == "invalid literal for int() with base 10: 'abc'"
    assert content["errors"] == []


def test_javascript_stack_trace_passes():
    log = """TypeError: Cannot read properties of undefined
    at main (/app/index.js:42:13)"""
    _status, data = call_tool({"raw_log": log})
    content = structured(data)
    assert_output_shape(content)
    assert content["error_type"] == "TypeError"
    assert content["file"] == "/app/index.js"
    assert content["line"] == 42
    assert content["message"] == "Cannot read properties of undefined"
    assert content["errors"] == []


def test_generic_file_line_error_passes():
    _status, data = call_tool({"raw_log": "src/main.py:18: SyntaxError: invalid syntax"})
    assert_tool_result_shape(data)
    content = structured(data)
    assert_output_shape(content)
    assert content["error_type"] == "SyntaxError"
    assert content["file"] == "src/main.py"
    assert content["line"] == 18
    assert content["message"] == "invalid syntax"
    assert content["errors"] == []


def test_direct_http_tools_call_returns_valid_json_rpc_tool_result():
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "parse_error_log",
            "arguments": {"raw_log": "src/main.py:18: SyntaxError: invalid syntax"},
        },
    }
    status, raw, _headers = request("POST", f"http://127.0.0.1:{port}/mcp", payload)
    data = json.loads(raw)
    expected = {
        "error_type": "SyntaxError",
        "file": "src/main.py",
        "line": 18,
        "message": "invalid syntax",
        "raw_excerpt": "src/main.py:18: SyntaxError: invalid syntax",
        "missing_fields": [],
        "errors": [],
    }
    assert status == 200
    assert data["jsonrpc"] == "2.0"
    assert data["id"] == 1
    assert_tool_result_shape(data)
    assert data["result"]["structuredContent"] == expected


def test_partial_parse_passes():
    _status, data = call_tool({"raw_log": "RuntimeError: worker stopped unexpectedly"})
    assert_tool_result_shape(data)
    content = structured(data)
    assert_output_shape(content)
    assert content["error_type"] == "RuntimeError"
    assert content["file"] is None
    assert content["line"] is None
    assert content["message"] == "worker stopped unexpectedly"
    assert content["missing_fields"] == ["file", "line"]
    assert content["errors"] == []


def test_repeated_stable_calls_3_times_pass():
    log = "src/main.py:18: SyntaxError: invalid syntax"
    outputs = [structured(call_tool({"raw_log": log}, req_id=i)[1]) for i in range(3)]
    assert outputs[0] == outputs[1] == outputs[2]


def test_fix_bug_request_returns_out_of_scope():
    _status, data = call_tool({"raw_log": "Can you fix this bug?"})
    assert_tool_result_shape(data)
    content = structured(data)
    assert_output_shape(content)
    assert content["raw_excerpt"] == "Can you fix this bug?"
    assert content["missing_fields"] == ["error_type", "file", "line", "message"]
    assert content["errors"] == ["out_of_scope"]


def test_why_crash_request_returns_out_of_scope():
    _status, data = call_tool({"raw_log": "Why did my app crash?"})
    content = structured(data)
    assert_output_shape(content)
    assert content["errors"] == ["out_of_scope"]


def test_write_code_request_returns_out_of_scope():
    _status, data = call_tool({"raw_log": "Write code to handle errors."})
    content = structured(data)
    assert_output_shape(content)
    assert content["errors"] == ["out_of_scope"]


def test_missing_raw_log_returns_missing_field():
    _status, data = call_tool({})
    assert_tool_result_shape(data)
    content = structured(data)
    assert_output_shape(content)
    assert content["missing_fields"] == ["error_type", "file", "line", "message"]
    assert content["errors"] == ["missing_field"]


def test_empty_raw_log_returns_invalid_value():
    _status, data = call_tool({"raw_log": ""})
    assert_tool_result_shape(data)
    content = structured(data)
    assert_output_shape(content)
    assert content["missing_fields"] == ["error_type", "file", "line", "message"]
    assert content["errors"] == ["invalid_value"]


def test_non_string_raw_log_returns_invalid_value():
    _status, data = call_tool({"raw_log": 123})
    content = structured(data)
    assert_output_shape(content)
    assert content["errors"] == ["invalid_value"]


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__]))
