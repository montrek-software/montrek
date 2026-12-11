import json
from collections.abc import Sequence
from typing import Any

from reporting.dataclasses import table_elements as te


class DatatableColumnControl:
    """The ColumnControl option of each column of a DataTable.

    A column offers sorting where it can be sorted, and a menu with the search
    and the list of its values where it can be filtered. The result is the
    ``columnDefs`` option of DataTables, so the page passes it on as it is.

    No column declares its type: DataTables detects it from the values, which
    keeps columns with mixed values (a number column with a text value) on the
    text search. The placeholders of the number and date searches are page
    defaults, see ``data-search-placeholders``.
    """

    def __init__(self, table_elements: Sequence[te.TableElement]):
        self.table_elements = table_elements

    def column_defs(self) -> list[dict[str, Any]]:
        return [
            {"targets": index, "columnControl": self._column_control(element)}
            for index, element in enumerate(self.table_elements)
        ]

    def to_json(self) -> str:
        return json.dumps(self.column_defs())

    def _column_control(self, element: te.TableElement) -> list[Any]:
        content: list[Any] = []
        menu: list[Any] = []
        if element.sortable:
            content.append("order")
            menu += ["orderAsc", "orderDesc", "spacer"]
        if element.is_filterable:
            menu += ["search", self._search_list()]
            content.append(menu)
        return content

    @staticmethod
    def _search_list() -> dict[str, str]:
        """The list shows each value as the cell's text (``data-cc-label``),
        while it filters by the raw value (``data-search``). ``ccLabel`` is the
        data type the page's column renderer answers with the text."""
        return {"extend": "searchList", "orthogonal": "ccLabel"}
