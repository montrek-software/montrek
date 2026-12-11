from django.test import SimpleTestCase, override_settings

from reporting.dataclasses.datatable_captions import DataTableCaptions


class TestDataTableCaptions(SimpleTestCase):
    @override_settings(LANGUAGE_CODE="de")
    def test_language_is_german_for_a_german_setup(self):
        language = DataTableCaptions.language()
        self.assertEqual(language["search"], "Suchen:")
        self.assertEqual(
            language["columnControl"]["search"]["number"]["greater"], "Größer als"
        )
        self.assertEqual(
            language["columnControl"]["search"]["datetime"]["greater"], "Nach"
        )
        self.assertNotIn("montrek", language)
        self.assertEqual(str(DataTableCaptions.RESET_FILTERS), "Filter zurücksetzen")

    @override_settings(LANGUAGE_CODE="en-us")
    def test_language_is_english_otherwise(self):
        language = DataTableCaptions.language()
        self.assertEqual(language["search"], "Search:")
        self.assertEqual(
            language["columnControl"]["search"]["number"]["greater"], "Greater than"
        )
        self.assertEqual(
            language["columnControl"]["search"]["datetime"]["greater"], "After"
        )
        self.assertNotIn("montrek", language)
        self.assertEqual(str(DataTableCaptions.RESET_FILTERS), "Reset filters")

    @override_settings(LANGUAGE_CODE="de")
    def test_plural_forms_keep_their_datatables_keys(self):
        entries = DataTableCaptions.language()["entries"]
        self.assertEqual(entries, {"_": "Einträge", "1": "Eintrag"})
