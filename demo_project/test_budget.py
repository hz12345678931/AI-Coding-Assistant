"""周末记账示例的单元测试。"""

import unittest

from budget import format_yuan, totals_by_category


class BudgetTests(unittest.TestCase):
    def test_combines_expenses_in_the_same_category(self) -> None:
        expenses = [("餐饮", 2800), ("交通", 750), ("餐饮", 1200)]
        self.assertEqual(totals_by_category(expenses), {"餐饮": 4000, "交通": 750})

    def test_subtracts_refunds(self) -> None:
        expenses = [("购物", 1500), ("购物", -200)]
        self.assertEqual(totals_by_category(expenses), {"购物": 1300})

    def test_handles_an_empty_statement(self) -> None:
        self.assertEqual(totals_by_category([]), {})

    def test_formats_amounts_with_two_decimal_places(self) -> None:
        for amount_in_fen, expected in [(4025, "¥40.25"), (5, "¥0.05"), (-200, "-¥2.00"), (0, "¥0.00")]:
            with self.subTest(amount_in_fen=amount_in_fen):
                self.assertEqual(format_yuan(amount_in_fen), expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
