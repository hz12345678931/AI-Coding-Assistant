"""在桌面助手中打开本文件，点击「运行」查看演示步骤。"""

GUIDE = """\
周末记账 · AI 编程助手演示

在桌面助手中把 demo_project 打开为项目文件夹。
选择可用的 Python 解释器。所有示例都使用 Python 标准库。

1. 运行报表
   打开 run_budget.py，点「运行」。输出会列出三类开销，合计 ¥60.00。

2. 搜索与跳转
   按 Ctrl+Shift+F 搜索 totals_by_category。双击结果可以跳到定义、调用或测试所在行。

3. 停止进程
   运行 live_progress.py。进度会逐条出现，在完成前点「停止运行」。

4. 解释报错
   运行 debug_budget.py。手工录入的记录能正常汇总，导入的金额是字符串，会触发 TypeError。
   填入 DeepSeek API Key，在「聊天」模式点「解释这次输出」附上实际运行结果，再发送下面的问题。
   「请根据这次回溯，指出哪一行报错、数据类型从哪里来的，并给出最小修复。」

5. Debug 演示编辑失败与重试
   切换到「运行任务」，发送下面的指令，并打开「工具日志」。
   「请读取 debug_budget.py，修复 main() 中导入金额是字符串的问题。为演示错误恢复，
   第一次请用 edit，old 只填写带四个空格缩进的 totals = totals_by_category(expenses) 这一行，
   new 填转换金额后的汇总语句。
   收到原文出现多次的报错后，请用 main() 中的上下文重新定位，只在导入这处把金额转成 int，
   保留原始记录。修改获确认后，请运行 python debug_budget.py 验证结果。」
   第一次编辑会在「工具日志」显示「要替换的原文出现了多次」。
   第二次弹出差异时，确认只改了 main() 里的汇总，再确认运行命令。
   成功时会看到手工录入合计 ¥20.00、报销合计 ¥50.00，并且退出码为 0。
   要重新演示，把 main() 中改过的汇总行恢复为 totals = totals_by_category(expenses) 并保存。

6. 运行测试与回看记录
   本地可以直接运行 test_budget.py，输出会显示 4 项测试通过。
   也可以切换到「运行任务」，让助手运行同一组测试。
   「请运行 python -m unittest discover -v，根据实际结果汇报。」
   确认执行命令后，在「工具日志」查看结果，结束后打开「任务历史…」回看。

还可以在 budget.py 中选中 totals_by_category 函数，在「聊天」模式问「这段代码怎么处理退款？」
要演示自动补全，勾选「自动补全」，在 budget.py 的空白行输入 def average_expense( 后稍等。
出现灰色建议后可以按 Tab 接受，再用 Ctrl+Z 撤销演示时的编辑。
"""


if __name__ == "__main__":
    print(GUIDE)
