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

    @property
    def label_value(self) -> str:
        """The value as shown, as plain text: a DataTable's column filter lists
        it, where links or badges of the cell would be out of place."""
        return html.unescape(strip_tags(self.display_value)).strip()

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
