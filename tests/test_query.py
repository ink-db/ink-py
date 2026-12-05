import unittest

from inkpy.errors import InkError
from inkpy.query import bind_parameters, parse_append, parse_query_file


class QueryTests(unittest.TestCase):
    def test_parses_nested_named_query_blocks(self):
        queries = parse_query_file(
            '-- #{ sales\n'
            '-- # { list\n'
            'READ FROM "sales" WHERE amount >= :minimum\n'
            '-- # }\n'
            '-- #}\n'
        )
        self.assertEqual(
            queries,
            {"sales.list": 'READ FROM "sales" WHERE amount >= :minimum'},
        )

    def test_binds_json_values_without_changing_quoted_text(self):
        bound = bind_parameters(
            'READ FROM "sales" WHERE label = ":ignored" AND amount >= :minimum',
            {"minimum": 4.5},
        )
        self.assertEqual(
            bound,
            'READ FROM "sales" WHERE label = ":ignored" AND amount >= 4.5',
        )
        with self.assertRaises(InkError):
            bind_parameters("READ FROM t WHERE amount = :amount", {})

    def test_parses_append_payload_with_nested_json(self):
        table, data = parse_append(
            'APPEND TO "sáles" {"customer":"Acme","meta":{"source":"web"}}'
        )
        self.assertEqual(table, "sáles")
        self.assertEqual(data["meta"]["source"], "web")

    def test_rejects_duplicate_and_unclosed_query_blocks(self):
        with self.assertRaises(InkError):
            parse_query_file(
                '-- #{ q\nREAD FROM "sales"\n-- #}\n'
                '-- #{ q\nREAD FROM "orders"\n-- #}\n'
            )
        with self.assertRaises(InkError):
            parse_query_file('-- #{ q\nREAD FROM "sales"\n')


if __name__ == "__main__":
    unittest.main()
