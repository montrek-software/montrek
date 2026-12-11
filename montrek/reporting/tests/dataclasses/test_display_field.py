from django.test import SimpleTestCase

from django.utils.safestring import SafeString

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
        field = self.display_field(
            SafeString('<a href="/item/1/" class="link">\n  Item A\n</a>')
        )
        self.assertEqual(field.label_value, "Item A")

    def test_shows_the_text_of_a_badge_with_entities(self):
        field = self.display_field(
            SafeString('<span class="badge">R&amp;D &lt;intern&gt;</span>')
        )
        self.assertEqual(field.label_value, "R&D <intern>")

    def test_is_empty_for_an_empty_cell(self):
        self.assertEqual(self.display_field("").label_value, "")

    def test_keeps_plain_text_with_html_like_characters_literal(self):
        # Plain text is escaped by the cell's template, so it shows as written
        field = self.display_field("R&D <intern>")
        self.assertEqual(field.label_value, "R&D <intern>")

    def test_an_element_label_replaces_the_cell_text(self):
        field = self.display_field(SafeString('<i class="bi bi-check"></i>'))
        field.label = "Ja"
        self.assertEqual(field.label_value, "Ja")
