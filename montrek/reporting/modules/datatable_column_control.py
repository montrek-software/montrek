import json
from collections.abc import Sequence
from typing import Any

from reporting.dataclasses import table_elements as te
from reporting.dataclasses.datatable_captions import DataTableCaptions


class DatatableColumnControl:
    """The ColumnControl option of each column of a DataTable.

    A column offers sorting where it can be sorted, and a menu with the search
    and the list of its values where it can be filtered. The result is the
    ``columnDefs`` option of DataTables, so the page passes it on as it is.
    """

    def __init__(self, table_elements: Sequence[te.TableElement]):
        self.table_elements = table_elements

    def column_defs(self) -> list[dict[str, Any]]:
        return [
            self._column_def(index, element)
            for index, element in enumerate(self.table_elements)
        ]

    def _column_def(self, index: int, element: te.TableElement) -> dict[str, Any]:
        column_def: dict[str, Any] = {
            "targets": index,
            "columnControl": self._column_control(element),
        }
        data_type = self._data_type(element)
        if data_type is not None:
            column_def["type"] = data_type
        return column_def

    @staticmethod
    def _data_type(element: te.TableElement) -> str | None:
        """The type DataTables gives the column. The search input follows this
        type, and the placeholder belongs to that input, so the type is declared
        where the element is known. Other columns keep DataTables' detection."""
        if isinstance(element, te.NumberTableElement):
            return "num"
        if isinstance(element, te.DateTableBaseElement):
            return "date"
        return None

    def to_json(self) -> str:
        return json.dumps(self.column_defs())

    def _column_control(self, element: te.TableElement) -> list[Any]:
        content: list[Any] = []
        menu: list[Any] = []
        if element.sortable:
            content.append("order")
            menu += ["orderAsc", "orderDesc", "spacer"]
        if element.is_filterable:
            menu += [self._search(element), self._search_list()]
            content.append(menu)
        return content

    @staticmethod
    def _search(element: te.TableElement) -> str | dict[str, str]:
        """The search of a column; its input follows the type of the column's
        values, which DataTables detects. The placeholder names the format a
        number or a date is typed in, as the search compares the raw values."""
        if isinstance(element, te.NumberTableElement):
            placeholder = DataTableCaptions.NUMBER_PLACEHOLDER
        elif isinstance(element, te.DateTableBaseElement):
            placeholder = DataTableCaptions.DATE_PLACEHOLDER
        else:
            return "search"
        return {"extend": "search", "placeholder": str(placeholder)}

    @staticmethod
    def _search_list() -> dict[str, str]:
        """The list shows each value as the cell's text (``data-cc-label``),
        while it filters by the raw value (``data-search``). ``ccLabel`` is the
        data type the page's column renderer answers with the text."""
        return {"extend": "searchList", "orthogonal": "ccLabel"}
