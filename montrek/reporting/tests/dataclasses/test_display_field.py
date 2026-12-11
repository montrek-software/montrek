from django.test import SimpleTestCase

from reporting.dataclasses.display_field import DisplayField


class TestDisplayFieldLabelValue(SimpleTestCase):
    @staticmethod
    def display_field(display_value: str) -> DisplayField:
        return DisplayField(
            name="field",
            display_value=display_value,
            style_attrs_str="",
            td_classes_str="",
            hover_text=None,
            value=None,
        )

    def test_keeps_the_formatted_value(self):
        field = self.display_field("1.234,50 €")
        self.assertEqual(field.label_value, "1.234,50 €")

    def test_shows_the_text_of_a_link(self):
        field = self.display_field('<a href="/item/1/" class="link">\n  Item A\n</a>')
        self.assertEqual(field.label_value, "Item A")

    def test_shows_the_text_of_a_badge_with_entities(self):
        field = self.display_field('<span class="badge">R&amp;D &lt;intern&gt;</span>')
        self.assertEqual(field.label_value, "R&D <intern>")

    def test_is_empty_for_an_empty_cell(self):
        self.assertEqual(self.display_field("").label_value, "")
