"""Scripted, OpenAI-compatible simulation providers.

No inference happens here. Each provider is a local HTTP endpoint whose replies come from a Python
"model" function, so executions are deterministic and cost nothing. The runtime treats them as real
endpoints, which is the point: everything between Verdell and the wire is exercised for real.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

ModelFn = Callable[[dict], dict]


def text(content: str, *, stream_delay: float = 0.0) -> dict:
    msg = {"role": "assistant", "content": content}
    if stream_delay:
        msg["_stream_delay"] = stream_delay
    return msg


def tool_call(name: str, args: dict, call_id: str) -> dict:
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def message_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return str(content or "")


class ScriptedProvider:
    def __init__(self, label: str, model: ModelFn, *, delay: float = 0.0) -> None:
        self.label, self.model, self.delay = label, model, delay
        self.requests: list[dict] = []
        #: (arrival, reply-finished) monotonic windows, for concurrency evidence.
        self.windows: list[tuple[float, float]] = []
        self._lock = threading.Lock()
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self._send_json({"object": "list", "data": []})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0) or 0)
                try:
                    request = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    request = {}
                if "/chat/completions" not in self.path:
                    self._send_json({})  # capability probes from the runtime
                    return
                started = time.monotonic()
                with provider._lock:
                    provider.requests.append({"at": time.time(), "request": request})
                try:
                    message = provider.model(request)
                except Exception as exc:  # a script bug must surface as text, never hang the run
                    message = text(f"SIMULATION ERROR {type(exc).__name__}: {exc}")
                if provider.delay:
                    time.sleep(provider.delay)
                try:
                    if request.get("stream"):
                        self._stream(message)
                    else:
                        self._complete(message)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    with provider._lock:
                        provider.windows.append((started, time.monotonic()))

            def _send_json(self, payload: dict) -> None:
                body = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _complete(self, message: dict) -> None:
                message = {k: v for k, v in message.items() if not k.startswith("_")}
                self._send_json({"id": "sim", "object": "chat.completion", "model": provider.label,
                                 "choices": [{"index": 0, "message": message,
                                              "finish_reason": "tool_calls" if message.get("tool_calls") else "stop"}],
                                 "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})

            def _stream(self, message: dict) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()

                def emit(delta, finish=None):
                    chunk = {"id": "sim", "object": "chat.completion.chunk", "model": provider.label,
                             "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                    self.wfile.flush()

                emit({"role": "assistant", "content": ""})
                content, delay = message.get("content") or "", float(message.get("_stream_delay") or 0)
                if content and delay:
                    for word in content.split(" "):
                        emit({"content": word + " "})
                        time.sleep(delay)
                elif content:
                    emit({"content": content})
                for index, call in enumerate(message.get("tool_calls") or []):
                    emit({"tool_calls": [{"index": index, "id": call["id"], "type": "function",
                                          "function": call["function"]}]})
                emit({}, "tool_calls" if message.get("tool_calls") else "stop")
                usage = {"id": "sim", "object": "chat.completion.chunk", "choices": [],
                         "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
                self.wfile.write(f"data: {json.dumps(usage)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, name=f"sim-{label}", daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}/v1"

    def chat_requests(self) -> list[dict]:
        with self._lock:
            return [r["request"] for r in self.requests]

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
