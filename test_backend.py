import io
import json
import socket
import sys
import unittest
from base64 import b64decode
from codecs import BOM_UTF8
from concurrent.futures import CancelledError, ThreadPoolExecutor
from contextlib import redirect_stderr
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import Mock, patch

import app
from agent import run_agent
from backend import AgentServer
from deepseek import PRO_MODEL, DeepSeekError, ask_deepseek, complete_code, request_completion, suggest_edit
from project_shell import run_project_command
from project_tests import run_project_tests
from python_runner import run_python_file


def completion(content=None, *, calls=None, reason="stop"):
    message = {"role": "assistant", "content": content}
    if calls is not None:
        message["tool_calls"] = calls
    choice = {"message": message, "finish_reason": reason}
    return io.BytesIO(json.dumps({"choices": [choice]}).encode("utf-8"))


def tool_call(call_id, name, **arguments):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


class BackendTests(unittest.TestCase):
    def test_chat_sends_context_and_selected_model_without_an_open_file(self):
        conversation = (("初始问题", "上一条回答"),)
        with patch("deepseek.urlopen", return_value=completion("继续回答")) as send:
            answer = ask_deepseek("fake-key", "继续上个问题", model=PRO_MODEL, conversation=conversation)
        self.assertEqual(answer, "继续回答")
        payload = json.loads(send.call_args.args[0].data)
        self.assertEqual(payload["model"], PRO_MODEL)
        self.assertEqual(payload["messages"][1:], [
            {"role": "user", "content": "初始问题"},
            {"role": "assistant", "content": "上一条回答"},
            {"role": "user", "content": "继续上个问题"},
        ])

    def test_code_completion_sends_both_sides_and_preserves_indentation(self):
        prefix = "def add(a, b):\n"
        suffix = "\n\nprint(add(2, 3))\n"
        suggestion = "    result = a + b\n    return result"
        choice = {"text": suggestion, "finish_reason": "stop"}
        response = io.BytesIO(json.dumps({"choices": [choice]}).encode("utf-8"))

        with patch("deepseek.urlopen", return_value=response) as send:
            self.assertEqual(complete_code("fake-key", prefix, suffix), suggestion)

        request = send.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "https://api.deepseek.com/beta/completions")
        self.assertEqual(payload["model"], "deepseek-flash")
        self.assertEqual((payload["prompt"], payload["suffix"]), (prefix, suffix))

    def test_code_completion_rejects_truncated_suggestions(self):
        choice = {"text": "    return a +", "finish_reason": "length"}
        response = io.BytesIO(json.dumps({"choices": [choice]}).encode("utf-8"))
        with patch("deepseek.urlopen", return_value=response):
            with self.assertRaisesRegex(DeepSeekError, "长度上限"):
                complete_code("fake-key", "def add(a, b):\n", "")

    def test_truncated_answers_and_edits_are_distinguished(self):
        with patch("deepseek.urlopen", return_value=completion("第一部分", reason="length")):
            answer = ask_deepseek("fake-key", "解释代码", "main.py", "pass")
        self.assertTrue(answer.startswith("【答复因长度限制被截断】"))
        self.assertIn("第一部分", answer)

        partial_edit = '{"old": "pass", "new": "return 0"}'
        with patch("deepseek.urlopen", return_value=completion(partial_edit, reason="length")):
            with self.assertRaisesRegex(DeepSeekError, "长度上限"):
                suggest_edit("fake-key", "修改代码", "main.py", "pass")

    def test_cli_blocks_env_variants_before_request(self):
        for name in (".env", ".env.local", "config/.ENV.Production"):
            with self.subTest(name=name), \
                 patch("sys.argv", ["app.py", name, "--ask", "看一下"]), \
                 patch("app.api_key_for") as api_key, \
                 redirect_stderr(io.StringIO()) as errors:
                with self.assertRaises(SystemExit) as stopped:
                    app.main()
                self.assertEqual(stopped.exception.code, 2)
                self.assertIn("可能包含密钥", errors.getvalue())
                api_key.assert_not_called()

    def test_agent_reads_pages_then_applies_reviewed_edit(self):
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            source = workspace / "main.py"
            original = BOM_UTF8 + b"def value():\r\n    return 0\r\n"
            updated = BOM_UTF8 + b"def value():\r\n    return 1\r\n"
            source.write_bytes(original)
            (workspace / ".env.local").write_text("DEMO=fake-secret-sentinel", encoding="utf-8")

            responses = [
                lambda: completion(calls=[
                    tool_call("protected", "read", path=".env.local"),
                    tool_call("read-first", "read", path="main.py", limit=1),
                ], reason="tool_calls"),
                lambda: completion(calls=[
                    tool_call("read-next", "read", path="main.py", start_line=2),
                ], reason="tool_calls"),
                lambda: completion(calls=[
                    tool_call("edit", "edit", path="main.py", old="return 0", new="return 1"),
                ], reason="tool_calls"),
                lambda: completion("主函数现在返回 1。"),
            ]
            requests = []

            def mock_response(request, timeout):
                requests.append(json.loads(request.data))
                return responses[len(requests) - 1]()

            def confirm(diff):
                self.assertEqual(source.read_bytes(), original)
                self.assertIn("-    return 0", diff)
                self.assertIn("+    return 1", diff)
                return True

            logs = []
            with patch("deepseek.urlopen", side_effect=mock_response):
                answer = run_agent(workspace, "fake-key", "修改 main.py 的返回值", confirm, logs.append)

            self.assertEqual(answer, "主函数现在返回 1。")
            self.assertEqual(source.read_bytes(), updated)
            self.assertNotIn("fake-secret-sentinel", json.dumps(requests))
            self.assertIn("已保存 main.py。", logs)
            first_results = requests[1]["messages"][-2:]
            self.assertEqual([message["tool_call_id"] for message in first_results],
                             ["protected", "read-first"])
            self.assertFalse(json.loads(first_results[0]["content"])["ok"])
            first_page = json.loads(first_results[1]["content"])
            self.assertEqual(first_page["content"], "   1  def value():")
            self.assertEqual(first_page["next_line"], 2)
            next_page = json.loads(requests[2]["messages"][-1]["content"])
            self.assertEqual(next_page["content"], "   2      return 0")
            saved = json.loads(requests[3]["messages"][-1]["content"])
            self.assertTrue(saved["ok"])

    def test_declining_edit_stops_task_without_writing(self):
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            source = workspace / "main.py"
            source.write_text("print(0)\n", encoding="utf-8")
            calls = [
                tool_call("edit-one", "edit", path="main.py", old="print(0)", new="print(1)"),
                tool_call("edit-two", "edit", path="main.py", old="print(0)", new="print(2)"),
            ]
            confirm = Mock(return_value=False)
            with patch("deepseek.urlopen", return_value=completion(calls=calls, reason="tool_calls")) as send:
                result = run_agent(workspace, "fake-key", "修改 main.py", confirm, Mock())
            self.assertIn("任务已停止", result)
            self.assertEqual(source.read_text(encoding="utf-8"), "print(0)\n")
            confirm.assert_called_once()
            send.assert_called_once()

    def test_agent_creates_reviewed_files_and_runs_real_tests(self):
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            source = "def add(a, b):\n    return a + b\n"
            test = (
                "import os\n"
                "import unittest\n"
                "from add_demo import add\n"
                "class AddTest(unittest.TestCase):\n"
                "    def test_add(self):\n"
                "        self.assertNotIn('DEEPSEEK_API_KEY', os.environ)\n"
                "        self.assertEqual(add(2, 3), 5)\n"
                "        print('add_demo verified')\n"
            )
            calls = [
                tool_call("create-source", "write", path="add_demo.py", content=source),
                tool_call("create-test", "write", path="test_add_demo.py", content=test),
            ]
            replies = [
                completion(calls=calls, reason="tool_calls"),
                completion(calls=[tool_call("tests", "run_tests")], reason="tool_calls"),
                completion("一项测试通过。"),
            ]
            previews = iter([("add_demo.py", "+    return a + b"), ("test_add_demo.py", "+class AddTest")])
            requests = []
            logs = []

            def confirm(preview):
                name, line = next(previews)
                self.assertFalse((workspace / name).exists())
                self.assertIn(f"新建文件 {name}", preview)
                self.assertIn(line, preview)
                return True

            def mock_response(request, timeout):
                requests.append(json.loads(request.data))
                return replies[len(requests) - 1]

            with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "fake-key"}), \
                 patch("deepseek.urlopen", side_effect=mock_response):
                answer = run_agent(workspace, "fake-key", "新建求和函数并运行测试", confirm, logs.append)

            result = json.loads(requests[-1]["messages"][-1]["content"])
            self.assertEqual(answer, "一项测试通过。")
            self.assertEqual((workspace / "add_demo.py").read_bytes(), source.encode("utf-8"))
            self.assertEqual((workspace / "test_add_demo.py").read_bytes(), test.encode("utf-8"))
            self.assertTrue(result["ok"])
            self.assertEqual(result["exit_code"], 0)
            self.assertEqual(result["tests_run"], 1)
            self.assertIn("add_demo verified", result["stdout"])
            self.assertIn("test_add", result["stderr"])
            self.assertIn("run_tests 退出码 0。共运行 1 项测试。测试进程正常完成。", logs)

    def test_declining_new_file_leaves_parent_uncreated(self):
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            calls = [tool_call("create", "write", path="demo/main.py", content="print(1)\n")]
            confirm = Mock(return_value=False)
            with patch("deepseek.urlopen", return_value=completion(calls=calls, reason="tool_calls")):
                result = run_agent(workspace, "fake-key", "创建文件", confirm, Mock())
            self.assertIn("任务已停止", result)
            self.assertFalse((workspace / "demo").exists())
            confirm.assert_called_once()

    def test_write_refuses_files_that_exist_or_appear_during_review(self):
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            existing = workspace / "existing.py"
            competing = workspace / "competing.py"
            existing.write_bytes(b"keep existing")
            calls = [
                tool_call("existing", "write", path=existing.name, content="overwrite"),
                tool_call("competing", "write", path=competing.name, content="overwrite"),
            ]
            replies = [completion(calls=calls, reason="tool_calls"), completion("无法创建。")]

            def confirm(preview):
                self.assertIn(competing.name, preview)
                competing.write_bytes(b"keep competing write")
                return True

            with patch("deepseek.urlopen", side_effect=replies) as send:
                run_agent(workspace, "fake-key", "创建文件", confirm, Mock())
            self.assertEqual(existing.read_bytes(), b"keep existing")
            self.assertEqual(competing.read_bytes(), b"keep competing write")
            self.assertEqual(list(workspace.glob(".write-*.tmp")), [])
            results = [json.loads(message["content"]) for message in
                       json.loads(send.call_args.args[0].data)["messages"][-2:]]
            self.assertTrue(all(not result["ok"] for result in results))

    def test_agent_sends_read_image_as_multimodal_tool_content(self):
        image = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2ioAAAAASUVORK5CYII=")
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            (workspace / "sample.png").write_bytes(image)
            (workspace / "long.txt").write_text("first\nsecond\nthird\n", encoding="utf-8")
            calls = [tool_call("picture", "read", path="sample.png"),
                     tool_call("text", "read", path="long.txt", offset=1, limit=1)]
            replies = [completion(calls=calls, reason="tool_calls"), completion("已读。")]
            with patch("deepseek.urlopen", side_effect=replies) as send:
                run_agent(workspace, "fake-key", "查看两个文件", Mock(), Mock())
            messages = json.loads(send.call_args.args[0].data)["messages"]
            image_result, page = messages[-2:]
            self.assertEqual(image_result["tool_call_id"], "picture")
            part = image_result["content"][1]
            self.assertEqual(part["type"], "image_url")
            media, encoded = part["image_url"]["url"].split(",", maxsplit=1)
            self.assertEqual(media, "data:image/png;base64")
            self.assertEqual(b64decode(encoded), image)
            result = json.loads(page["content"])
            self.assertEqual((result["start_line"], result["remaining_lines"]), (2, 1))

    def test_agent_pro_reports_image_limitation_without_sending_image_content(self):
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            (workspace / "sample.png").write_bytes(b"unused")
            calls = [tool_call("picture", "read", path="sample.png")]
            replies = [completion(calls=calls, reason="tool_calls"), completion("请切换到 Flash。")]
            with patch("deepseek.urlopen", side_effect=replies) as send:
                run_agent(workspace, "fake-key", "查看图片", Mock(), Mock(), model=PRO_MODEL)
            payload = json.loads(send.call_args.args[0].data)
            self.assertEqual(payload["model"], PRO_MODEL)
            result = json.loads(payload["messages"][-1]["content"])
            self.assertFalse(result["ok"])
            self.assertIn("DeepSeek Flash", result["error"])

    def test_write_overwrite_reports_line_counts_and_refuses_review_conflict(self):
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            path = workspace / "notes.txt"
            path.write_bytes(BOM_UTF8 + b"old\r\n")
            calls = [tool_call("write1", "write", path=path.name, content="one\ntwo\n", overwrite=True),
                     tool_call("write2", "write", path=path.name, content="outdated\n", overwrite=True)]
            first = True

            def confirm(preview):
                nonlocal first
                if first:
                    self.assertIn("原来 1 行，写入后 2 行", preview)
                    self.assertEqual(path.read_bytes(), BOM_UTF8 + b"old\r\n")
                    first = False
                else:
                    self.assertEqual(path.read_bytes(), BOM_UTF8 + b"one\r\ntwo\r\n")
                    path.write_bytes(b"external change\n")
                return True

            replies = [completion(calls=calls, reason="tool_calls"), completion("完成。")]
            with patch("deepseek.urlopen", side_effect=replies) as send:
                run_agent(workspace, "fake-key", "完整替换内容", confirm, Mock())
            messages = json.loads(send.call_args.args[0].data)["messages"]
            saved, conflict = (json.loads(message["content"]) for message in messages[-2:])
            self.assertEqual((saved["old_lines"], saved["new_lines"]), (1, 2))
            self.assertFalse(saved["created"])
            self.assertFalse(conflict["ok"])
            self.assertEqual(path.read_bytes(), b"external change\n")

    def test_agent_command_is_reviewed_and_reports_failure_and_truncation(self):
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            command = ('python -c "import os, sys; print(\'x\'*9000); print(os.getcwd()); '
                       'print(\'failed\', file=sys.stderr); sys.exit(7)"')
            calls = [tool_call("shell", "bash", command=command, timeout=15)]
            replies = [completion(calls=calls, reason="tool_calls"), completion("退出码为 7。")]
            confirm_command = Mock(return_value=True)
            errors = Mock()
            with patch("deepseek.urlopen", side_effect=replies) as send:
                run_agent(workspace, "fake-key", "运行命令", Mock(), Mock(),
                          confirm_command=confirm_command, report_error=errors, interpreter=Path(sys.executable))
            confirm_command.assert_called_once()
            self.assertIn(command, confirm_command.call_args.args[0])
            errors.assert_called_once()
            result = json.loads(json.loads(send.call_args.args[0].data)["messages"][-1]["content"])
            self.assertEqual(result["exit_code"], 7)
            self.assertIn(str(workspace), result["stdout"])
            self.assertEqual(result["stderr"].strip(), "failed")
            self.assertTrue(result["output_truncated"])
            self.assertFalse(result["ok"])

    def test_shell_command_stops_at_timeout(self):
        command = 'python -c "import time; print(\'started\', flush=True); time.sleep(15)"'
        with TemporaryDirectory() as directory:
            result = run_project_command(Path(directory).resolve(), command, timeout=3)
        self.assertIn("started", result["stdout"])
        self.assertTrue(result["timed_out"])

    def test_script_runner_keeps_normal_output_and_tracebacks_separate(self):
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            script = workspace / "broken.py"
            script.write_text("print('普通输出')\nraise RuntimeError('错误详情')\n", encoding="utf-8")
            output, errors = [], []
            code = run_python_file(Path(sys.executable), script, workspace, output.append, Event(),
                                   error_output=errors.append)
        self.assertEqual(code, 1)
        self.assertEqual("".join(output), "普通输出\n")
        self.assertIn("RuntimeError: 错误详情", "".join(errors))

    def test_stop_closes_pending_model_socket(self):
        with socket.create_server(("127.0.0.1", 0)) as listener:
            listener.settimeout(5)
            proxy = f"http://127.0.0.1:{listener.getsockname()[1]}"
            stop = Event()
            with patch.dict("os.environ", {"https_proxy": proxy, "no_proxy": ""}), ThreadPoolExecutor() as executor:
                request = executor.submit(request_completion, "fixture-key", [{"role": "user", "content": "hello"}], stop=stop)
                try:
                    with listener.accept()[0] as upstream, upstream.makefile("rb") as stream:
                        upstream.settimeout(5)
                        self.assertIn(b"CONNECT api.deepseek.com:443", stream.readline())
                        while stream.readline() not in (b"\r\n", b""):
                            pass
                        stop.set()
                        try:
                            self.assertEqual(upstream.recv(4096), b"")
                        except ConnectionResetError:
                            pass
                    with self.assertRaises(CancelledError):
                        request.result(timeout=5)
                finally:
                    stop.set()

    def test_backend_streams_review_and_accepts_stop_from_second_connection(self):
        def pending_agent(_workspace, _api_key, _instruction, _confirm, _report, *, confirm_command, **_kwargs):
            confirm_command("python -m unittest")
            self.fail("A stopped command must never be approved")

        def request(port, path, data=None):
            connection = HTTPConnection("127.0.0.1", port, timeout=5)
            headers = {"Content-Type": "application/json"}
            connection.request("POST", path, json.dumps(data) if data is not None else None, headers)
            return connection, connection.getresponse()

        def event(response, name):
            self.assertEqual(response.readline().decode().strip(), f"event: {name}")
            payload = json.loads(response.readline().decode().removeprefix("data: "))
            self.assertEqual(response.readline(), b"\n")
            return payload

        with TemporaryDirectory() as directory, AgentServer(0, Path(directory), "fake-key") as server, \
             patch("backend.run_agent", side_effect=pending_agent):
            server_thread = Thread(target=server.serve_forever)
            server_thread.start()
            try:
                stream, response = request(server.server_port, "/tasks", {"instruction": "run a test"})
                try:
                    self.assertEqual(response.headers.get_content_type(), "text/event-stream")
                    task_id = event(response, "started")["task_id"]
                    self.assertEqual(event(response, "review")["kind"], "command")
                    stop_request, stopped = request(server.server_port, f"/tasks/{task_id}/stop")
                    try:
                        self.assertEqual(stopped.status, 200)
                        self.assertTrue(json.loads(stopped.read())["ok"])
                    finally:
                        stop_request.close()
                    self.assertIn("已停止", event(response, "stopped")["text"])
                finally:
                    stream.close()
            finally:
                server.stop_active()
                server.shutdown()
                server_thread.join()

    def test_test_runner_reports_empty_and_failed_runs(self):
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            result = run_project_tests(workspace)
            self.assertFalse(result["ok"])
            self.assertIn(result["exit_code"], (0, 5))
            self.assertEqual(result["tests_run"], 0)
            self.assertIn("未发现", result["message"])

            (workspace / "test_failed.py").write_text(
                "import unittest\n"
                "class BrokenTest(unittest.TestCase):\n"
                "    def test_failure(self):\n"
                "        self.fail('example failure')\n",
                encoding="utf-8",
            )
            result = run_project_tests(workspace)
            self.assertFalse(result["ok"])
            self.assertEqual(result["exit_code"], 1)
            self.assertEqual(result["tests_run"], 1)
            self.assertIn("example failure", result["stderr"])


if __name__ == "__main__":
    unittest.main()
