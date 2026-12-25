import unittest

from core.benchmark import build_modes, parse_args
from core.json_loader import load_table, sql_type
from core.query_generator import lit
from core.schema_reader import _guess_relations
from visualization import plots


class CoreFixTests(unittest.TestCase):
    def test_lit_handles_null_and_booleans(self):
        self.assertEqual(lit(None), "NULL")
        self.assertEqual(lit(True), "1")
        self.assertEqual(lit(False), "0")
        self.assertEqual(lit("a'b"), "'a''b'")

    def test_sql_types_handle_mixed_numeric_values(self):
        self.assertEqual(
            sql_type({"kinds": {"bool", "int"}, "maxlen": 1}),
            "BIGINT",
        )
        self.assertEqual(
            sql_type({"kinds": {"bool", "float"}, "maxlen": 1}),
            "DOUBLE",
        )

    def test_load_table_rejects_empty_and_malformed_records(self):
        class UnusedConnection:
            pass

        with self.assertRaises(ValueError):
            load_table(UnusedConnection(), "orders", [])
        with self.assertRaises(ValueError):
            load_table(UnusedConnection(), "orders", ["not a dict"])

    def test_guess_relations_handles_plural_y_names(self):
        schema = {
            "categories": {
                "columns": [{"name": "id", "type": "int", "category": "numeric", "key": "PRI"}],
                "indexes": {},
                "fks": [],
                "rows": 2,
            },
            "items": {
                "columns": [
                    {"name": "category_id", "type": "int", "category": "numeric", "key": "MUL"},
                    {"name": "name", "type": "varchar", "category": "text", "key": ""},
                ],
                "indexes": {},
                "fks": [],
                "rows": 2,
            },
        }
        _guess_relations(schema)
        self.assertEqual(schema["items"]["fks"][0]["ref_table"], "categories")

    def test_build_modes_handles_missing_column_metadata(self):
        schema = {"orders": {"columns": [{"name": "status", "type": "varchar", "category": "text", "key": ""}]}}
        queries = {
            "q": {"table": "orders", "kind": "equality", "cols": ["status"], "sql": "SELECT 1"}
        }
        modes = build_modes(schema, queries)
        self.assertEqual(len(modes["single"]), 1)

    def test_parse_args_accepts_explicit_arguments(self):
        args = parse_args(["input.json", "--fractions", "0.1", "1.0"])
        self.assertEqual(args.fractions, [0.1, 1.0])
        self.assertEqual(args.json_path, "input.json")

    def test_importing_plots_has_no_immediate_file_requirement(self):
        self.assertTrue(callable(plots.create_plots))


if __name__ == "__main__":
    unittest.main()
