import json

from django.test import SimpleTestCase, override_settings

from reporting.dataclasses import table_elements as te
from reporting.modules.datatable_column_control import DatatableColumnControl

SEARCH = "search"
SEARCH_LIST = {"extend": "searchList", "orthogonal": "ccLabel"}
SORT_AND_FILTER_MENU = ["orderAsc", "orderDesc", "spacer", SEARCH, SEARCH_LIST]


class TestDatatableColumnControl(SimpleTestCase):
    @staticmethod
    def column_defs(*elements: te.TableElement) -> list[dict]:
        return DatatableColumnControl(elements).column_defs()

    def test_sortable_and_filterable_column_has_order_and_a_menu_of_both(self):
        defs = self.column_defs(te.StringTableElement(name="A", attr="a"))
        self.assertEqual(
            defs,
            [{"targets": 0, "columnControl": ["order", SORT_AND_FILTER_MENU]}],
        )

    def test_unsortable_column_has_only_the_filter_menu(self):
        defs = self.column_defs(
            te.StringTableElement(name="A", attr="a", sortable=False)
        )
        self.assertEqual(
            defs, [{"targets": 0, "columnControl": [[SEARCH, SEARCH_LIST]]}]
        )

    def test_unfilterable_column_has_only_the_order_button(self):
        defs = self.column_defs(
            te.StringTableElement(name="A", attr="a", filterable=False)
        )
        self.assertEqual(defs, [{"targets": 0, "columnControl": ["order"]}])

    def test_column_by_default_unfilterable_has_no_filter_menu(self):
        defs = self.column_defs(te.IconTableElement(name="A", attr="a"))
        self.assertEqual(defs, [{"targets": 0, "columnControl": ["order"]}])

    def test_column_that_is_neither_sortable_nor_filterable_has_no_control(self):
        defs = self.column_defs(
            te.StringTableElement(name="A", attr="a", sortable=False, filterable=False)
        )
        self.assertEqual(defs, [{"targets": 0, "columnControl": []}])

    def test_each_column_is_targeted_by_its_index(self):
        defs = self.column_defs(
            te.StringTableElement(name="A", attr="a"),
            te.StringTableElement(name="B", attr="b", filterable=False),
            te.StringTableElement(name="C", attr="c"),
        )
        self.assertEqual([d["targets"] for d in defs], [0, 1, 2])
        self.assertEqual(defs[1]["columnControl"], ["order"])

    def test_payload_entries_do_not_share_state(self):
        defs = self.column_defs(
            te.StringTableElement(name="A", attr="a"),
            te.StringTableElement(name="B", attr="b"),
        )
        defs[0]["columnControl"][1][-1]["orthogonal"] = "changed"
        self.assertEqual(defs[1]["columnControl"][1][-1], SEARCH_LIST)

    @override_settings(LANGUAGE_CODE="en-us")
    def test_number_column_search_has_the_number_placeholder(self):
        for element in (
            te.FloatTableElement(name="A", attr="a"),
            te.IntTableElement(name="A", attr="a"),
            te.EuroTableElement(name="A", attr="a"),
        ):
            with self.subTest(element=type(element).__name__):
                menu = self.column_defs(element)[0]["columnControl"][1]
                self.assertIn({"extend": "search", "placeholder": "e.g. 1234.5"}, menu)
                self.assertNotIn(SEARCH, menu)

    @override_settings(LANGUAGE_CODE="en-us")
    def test_date_column_search_has_the_date_placeholder(self):
        for element in (
            te.DateTableElement(name="A", attr="a"),
            te.DateTimeTableElement(name="A", attr="a"),
        ):
            with self.subTest(element=type(element).__name__):
                menu = self.column_defs(element)[0]["columnControl"][1]
                self.assertIn(
                    {"extend": "search", "placeholder": "e.g. 2024-07-13"}, menu
                )

    @override_settings(LANGUAGE_CODE="de")
    def test_placeholders_follow_the_language(self):
        menu = self.column_defs(te.FloatTableElement(name="A", attr="a"))[0][
            "columnControl"
        ][1]
        self.assertIn({"extend": "search", "placeholder": "z. B. 1234.5"}, menu)

    def test_placeholder_of_an_unsortable_number_column(self):
        defs = self.column_defs(
            te.FloatTableElement(name="A", attr="a", sortable=False)
        )
        self.assertEqual(
            defs[0]["columnControl"],
            [[{"extend": "search", "placeholder": "e.g. 1234.5"}, SEARCH_LIST]],
        )

    def test_text_column_search_has_no_placeholder(self):
        menu = self.column_defs(te.StringTableElement(name="A", attr="a"))[0][
            "columnControl"
        ][1]
        self.assertIn(SEARCH, menu)

    def test_payload_is_json_serialisable(self):
        payload = DatatableColumnControl(
            [te.FloatTableElement(name="A", attr="a")]
        ).to_json()
        self.assertEqual(json.loads(payload)[0]["targets"], 0)

    def test_number_column_declares_the_number_type(self):
        defs = self.column_defs(te.FloatTableElement(name="A", attr="a"))
        self.assertEqual(defs[0]["type"], "num")

    def test_date_column_declares_the_date_type(self):
        defs = self.column_defs(te.DateTableElement(name="A", attr="a"))
        self.assertEqual(defs[0]["type"], "date")

    def test_text_column_leaves_the_type_to_datatables(self):
        defs = self.column_defs(te.StringTableElement(name="A", attr="a"))
        self.assertNotIn("type", defs[0])
