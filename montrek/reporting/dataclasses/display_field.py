import datetime
import html
from dataclasses import dataclass

from django.utils.html import strip_tags
from django.utils.safestring import SafeString


@dataclass
class DisplayField:
    name: str
    display_value: str
    style_attrs_str: str
    td_classes_str: str
    hover_text: str | None
    value: str | float | bool | None
    help_text: str = ""
    # Text for the column filter where the cell shows no text, e.g. an icon
    label: str | None = None

    @property
    def label_value(self) -> str:
        """The value as the column filter lists it, as plain text. Markup, such
        as links or badges, keeps only its text; plain text stays literal, as
        the cell shows it."""
        if self.label is not None:
            return self.label
        if isinstance(self.display_value, SafeString):
            return html.unescape(strip_tags(self.display_value)).strip()
        return self.display_value

    @property
    def order_value(self) -> str:
        """The raw value as DataTables sorts and searches it: not localised, so
        numbers stay numbers and dates sort as ISO strings. Values rendered as
        HTML, such as links, sort by their text. Plain text, unescaped."""
        # NaN, the missing value of a DataFrame, is the one value unequal to
        # itself; as "nan" it would make DataTables sort the column as text.
        if self.value is None or self.value != self.value:
            return ""
        if isinstance(self.value, datetime.date):
            return self.value.isoformat()
        if isinstance(self.value, SafeString):
            return html.unescape(strip_tags(self.value)).strip()
        return str(self.value)
