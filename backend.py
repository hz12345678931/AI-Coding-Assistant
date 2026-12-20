import argparse
import json
import re
from concurrent.futures import CancelledError
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Lock, Thread
from uuid import uuid4

from agent import run_agent
from app import api_key_for
from deepseek import DeepSeekError


TASK_ACTION = re.compile(r"/tasks/([0-9a-f]{32})/(review|stop)")
TERMINAL_EVENTS = {"reply", "stopped", "error"}
MAX_BODY = 64 * 1024


class Task:
    def __init__(self, api_key: str) -> None:
        self.id = uuid4().hex
        self.api_key = api_key
        self.stop = Event()
        self.events: Queue[tuple[str, dict[str, str]]] = Queue()
        self.lock = Lock()
        self.pending: tuple[str, Queue[bool]] | None = None

    def emit(self, event: str, **data: str) -> None:
        if "text" in data:
            data["text"] = data["text"].replace(self.api_key, "［已隐藏 API Key］")
        self.events.put((event, data))

    def confirm(self, kind: str, preview: str) -> bool:
        if self.stop.is_set():
            raise CancelledError
        if self.api_key in preview:
            raise DeepSeekError("待确认的操作包含 API Key，任务已停止。")
        review_id, decision = uuid4().hex, Queue(maxsize=1)
        with self.lock:
            self.pending = (review_id, decision)
        self.emit("review", review_id=review_id, kind=kind, preview=preview)
        try:
            while not self.stop.is_set():
                try:
                    if decision.get(timeout=0.1) and not self.stop.is_set():
                        return True
                    break
                except Empty:
                    continue
            raise CancelledError
        finally:
            with self.lock:
                self.pending = None

    def decide(self, review_id: str, allow: bool) -> bool:
        with self.lock:
            if self.stop.is_set() or self.pending is None or self.pending[0] != review_id:
                return False
            self.pending[1].put_nowait(allow)
            self.pending = None
            return True

    def run(self, workspace: Path, instruction: str, interpreter: Path | None) -> None:
        try:
            answer = run_agent(workspace, self.api_key, instruction, partial(self.confirm, "file"),
                               lambda text: self.emit("log", text=text), stop=self.stop,
                               confirm_command=partial(self.confirm, "command"), interpreter=interpreter,
                               report_error=lambda text: self.emit("tool_error", text=text))
            if self.stop.is_set():
                raise CancelledError
            self.emit("reply", text=answer)
        except CancelledError:
            self.emit("stopped", text="任务已停止。")
        except DeepSeekError as error:
            self.emit("error", text=str(error))
        except Exception:
            self.emit("error", text="任务未完成，请查看已有记录后重试。")


class AgentServer(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, port: int, workspace: Path, api_key: str, interpreter: Path | None = None) -> None:
        super().__init__(("127.0.0.1", port), AgentHandler)
        self.workspace = workspace.resolve()
        self.api_key = api_key
        self.interpreter = interpreter
        self.lock = Lock()
        self.active: Task | None = None

    def start_task(self) -> Task | None:
        with self.lock:
            if self.active is not None:
                return None
            self.active = Task(self.api_key)
            return self.active

    def find_task(self, task_id: str) -> Task | None:
        with self.lock:
            if self.active is not None and self.active.id == task_id:
                return self.active
            return None

    def stop_active(self) -> None:
        with self.lock:
            if self.active is not None:
                self.active.stop.set()


class AgentHandler(BaseHTTPRequestHandler):
    server: AgentServer
    timeout = 5

    def do_POST(self) -> None:
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if self.headers.get("Host") not in hosts or "Origin" in self.headers:
            self._send_json(403, {"error": "请从本机命令行访问后端。"})
            return
        try:
            if self.path == "/tasks":
                instruction = self._read_json().get("instruction")
                if not isinstance(instruction, str) or not instruction.strip():
                    raise ValueError("请提供非空的 instruction。")
                self._stream_task(instruction.strip())
                return
            match = TASK_ACTION.fullmatch(self.path)
            task = self.server.find_task(match[1]) if match else None
            if task is None:
                self._send_json(404, {"error": "找不到正在运行的任务。"})
                return
            if match[2] == "stop":
                task.stop.set()
                self._send_json(200, {"ok": True})
                return
            body = self._read_json()
            review_id, allow = body.get("review_id"), body.get("allow")
            if not isinstance(review_id, str) or type(allow) is not bool:
                raise ValueError("请提供 review_id 和布尔值 allow。")
            if not task.decide(review_id, allow):
                self._send_json(409, {"error": "这次确认已经处理或失效。"})
                return
            self._send_json(200, {"ok": True})
        except (UnicodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "请求应为有效的 UTF-8 JSON。"})
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
        except (ConnectionError, TimeoutError):
            return

    def _read_json(self) -> dict:
        if self.headers.get_content_type() != "application/json":
            raise ValueError("请求的 Content-Type 应为 application/json。")
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        if not 0 < size <= MAX_BODY:
            raise ValueError("请求体应大于零且至多 64 KiB。")
        body = self.rfile.read(size)
        if len(body) != size:
            raise ValueError("请求体未传输完整。")
        data = json.loads(body.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("请求应为 JSON 对象。")
        return data

    def _send_json(self, status: int, data: dict) -> None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _stream_task(self, instruction: str) -> None:
        task = self.server.start_task()
        if task is None:
            self._send_json(409, {"error": "已有任务正在运行。"})
            return
        worker = Thread(target=task.run, args=(self.server.workspace, instruction, self.server.interpreter))
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self._event("started", {"task_id": task.id})
            worker.start()
            while True:
                try:
                    event, data = task.events.get(timeout=1)
                except Empty:
                    self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
                    continue
                self._event(event, data)
                if event in TERMINAL_EVENTS:
                    break
        finally:
            task.stop.set()
            if worker.ident is not None:
                worker.join()
            with self.server.lock:
                self.server.active = None

    def _event(self, name: str, data: dict[str, str]) -> None:
        message = f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        self.wfile.write(message.encode("utf-8", errors="backslashreplace"))
        self.wfile.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description="在本机独立运行 Agent 后端并输出 SSE 事件。")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--python", type=Path, dest="interpreter")
    args = parser.parse_args()
    if not 1 <= args.port <= 65_535:
        parser.error("--port 必须在 1 到 65535 之间。")
    if not args.project.is_dir():
        parser.error("--project 必须是一个项目文件夹。")
    interpreter = args.interpreter.resolve() if args.interpreter else None
    if interpreter is not None and not interpreter.is_file():
        parser.error("--python 必须指向一个 Python 解释器文件。")
    api_key = api_key_for(parser)
    with AgentServer(args.port, args.project, api_key, interpreter) as server:
        print(f"Agent 后端正在监听 127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.stop_active()


if __name__ == "__main__":
    main()
