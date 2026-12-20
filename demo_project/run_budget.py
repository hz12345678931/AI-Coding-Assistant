"""运行本文件，查看一份周末开销报表。"""

from budget import format_yuan, totals_by_category


def main() -> None:
    expenses = [
        ("餐饮", 2850),
        ("交通", 650),
        ("餐饮", 1200),
        ("购物", 1500),
        ("购物", -200),  # 退掉其中一件商品。
    ]
    totals = totals_by_category(expenses)

    print("周末开销")
    for category, amount_in_fen in totals.items():
        print(f"{category}  {format_yuan(amount_in_fen)}")
    print(f"合计  {format_yuan(sum(totals.values()))}")


if __name__ == "__main__":
    main()
