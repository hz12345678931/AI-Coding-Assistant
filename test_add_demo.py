import unittest

from add_demo import add


class TestAddDemo(unittest.TestCase):
    def test_add_two_and_three(self):
        self.assertEqual(add(2, 3), 5)


if __name__ == "__main__":
    unittest.main()
