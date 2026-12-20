# AI-Coding-Assistant

基于 Python 和 DeepSeek 的 Windows AI 编程助手。在同一个窗口里浏览项目、修改代码、运行脚本，还可以把一段代码或一次报错交给 AI 分析。助手提出修改时，你可以逐行查看差异，再决定是否保存。

[版本发布](https://github.com/hz12345678931/AI-Coding-Assistant/releases) · [从源码启动](#从源码启动) · [动手演示](#动手演示) · [运行测试](#运行测试)

## 快速体验

**编辑文件、搜索项目和运行 Python 都可以离线完成。** 使用 AI 对话、自动补全和 Agent 任务时，需要联网并填写自己的 DeepSeek API Key。

1. 打开 [Releases](https://github.com/hz12345678931/AI-Coding-Assistant/releases)，在版本附件中找到 `AI-Coding-Assistant-v1.0.0-Windows-x64-Installer.zip`。如果没有安装包，可在拿到源码后按下方步骤启动。
2. 解压后运行 `AI-Coding-Assistant-Setup-v1.0.0-x64.exe`。安装版自带 Python 3.12 和 MCP 时间服务。
3. 双击桌面的「我的 AI 编程助手」。在左侧示例项目里打开 `test_add_demo.py`，点击「▶ 运行」。底部出现 `Ran 1 test` 和 `OK`，说明示例测试通过了。

用「文件 → 打开项目…」切换到自己的项目。如果项目有独立的虚拟环境，可在「Python 环境」中选择对应的解释器。

## 主要功能

| 想做什么 | 在软件里怎么操作 |
| --- | --- |
| 找到一段代码 | 按 `Ctrl+Shift+F` 搜索项目，双击结果跳到对应行。可以同时打开多个文件。 |
| 看懂报错 | 运行脚本后点「解释这次输出」，检查附带的脚本、输出和退出码，再发送给助手。 |
| 询问几行代码 | 在编辑区选中代码，选择「聊天」，输入问题后按 `Ctrl+Enter`。 |
| 补全 Python 代码 | 勾选「自动补全」，输入后稍等。按 `Tab` 接受建议，按 `Esc` 取消。 |
| 修改当前文件 | 选择「预览修改」，在「修改预览」里检查差异，点击「应用修改」保存。 |
| 让 Agent 完成任务 | 选择「运行任务」，让助手读取多个文件、提出修改或运行测试。可在「工具日志」查看执行过程，也可以中途停止。 |

## 从源码启动

在 Windows x64 上安装带 Tcl/Tk 的 Python 3.12。下载并解压源码，或用 Git 克隆仓库。在包含 `desktop.py` 的目录中打开 PowerShell，执行以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -X utf8 .\desktop.py
```

桌面程序默认打开当前目录。需要使用 AI 时，点击右上角「API Key…」，填入密钥并点击「完成」。聊天可选 DeepSeek Flash 或 Pro，图片读取和代码补全使用 Flash。

<details>
<summary>启用并验证 MCP 时间工具（源码版可选）</summary>

在项目根目录打开另一个 PowerShell 窗口，安装依赖后直接查询上海时间。这个检查不需要调用模型。

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\requirements-mcp.txt
.\.venv\Scripts\python.exe -X utf8 .\mcp_time.py Asia/Shanghai
```

成功后会输出服务名称、协议版本、时区和时间。也可以在「运行任务」中输入“请用 MCP 时间工具查询上海现在几点”，然后在「工具日志」里查看调用结果。

</details>

## 动手演示

源码中的 `demo_project` 是一个周末记账示例。通过「文件 → 打开项目…」选择这个文件夹，就可以演示从发现错误到验证修复的过程。

1. **运行报表。** 打开 `run_budget.py` 并点击「运行」。应看到餐饮 ¥40.50、交通 ¥6.50、购物 ¥13.00，合计 **¥60.00**。
2. **复现错误。** 运行 `debug_budget.py`。示例故意把导入的金额保留为字符串，与整数相加时会出现 `TypeError`。
3. **让助手定位问题。** 点击「解释这次输出」，确认引用内容后发送“请指出出错的行，说明金额的数据类型从哪里来，并给出最小修复方案。”
4. **检查修改。** 打开 `debug_budget.py`，选择「预览修改」，输入“只在 main() 汇总前把导入的金额转换为整数，保留原始记录和手工录入逻辑。”确认差异后再应用。
5. **验证结果。** 重新运行 `debug_budget.py`，应看到手工录入合计 **¥20.00**、报销合计 **¥50.00**。再运行 `test_budget.py` 检查分类汇总和退款计算。

## 运行测试

在仓库根目录分别运行主程序测试和记账示例测试。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -v
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s demo_project -v
```

主程序测试覆盖代码补全、文件修改确认、命令超时、脚本输出和后端任务中断等场景。测试使用模拟的模型响应，无需真实密钥。记账示例另有 4 项测试。

## 项目结构

| 文件或目录 | 作用 |
| --- | --- |
| `desktop.py`、`source_editor.py`、`project_tree.py` | Tkinter 桌面窗口、代码编辑器和项目文件树 |
| `agent.py`、`deepseek.py` | Agent 工具调用、模型对话和代码补全 |
| `file_edit.py`、`python_runner.py`、`project_shell.py` | 文件差异、脚本运行和命令执行 |
| `app.py`、`backend.py` | 命令行入口和独立 HTTP 后端 |
| `mcp_time.py`、`requirements-mcp.txt` | MCP 时间工具及依赖 |
| `demo_project/` | 记账演示、调试练习和测试 |
| `packaging/` | Windows 启动器和安装包构建脚本 |

<details>
<summary>命令行和独立后端</summary>

从项目根目录运行以下命令，查看带行号的示例代码。

```powershell
.\.venv\Scripts\python.exe .\app.py .\add_demo.py
```

如需独立运行 Agent 后端，执行以下命令。程序会从 `DEEPSEEK_API_KEY` 环境变量读取密钥，或提示在终端中输入。

```powershell
.\.venv\Scripts\python.exe -X utf8 .\backend.py
```

服务监听本机 `127.0.0.1:8765`。在另一个 PowerShell 窗口发送只读任务，通过 SSE 查看事件。

```powershell
'{"instruction":"Read add_demo.py and explain what it returns."}' |
  curl.exe -N -H 'Content-Type: application/json' --data-binary '@-' 'http://127.0.0.1:8765/tasks'
```

</details>

## 数据与权限

- 使用 AI 功能时，问题、引用的代码、运行输出或任务读取的文件内容可能会发送给 DeepSeek。开启自动补全后，也会发送光标附近的代码。
- 桌面端的密钥仅在本次运行期间使用。任务历史保存在当前项目的 `.ai-history/` 中，请勿将密钥、`.env` 或私人任务记录提交到仓库。
- Agent 写入文件和执行命令前会请求确认。请核对文件路径、修改内容和命令，尤其是会影响项目目录之外文件的操作。
