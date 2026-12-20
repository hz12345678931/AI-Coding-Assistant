"""用整数分汇总支出，负数金额表示退款。"""

from collections.abc import Iterable


def totals_by_category(expenses: Iterable[tuple[str, int]]) -> dict[str, int]:
    """按类别汇总支出，保留类别第一次出现的顺序。"""
    totals: dict[str, int] = {}
    for category, amount_in_fen in expenses:
        totals[category] = totals.get(category, 0) + amount_in_fen
    return totals


def format_yuan(amount_in_fen: int) -> str:
    """把整数分显示为保留两位小数的人民币金额。"""
    sign = "-" if amount_in_fen < 0 else ""
    yuan, fen = divmod(abs(amount_in_fen), 100)
    return f"{sign}¥{yuan}.{fen:02d}"
