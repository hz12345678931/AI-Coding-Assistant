"""演示编辑工具遇到重复原文时如何重新定位。"""


def current_greeting() -> str:
    return "hello"


def imported_greeting() -> str:
    return "helo"


if __name__ == "__main__":
    greeting = current_greeting()
    if greeting != "hello":
        raise ValueError(f"当前问候语应为 'hello'，实际为 {greeting!r}。")
    if imported_greeting() != "helo":
        raise ValueError("导入的原始问候语应保留为 'helo'。")
    print(greeting)
