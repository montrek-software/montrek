from dataclasses import dataclass
from typing import Any

from baseclasses.forms import LocalizedText, LocalizedTexts


@dataclass(frozen=True)
class DataTableText(LocalizedText):
    """A caption of DataTables, at its dotted key of the ``language`` option."""

    key: str


class DataTableCaptions(LocalizedTexts):
    """Captions of tables shown as DataTable, with its ColumnControl extension.

    Keys under ``montrek`` are captions of montrek's own additions; DataTables
    passes them through, so the page reads them with ``api.i18n()``.
    """

    SEARCH = DataTableText("Search:", "Suchen:", "search")
    INFO = DataTableText(
        "Showing _START_ to _END_ of _TOTAL_ _ENTRIES-TOTAL_",
        "Einträge _START_ bis _END_ von _TOTAL_",
        "info",
    )
    INFO_EMPTY = DataTableText(
        "Showing 0 to 0 of 0 _ENTRIES-TOTAL_",
        "Keine Einträge",
        "infoEmpty",
    )
    INFO_FILTERED = DataTableText(
        "(filtered from _MAX_ total _ENTRIES-MAX_)",
        "(gefiltert aus insgesamt _MAX_)",
        "infoFiltered",
    )
    ENTRIES = DataTableText("entries", "Einträge", "entries._")
    ENTRY = DataTableText("entry", "Eintrag", "entries.1")
    LENGTH_MENU = DataTableText(
        "_MENU_ _ENTRIES_ per page", "_MENU_ _ENTRIES_ pro Seite", "lengthMenu"
    )
    LENGTH_ALL = DataTableText("All", "Alle", "lengthLabels.-1")
    EMPTY_TABLE = DataTableText(
        "No data available in table", "Keine Daten vorhanden", "emptyTable"
    )
    ZERO_RECORDS = DataTableText(
        "No matching records found", "Keine passenden Einträge gefunden", "zeroRecords"
    )
    LOADING = DataTableText("Loading...", "Wird geladen ...", "loadingRecords")
    PAGINATE_FIRST = DataTableText("First", "Erste", "aria.paginate.first")
    PAGINATE_LAST = DataTableText("Last", "Letzte", "aria.paginate.last")
    PAGINATE_NEXT = DataTableText("Next", "Nächste", "aria.paginate.next")
    PAGINATE_PREVIOUS = DataTableText("Previous", "Vorherige", "aria.paginate.previous")

    CC_DROPDOWN = DataTableText("More...", "Mehr ...", "columnControl.dropdown")
    CC_ORDER = DataTableText("Toggle ordering", "Sortierung", "columnControl.order")
    CC_ORDER_ASC = DataTableText(
        "Sort ascending", "Aufsteigend sortieren", "columnControl.orderAsc"
    )
    CC_ORDER_DESC = DataTableText(
        "Sort descending", "Absteigend sortieren", "columnControl.orderDesc"
    )
    CC_LIST_ALL = DataTableText("Select", "Alle", "columnControl.list.all")
    CC_LIST_NONE = DataTableText("Deselect", "Keine", "columnControl.list.none")
    CC_LIST_SEARCH = DataTableText(
        "Search...", "Suchen ...", "columnControl.list.search"
    )
    # Caption of an empty value in the list, and of a list without values
    CC_LIST_EMPTY = DataTableText("(empty)", "(leer)", "columnControl.list.empty")

    TEXT_CONTAINS = DataTableText(
        "Contains", "Enthält", "columnControl.search.text.contains"
    )
    TEXT_NOT_CONTAINS = DataTableText(
        "Does not contain", "Enthält nicht", "columnControl.search.text.notContains"
    )
    TEXT_EQUAL = DataTableText("Equals", "Gleich", "columnControl.search.text.equal")
    TEXT_NOT_EQUAL = DataTableText(
        "Does not equal", "Ungleich", "columnControl.search.text.notEqual"
    )
    TEXT_STARTS = DataTableText(
        "Starts with", "Beginnt mit", "columnControl.search.text.starts"
    )
    TEXT_ENDS = DataTableText(
        "Ends with", "Endet mit", "columnControl.search.text.ends"
    )
    TEXT_EMPTY = DataTableText("Empty", "Leer", "columnControl.search.text.empty")
    TEXT_NOT_EMPTY = DataTableText(
        "Not empty", "Nicht leer", "columnControl.search.text.notEmpty"
    )

    NUMBER_EQUAL = DataTableText(
        "Equals", "Gleich", "columnControl.search.number.equal"
    )
    NUMBER_NOT_EQUAL = DataTableText(
        "Does not equal", "Ungleich", "columnControl.search.number.notEqual"
    )
    NUMBER_GREATER = DataTableText(
        "Greater than", "Größer als", "columnControl.search.number.greater"
    )
    NUMBER_GREATER_OR_EQUAL = DataTableText(
        "Greater or equal",
        "Größer oder gleich",
        "columnControl.search.number.greaterOrEqual",
    )
    NUMBER_LESS = DataTableText(
        "Less than", "Kleiner als", "columnControl.search.number.less"
    )
    NUMBER_LESS_OR_EQUAL = DataTableText(
        "Less or equal",
        "Kleiner oder gleich",
        "columnControl.search.number.lessOrEqual",
    )
    NUMBER_EMPTY = DataTableText("Empty", "Leer", "columnControl.search.number.empty")
    NUMBER_NOT_EMPTY = DataTableText(
        "Not empty", "Nicht leer", "columnControl.search.number.notEmpty"
    )

    DATE_EQUAL = DataTableText(
        "Equals", "Gleich", "columnControl.search.datetime.equal"
    )
    DATE_NOT_EQUAL = DataTableText(
        "Does not equal", "Ungleich", "columnControl.search.datetime.notEqual"
    )
    DATE_GREATER = DataTableText(
        "After", "Nach", "columnControl.search.datetime.greater"
    )
    DATE_LESS = DataTableText("Before", "Vor", "columnControl.search.datetime.less")
    DATE_EMPTY = DataTableText("Empty", "Leer", "columnControl.search.datetime.empty")
    DATE_NOT_EMPTY = DataTableText(
        "Not empty", "Nicht leer", "columnControl.search.datetime.notEmpty"
    )

    RESET_FILTERS = DataTableText(
        "Reset filters", "Filter zurücksetzen", "montrek.resetFilters"
    )
    # Note on the summary row while a filter hides rows its totals include
    SUMMARY_ALL_ROWS = DataTableText(
        "(all rows)", "(alle Zeilen)", "montrek.summaryAllRows"
    )
    # The number search compares the raw value, with a decimal point
    NUMBER_PLACEHOLDER = DataTableText(
        "e.g. 1234.5", "z. B. 1234.5", "montrek.numberPlaceholder"
    )
    # Without a date picker, the date search reads ISO dates
    DATE_PLACEHOLDER = DataTableText(
        "e.g. 2024-07-13", "z. B. 2024-07-13", "montrek.datePlaceholder"
    )

    @classmethod
    def language(cls) -> dict[str, Any]:
        """The ``language`` option of DataTables in the active language."""
        language: dict[str, Any] = {}
        for member in vars(cls).values():
            if not isinstance(member, DataTableText):
                continue
            *parents, leaf = member.key.split(".")
            node = language
            for parent in parents:
                node = node.setdefault(parent, {})
            node[leaf] = str(member)
        return language
