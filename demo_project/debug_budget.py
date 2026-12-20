"""演示导入金额的类型错误，以及编辑工具如何处理重复原文。"""

from budget import format_yuan, totals_by_category


def show_manual_total() -> None:
    expenses = [("办公", 2000)]
    totals = totals_by_category(expenses)
    print(f"手工录入合计 {format_yuan(sum(totals.values()))}", flush=True)


def main() -> None:
    show_manual_total()
    expenses = [
        ("餐饮", "2350"),
        ("交通", "1250"),
        ("餐饮", "1400"),
    ]

    print(f"正在汇总 {len(expenses)} 条导入的报销记录…", flush=True)
    totals = totals_by_category(expenses)
    print(f"报销合计 {format_yuan(sum(totals.values()))}")


if __name__ == "__main__":
    main()
