import datetime
import json
import math
import tempfile
import uuid
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from collections.abc import Callable, Mapping
from typing import Any, ClassVar

import pandas as pd
from baseclasses.dataclasses.montrek_message import (
    MontrekMessageError,
    MontrekMessageInfo,
    MontrekMessageWarning,
)
from baseclasses.managers.montrek_manager import MontrekTableManagerBase
from baseclasses.repositories.montrek_repository import MontrekRepository
from baseclasses.typing import SessionDataType, TableDataType, TableElementsType
from baseclasses.utils import get_content_type
from baseclasses.datetime_boundaries import DatetimeBoundaries
from django.conf import settings
from django.core.exceptions import FieldError, ImproperlyConfigured
from django.core.files.base import File
from django.db.models import QuerySet
from django.http import HttpResponse, HttpResponseRedirect
from django.template.loader import get_template, render_to_string
from django.urls import reverse
from django.utils import timezone
from django_pandas.io import read_frame
from mailing.managers.mailing_manager import MailingManager
from reporting.core import reporting_text as rt
from reporting.core.table_converter import LatexTableConverter
from reporting.core.text_converter import HtmlTextConverter
from reporting.dataclasses import table_elements as te
from reporting.dataclasses.datatable_captions import DataTableCaptions
from reporting.dataclasses.display_field import DisplayField
from reporting.dataclasses.summary_row_config import SummaryRowConfig
from reporting.dataclasses.table_display_types import TableDisplay
from reporting.lib.protocols import ReportElementProtocol
from reporting.managers.excel_export import ExcelSheetMixin
from reporting.modules.data_frame_filter import DataFrameFilter
from reporting.modules.datatable_column_control import DatatableColumnControl
from reporting.modules.mailed_downloads import MailedDownloads
from reporting.modules.markdown_table import MarkdownTable
from reporting.modules.summary_row import SummaryRow
from reporting.modules.excel_formatter import MontrekExcelFormatter
from reporting.modules.table_serializer import TableSerializer
from reporting.tasks.download_table_task import DownloadTableTask
from reporting.tasks.refresh_data_task import RefreshDataTask


class MontrekTableMetaClass(type):
    def __init__(cls, name, bases, dct):
        if getattr(cls, "show_summary_row", False) and getattr(cls, "is_large", False):
            raise ImproperlyConfigured(
                f"{name} is large and cannot show a summary row: the sums would "
                "read all rows of the table."
            )
        cls.download_task = DownloadTableTask(manager_class=cls)
        cls.refresh_data_task = RefreshDataTask(manager_class=cls)
        super().__init__(name, bases, dct)


class MontrekTableManagerABC(
    ExcelSheetMixin, MontrekTableManagerBase, metaclass=MontrekTableMetaClass
):
    table_title = ""
    document_title = "Montrek Table"
    draft = False
    is_compact_format = False
    has_table_elements_filter_field: bool = True
    is_large: bool = False
    # DATATABLE renders all rows for DataTables, which sorts, searches and pages
    # them in the browser.
    table_display: ClassVar[TableDisplay] = TableDisplay.MONTREK
    # Above this, and for large tables, DATATABLE falls back to MONTREK
    datatable_max_rows: int = 5000
    # A row under the table with the sum of each numeric column over all rows
    show_summary_row: bool = False
    summary_row_config: ClassVar[SummaryRowConfig] = SummaryRowConfig()
    latex_rows_per_page: int = 25
    # See LatexTableConverter: cap on a cell's claim to column width, and
    # page-breaking longtable output instead of fixed-size table floats.
    latex_max_cell_chars: int | None = None
    latex_long_table: bool = False
    excel_formatter_class: type[MontrekExcelFormatter] = MontrekExcelFormatter
    # Manager whose table elements (and repository) back the CSV, Excel and JSON
    # exports when they need more than the on-screen table shows.
    export_manager_class: ClassVar[type["MontrekTableManagerABC"] | None] = None
    # Set on first use by ``get_display_field_names``; class level so subclasses
    # with their own ``__init__`` signature cannot miss it.
    _table_element_field_names: dict[str, str] | None = None
    # Path of the list view showing the table, which refreshes single rows for
    # live table elements; empty where no view does. Set by that view.
    live_rows_path: str = ""
    # Set per subclass by ``MontrekTableMetaClass``.
    download_task: ClassVar[DownloadTableTask]
    refresh_data_task: ClassVar[RefreshDataTask]

    def __init__(self, session_data: SessionDataType | None = None):
        super().__init__(session_data)
        if not self.show_filter_form:
            self.session_data = self._without_stored_filter(self.session_data)
        self._document_name: None | str = None
        self._queryset: None | TableDataType = None
        # Set by ``to_html``: whether the table rendered as DataTable, which
        # replaces the montrek paging controls of the page.
        self.shows_datatable: bool = False
        self.is_current_compact_format: bool = self.get_is_compact_format()
        self.order_descending = False
        self.order_field: None | str = self.get_order_field()

    @staticmethod
    def _without_stored_filter(session_data: SessionDataType) -> SessionDataType:
        """A copy without the filter of the request path; the view keeps its
        session data, which may serve other tables."""
        request_path = session_data.get("request_path", "")
        stored_filter = session_data.get("filter", {})
        if request_path not in stored_filter:
            return session_data
        other_paths = {
            path: path_filter
            for path, path_filter in stored_filter.items()
            if path != request_path
        }
        return session_data | {"filter": other_paths}

    @property
    def is_datatable(self) -> bool:
        """Whether the table is set up as DataTable; ``shows_datatable`` tells
        whether it rendered as one. Single rows follow the setup, as their
        request cannot know about a fallback."""
        return self.table_display == TableDisplay.DATATABLE

    @property
    def footer_text(self) -> ReportElementProtocol:
        return rt.ReportingText("Internal Report")

    @property
    def table_elements(self) -> TableElementsType:
        return ()

    @cached_property
    def export_manager(self) -> "MontrekTableManagerABC":
        if self.export_manager_class is None:
            return self
        export_manager = self.export_manager_class(self.session_data)
        # Shared, so messages raised during an export reach the view.
        export_manager.messages = self.messages
        return export_manager

    @property
    def document_name(self) -> str:
        if not self._document_name:
            manager_name = self.__class__.__name__.lower()
            self._document_name = (
                f"{manager_name}_{timezone.localtime().strftime('%Y%m%d%H%M%S')}"
            )
        return self._document_name

    def get_is_compact_format(self) -> bool:
        return self.session_data.get(
            "current_is_compact_format", self.is_compact_format
        )

    def get_paginate_by(self) -> int:
        paginate_by = self.session_data.get("current_paginate_by", 10)
        return max(paginate_by, 5)

    def get_order_field(self) -> None | str:
        order_field = self.session_data.get("order_field", None)
        if isinstance(order_field, list | tuple):
            order_field = order_field[0]
        if order_field is None:
            return None
        if len(order_field) > 0 and order_field[0] == "-":
            self.order_descending = True
        return order_field

    def set_order_field(self):
        self.drop_unsortable_order_field()
        if self.order_field:
            self.repository.set_order_fields((str(self.order_field),))

    def get_unsortable_fields(self) -> set[str]:
        """Fields of the columns that cannot be sorted, unless another column
        sorts by the same field."""
        elements = self.table_elements
        sortable = {element.attr for element in elements if element.sortable}
        return {element.attr for element in elements if not element.sortable} - (
            sortable
        )

    def drop_unsortable_order_field(self) -> None:
        """Drops an order by a column that cannot be sorted, e.g. one stored in
        the session before the column was made unsortable."""
        if self.order_field and self._order_column() in self.get_unsortable_fields():
            self._drop_order_field()

    def _order_column(self) -> str:
        order_field = str(self.order_field)
        return order_field[1:] if self.order_descending else order_field

    def _drop_order_field(self) -> None:
        self.order_field = None
        self.order_descending = False

    def get_table(self) -> TableDataType:
        raise NotImplementedError("Method get_table must be implemented")

    def get_full_table(self) -> TableDataType:
        """All rows of the table, unpaginated. Tables without pagination show
        them all on one page."""
        return self.get_table()

    def get_df(self) -> pd.DataFrame:
        raise NotImplementedError("Method get_df must be implemented")

    def _preload_container(self, queryset: TableDataType) -> None:
        """Hook for subclasses to bulk-prefetch data before row iteration."""

    def _get_table_dimensions(self) -> int:
        raise NotImplementedError("Method _get_table_dimensions must be implemented")

    def get_table_elements_name_to_field_map(self) -> dict[str, str]:
        name_to_field_map = {}
        for element in self.table_elements:
            te_field = (
                "text" if isinstance(element, te.LinkTextTableElement) else "attr"
            )
            name_to_field_map[element.name] = getattr(element, te_field, "")
        return name_to_field_map

    def get_field_table_elements_name_map(self) -> dict[str, str]:
        return {
            ele.attr: ele.name for ele in self.table_elements if hasattr(ele, "attr")
        }

    def get_display_fields(
        self, table_elements: TableElementsType | None = None
    ) -> list[list[DisplayField]]:
        # Resolve table_elements once: the property may build per-table state
        # (caches, containers), which is lost when re-read for every row.
        if table_elements is None:
            table_elements = self.table_elements
        return [
            [element.get_display_field(query_object) for element in table_elements]
            for query_object in self.get_table()
        ]

    def get_table_headers(
        self, table_elements: TableElementsType
    ) -> list[tuple[te.TableElement, str]]:
        """Each table element paired with the help text of its field."""
        help_texts = self.get_field_help_texts()
        return [
            (element, help_texts.get(element.field_name, ""))
            for element in table_elements
        ]

    def to_html(self):
        if self.is_datatable:
            rows = self._get_datatable_rows()
            if rows is not None:
                self.shows_datatable = True
                return self._to_datatable_html(rows)
        template = get_template("tables/base_table.html")
        if self.order_descending and self.order_field is not None:
            order_field = self.order_field[1:]
        else:
            order_field = self.order_field
        table_elements = self.table_elements
        display_fields = self.get_display_fields(table_elements)
        return template.render(
            context={
                "table_title": self.table_title,
                "table_headers": self.get_table_headers(table_elements),
                "display_fields": display_fields,
                "summary_fields": self._get_summary_fields_if_rows(
                    table_elements, display_fields
                ),
                "order_field": order_field,
                "order_descending": self.order_descending,
            }
        )

    def _get_datatable_rows(self) -> list[Any] | None:
        """All rows of the table, read once; None, with a warning, when there
        are too many for the browser."""
        if self.is_large:
            self._warn_shown_with_pages("The table is too large for a DataTable")
            return None
        limit = self.datatable_max_rows
        rows = list(self.get_full_table()[: limit + 1])
        if len(rows) > limit:
            self._warn_shown_with_pages(f"The table has more than {limit} rows")
            return None
        return rows

    def _warn_shown_with_pages(self, reason: str) -> None:
        self.add_message(MontrekMessageWarning(f"{reason} and is shown with pages."))

    def _to_datatable_html(self, rows: list[Any]) -> str:
        table_elements = self.table_elements
        self._preload_container(rows)
        display_fields = [
            [element.get_display_field(row) for element in table_elements]
            for row in rows
        ]
        return render_to_string(
            "tables/datatable.html",
            {
                "table_title": self.table_title,
                "table_headers": self.get_table_headers(table_elements),
                "display_fields": display_fields,
                "summary_fields": self._get_summary_fields_if_rows(
                    table_elements, display_fields
                ),
                "initial_order": json.dumps(self._datatable_order(table_elements)),
                "page_length": self.get_paginate_by(),
                "language": json.dumps(DataTableCaptions.language()),
                "column_defs": DatatableColumnControl(table_elements).to_json(),
                "search_placeholders": json.dumps(
                    {
                        "number": str(DataTableCaptions.NUMBER_PLACEHOLDER),
                        "date": str(DataTableCaptions.DATE_PLACEHOLDER),
                    }
                ),
                "reset_filters_text": DataTableCaptions.RESET_FILTERS,
                "summary_all_rows_text": DataTableCaptions.SUMMARY_ALL_ROWS,
            },
        )

    def _datatable_order(
        self, table_elements: TableElementsType
    ) -> list[tuple[int, str]]:
        """The order the DataTable starts in: by the order field, if a column
        shows it."""
        if not self.order_field:
            return []
        direction = "desc" if self.order_descending else "asc"
        return [
            (index, direction)
            for index, element in enumerate(table_elements)
            if element.sortable and element.attr == self._order_column()
        ][:1]

    def get_summary_fields(
        self, table_elements: TableElementsType
    ) -> list[DisplayField] | None:
        """The cells of the summary row, or None without one."""
        summary = self._get_summary(table_elements)
        if summary is None:
            return None
        summary_row, sums = summary
        return summary_row.display_fields(sums)

    def _get_summary(
        self, table_elements: TableElementsType
    ) -> tuple[SummaryRow, list[Any]] | None:
        if not self.show_summary_row:
            return None
        summary_row = SummaryRow(self.summary_row_config, table_elements)
        return summary_row, self.get_column_sums(summary_row.summed_elements)

    def get_column_sums(self, elements: list[te.NumberTableElement]) -> list[Any]:
        """The sum of each element over all rows of the table, not only the
        page, in the order of the elements."""
        table = self.get_full_table()
        return SummaryRow.sum_rows(table, elements)

    def _get_summary_fields_if_rows(
        self, table_elements: TableElementsType, display_fields: list
    ) -> list[DisplayField] | None:
        if not display_fields:
            return None
        return self.get_summary_fields(table_elements)

    def render_single_row(self, query_object) -> str:
        """Render a single ``<tr>`` using the same markup as the full table.

        Used for HTMX swaps that replace one table row in place (``hx-target``
        ``closest tr``, ``hx-swap`` ``outerHTML``) without re-rendering (or
        re-querying) the whole report.
        """
        cells = [
            table_element.get_display_field(query_object)
            for table_element in self.table_elements
        ]
        return render_to_string(
            "tables/partials/table_row.html",
            {"cells": cells, "datatable": self.is_datatable},
        )

    def get_table_row(self, _row_id: int) -> Any | None:
        """The row ``row_id`` of the full table, or None if it is not in it.

        Backs the row refreshes of live table elements; tables that cannot
        look up a single row answer None and the refreshes stop.
        """
        return None

    def get_all_fields(self) -> list[str]:
        if not self.has_table_elements_filter_field:
            return super().get_all_fields()
        return list(self.get_display_field_names())

    def get_display_field_names(self) -> Mapping[str, str]:
        """Filterable field -> column header, derived from the table elements.

        Cached: ``table_elements`` may build per-table state and is read by both
        this method and ``get_all_fields``, which the field choices need together.
        """
        if not self.has_table_elements_filter_field:
            return super().get_display_field_names()
        if self._table_element_field_names is None:
            # Elements without a queryset field (icon links) are not filterable.
            self._table_element_field_names = {
                field_name: element.name
                for element in self.table_elements
                if (field_name := element.field_name)
            }
        return self._table_element_field_names

    def get_all_display_fields(self) -> list[list[DisplayField]]:
        """All rows (unpaginated) for PDF rendering."""
        table = self.get_full_table()
        pdf_elements = [
            e for e in self.table_elements if not isinstance(e, te.LinkTableElement)
        ]
        return [[e.get_display_field(obj) for e in pdf_elements] for obj in table]

    def to_pdf_html(self) -> str:
        template = get_template("tables/base_table.html")
        pdf_elements = [
            e for e in self.table_elements if not isinstance(e, te.LinkTableElement)
        ]
        display_fields = self.get_all_display_fields()
        return template.render(
            context={
                "table_title": self.table_title,
                "table_headers": self.get_table_headers(pdf_elements),
                "display_fields": display_fields,
                "summary_fields": self._get_summary_fields_if_rows(
                    pdf_elements, display_fields
                ),
                "order_field": None,
                "order_descending": False,
                "pdf_mode": True,
            }
        )

    def to_json(self) -> list[dict]:
        export_manager = self.export_manager
        serializer = TableSerializer(export_manager.table_elements)
        return serializer.serialize_all(export_manager.get_full_table())

    def to_latex(self):
        table_elements = self.table_elements
        table = self.get_full_table()
        summary = (
            self._get_summary(self._get_export_elements(table_elements))
            if len(table)
            else None
        )
        return LatexTableConverter(
            self.table_title,
            table_elements,
            table,
            rows_per_page=self.latex_rows_per_page,
            max_cell_chars=self.latex_max_cell_chars,
            long_table=self.latex_long_table,
            summary_cells=(
                None if summary is None else summary[0].latex_cells(summary[1])
            ),
        ).to_latex()

    def to_markdown(self, base_url: str | None = None) -> str:
        """The table in Markdown, with the columns and rows of the exports.

        Links into montrek start with ``base_url``, by default the host of the
        request, so that they work where the Markdown is read. People read it,
        so it has the summary row, as Excel and LaTeX have.
        """
        export_manager = self.export_manager
        if base_url is None:
            base_url = export_manager.session_data.get("host_url", "")
        elements = export_manager.get_markdown_elements()
        table = export_manager.get_full_table()
        export_manager._preload_container(table)
        rows = [
            [element.get_markdown(row, base_url) for element in elements]
            for row in table
        ]
        summary = export_manager._get_summary(elements) if rows else None
        if summary is not None:
            summary_row, sums = summary
            rows.append(summary_row.markdown_cells(sums))
        markdown_table = MarkdownTable(
            rows=rows,
            headers=[element.name for element in elements],
            right_aligned=frozenset(
                index
                for index, element in enumerate(elements)
                if "text-end" in element.th_classes_str
            ),
        ).to_markdown()
        if not export_manager.table_title:
            return markdown_table
        return f"## {export_manager.table_title}\n\n{markdown_table}"

    def get_markdown_elements(self) -> list[te.TableElement]:
        """The columns of the Markdown table: those of the other exports."""
        return self._get_export_elements(self.table_elements)

    def get_excel_frame(self) -> pd.DataFrame:
        """The sheet's rows, and the summary row under them. CSV and JSON
        leave it out: programs reading them would count it as a row."""
        frame = self.get_output_df()
        summary = (
            None
            if frame.empty
            else self._get_summary(self._get_export_elements(self.table_elements))
        )
        if summary is None:
            return frame
        summary_row, sums = summary
        values = summary_row.excel_values(sums)
        frame = frame.copy()
        frame.loc[len(frame)] = [values.get(column) for column in frame.columns]
        return frame

    @staticmethod
    def _get_export_elements(
        table_elements: TableElementsType,
    ) -> list[te.TableElement]:
        """The columns LaTeX and Excel write: without the link columns, so
        that the summary row's label lands in one of them."""
        return [
            element
            for element in table_elements
            if not isinstance(element, te.LinkTableElement)
        ]

    def get_excel_formatter(self) -> MontrekExcelFormatter:
        formatter = super().get_excel_formatter()
        formatter.summary_row = self.show_summary_row
        return formatter

    def get_excel_col_formats(self) -> dict[int, str | None]:
        elements = [
            e for e in self.table_elements if not isinstance(e, te.LinkTableElement)
        ]
        return {idx: e.excel_format_str for idx, e in enumerate(elements)}

    def to_csv(self, output: HttpResponse | str) -> HttpResponse | str:
        table_df = self.get_output_df()
        table_df.to_csv(output, index=False)
        return output

    def get_output_df(self) -> pd.DataFrame:
        return self.get_df()

    def download_or_mail_csv(self) -> HttpResponse:
        export_manager = self.export_manager
        return export_manager._download_or_mail("csv", export_manager._download_csv)

    def download_or_mail_excel(self) -> HttpResponse:
        export_manager = self.export_manager
        return export_manager._download_or_mail("xlsx", export_manager._download_excel)

    def download_or_mail_markdown(self) -> HttpResponse:
        export_manager = self.export_manager
        return export_manager._download_or_mail("md", export_manager._download_markdown)

    def _download_or_mail(
        self, filetype: str, download_method: Callable[[], HttpResponse]
    ) -> HttpResponse:
        if self.is_large:
            return self._handle_large_table(filetype)
        table_dimensions = self._get_table_dimensions()
        if table_dimensions > settings.SEND_TABLE_BY_MAIL_LIMIT:
            return self._handle_large_table(filetype)
        return download_method()

    def _handle_large_table(self, filetype: str) -> HttpResponse:
        self.messages.append(
            MontrekMessageInfo("Table is too large to download. Sending it by mail.")
        )
        self.download_task.delay(filetype=filetype, session_data=self.session_data)
        request_path = self.session_data.get("request_path", "")
        return HttpResponseRedirect(request_path)

    def _download_excel(self):
        response = HttpResponse()
        self.to_excel(response)
        response = self.do_download(
            response=response,
            filename=f"{self.document_name}.xlsx",
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        return response

    def _download_csv(self):
        response = HttpResponse()
        self.to_csv(response)
        response = self.do_download(
            response=response,
            filename=f"{self.document_name}.csv",
            content_type="text/csv",
        )
        return response

    def _download_markdown(self):
        response = HttpResponse(self.to_markdown())
        return self.do_download(
            response=response,
            filename=f"{self.document_name}.md",
            content_type=get_content_type("md"),
        )

    def do_download(self, response, filename, content_type):
        response["Content-Type"] = content_type
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    def _make_datetime_naive(self, value):
        if isinstance(value, datetime.datetime):
            value = DatetimeBoundaries.to_naive_local_time(value)
        return value

    def _make_float(self, value):
        if isinstance(value, Decimal):
            return float(value)
        return value

    def send_table_by_mail(self, filetype: str):
        file_name = MailedDownloads.file_name_for_link(
            f"{self.document_name}.{filetype}"
        )
        # A disk-backed file, not a string: these are the tables too large
        # for a direct download, and the CSV would otherwise be held in
        # memory twice, as text and as bytes.
        with tempfile.TemporaryFile() as output:
            if filetype == "xlsx":
                self.to_excel(output)
            elif filetype == "csv":
                self.get_output_df().to_csv(output, index=False)
            elif filetype == "md":
                output.write(self.to_markdown().encode())
            else:
                return
            output.seek(0)
            download_id = MailedDownloads(self.session_data["user_id"]).store(
                file_name, File(output, file_name)
            )
        self._send_mail_with_file(download_id, file_name)

    def _send_mail_with_file(self, download_id: uuid.UUID, file_name: str):
        file_url = self.session_data.get("host_url", "/") + reverse(
            "download_reporting_file",
            kwargs={"download_id": download_id, "file_name": file_name},
        )
        mailing_manager = MailingManager(self.session_data)
        message = "".join(
            (
                "Please download the table from the link below:<br>",
                f"<a href='{file_url}'>{file_name}</a><br>",
                "<i>Link will be invalid after first download</i>",
            )
        )
        mailing_manager.send_montrek_mail_to_user(
            subject=f"{file_name} is ready for download",
            message=message,
        )


@dataclass
class MontrekTablePaginator:
    number: int
    num_pages: int
    show_paginator: bool

    @property
    def has_previous(self) -> bool:
        return self.number > 1

    @property
    def has_next(self) -> bool:
        return self.number < self.num_pages or self.num_pages == -1

    @property
    def previous_page_number(self) -> int:
        return self.number - 1

    @property
    def next_page_number(self) -> int:
        return self.number + 1


class MontrekTableManager(MontrekTableManagerABC):
    is_paginated = True

    def __init__(self, session_data: SessionDataType | None = None):
        super().__init__(session_data)
        self.paginator: None | MontrekTablePaginator = None
        self.paginate_by: int = self.get_paginate_by()
        self._full_table: None | QuerySet = None

    def get_table(self) -> TableDataType:
        queryset = self._get_queryset(self.get_paginated_queryset)
        self._preload_container(queryset)
        return queryset

    def get_full_table(self) -> QuerySet:
        if self._full_table is not None:
            return self._full_table
        self.set_order_field()
        try:
            full_table = self.repository.receive()
        except FieldError as e:
            if not self.order_field:
                raise
            # The order is kept in the session: failing here would fail every
            # request to the page, so the table falls back to its default order
            self.add_message(MontrekMessageError(f"Table could not be sorted: {e}"))
            self._drop_order_field()
            self.repository.set_order_fields(())
            full_table = self.repository.receive()
        full_table = self._order_uniquely(full_table)
        self._full_table = full_table
        return full_table

    def _order_uniquely(self, queryset: QuerySet) -> QuerySet:
        """Without a unique order, Postgres may return rows with equal sort keys
        (or all rows, if unordered) in a different order for each LIMIT/OFFSET,
        so pages would repeat or skip rows and exports differ from the screen.
        An unordered large table is left unsorted, to spare it a sort over all
        rows."""
        if not isinstance(queryset, QuerySet):
            return queryset
        query = queryset.query
        order = query.order_by or (
            queryset.model._meta.ordering if query.default_ordering else ()
        )
        if not order and self.is_large:
            return queryset
        return queryset.order_by(*order, "pk")

    def get_column_sums(self, elements: list[te.NumberTableElement]) -> list[Any]:
        """Summed in SQL where the sum of the column is the sum of the values
        the element shows; otherwise in Python over all rows."""
        queryset = self.get_full_table()
        if not isinstance(queryset, QuerySet):
            return super().get_column_sums(elements)
        sql_sums = self.repository.get_column_sums(
            queryset,
            [
                element.attr
                for element in elements
                if self._is_summed_in_sql(queryset, element)
            ],
        )
        totals: list[Any] = [None] * len(elements)
        python_indexes = []
        for index, element in enumerate(elements):
            if self._is_summed_in_sql(queryset, element) and element.attr in sql_sums:
                totals[index] = sql_sums[element.attr]
            else:
                python_indexes.append(index)
        if python_indexes:
            rows = list(queryset)
            self._preload_container(rows)
            python_sums = SummaryRow.sum_rows(
                rows, [elements[index] for index in python_indexes]
            )
            for index, total in zip(python_indexes, python_sums, strict=True):
                totals[index] = total
        return totals

    def _is_summed_in_sql(
        self, queryset: QuerySet, element: te.NumberTableElement
    ) -> bool:
        if type(element).get_value is not te.NumberTableElement.get_value:
            return False
        if element.numerical_type is float:
            return True
        # Values shown as integers are truncated one by one, which the sum of
        # a float or decimal column is not
        if element.numerical_type is int:
            return self.repository.is_integer_column(queryset, element.attr)
        return False

    def get_table_row(self, row_id: int) -> Any | None:
        rows = list(self.get_full_table().filter(pk=row_id)[:1])
        self._preload_container(rows)
        return rows[0] if rows else None

    def get_df(self) -> pd.DataFrame:
        queryset = self.get_full_table()
        self._preload_container(queryset)
        return self._build_df(list(queryset))

    def _build_df(self, queryset: list) -> pd.DataFrame:
        table_data = {}
        table_elements = [
            table_element
            for table_element in self.table_elements
            if not isinstance(table_element, te.LinkTableElement)
        ]
        for element in table_elements:
            table_data[element.name] = [
                HtmlTextConverter.convert(element.get_value(row)) for row in queryset
            ]
        return pd.DataFrame(table_data)

    def get_paginated_queryset(self) -> TableDataType:
        queryset = self.get_full_table()
        if self.is_paginated:
            return self._paginate_queryset(queryset)
        return queryset

    def _paginate_queryset(self, queryset: QuerySet) -> list:
        page_number = int(self.session_data.get("page", [1])[0])
        paginate_by = self.paginate_by
        offset = (page_number - 1) * paginate_by
        results = list(
            queryset[offset : offset + paginate_by + 1]
        )  # Fetch 1 extra item

        len_results = len(results)
        trim_next = len_results > paginate_by
        if trim_next:
            results = results[:paginate_by]
        len_full_table = (
            paginate_by + 5 if self.is_large else self.get_full_table().count()
        )
        show_paginator = len_full_table > paginate_by
        num_pages = -1 if self.is_large else math.ceil(len_full_table / paginate_by)

        self.paginator = MontrekTablePaginator(
            number=page_number,
            num_pages=num_pages,
            show_paginator=show_paginator,
        )
        return results

    def _get_table_dimensions(self) -> int:
        rows = self.get_full_table().count()
        cols = len(self.table_elements)
        return rows * cols

    def _get_queryset(self, func: Callable[[], TableDataType]) -> TableDataType:
        if self._queryset:
            return self._queryset
        queryset = func()
        self._queryset = queryset
        return queryset


class MontrekDataFrameTableManager(MontrekTableManagerABC):
    is_paginated = False

    def __init__(self, session_data: SessionDataType | None = None):
        super().__init__(session_data)
        self._dataframe_columns: list[str] = []
        # The rows are the data of the table; ``df`` is derived from them once
        # they are filtered and sorted.
        self.df_data = self.get_rows()
        # Taken before the filter, so that exports of a table without rows keep
        # their headers
        self.df_columns: list[str] = self._dataframe_columns or list(
            dict.fromkeys(key for row in self.df_data for key in row)
        )
        self.paginator: None | MontrekTablePaginator = None
        self.paginate_by: int = self.get_paginate_by()
        self._apply_filter()
        self._apply_order()

    def get_rows(self) -> list[dict]:
        """The rows of the table, before the filter and the order of the view.

        Built from ``get_dataframe``, or else given in ``session_data["df_data"]``.
        Tables that build their rows themselves override this or
        ``get_dataframe``; the download task then rebuilds them from the session
        data instead of carrying them along."""
        df = self.get_dataframe()
        if df is not None:
            self._dataframe_columns = list(df.columns)
            return df.to_dict(orient="records")
        if "df_data" not in self.session_data:
            raise ValueError("DataFrame data not set in session_data['df_data'].")
        return self.session_data["df_data"]

    def get_dataframe(self) -> pd.DataFrame | None:
        """The data of the table as a DataFrame, or None to take the rows
        given in ``session_data["df_data"]``."""
        return None

    @property
    def source_session_data(self) -> SessionDataType:
        """Session data for the managers and repositories that build the rows."""
        return self.get_source_session_data(self.session_data)

    @cached_property
    def source_repository(self) -> MontrekRepository:
        """The repository to build the rows from. ``repository`` keeps the
        filter of the view for its other users, e.g. uploads that overwrite the
        rows shown."""
        return self.repository_class(self.source_session_data)

    @staticmethod
    def get_source_session_data(session_data: SessionDataType) -> SessionDataType:
        """Session data for the managers and repositories that build the rows.

        Without the filter of the view: it applies to the rows of this table,
        and a repository given it would apply it to its own fields instead."""
        return {key: value for key, value in session_data.items() if key != "filter"}

    def _apply_filter(self) -> None:
        """Applies the filter of the list view to the rows, so that the table,
        its summary row and the exports show the same rows.

        The rows are kept as given rather than rebuilt from the DataFrame, which
        would turn None into NaN and dates into Timestamps. A filter that
        cannot be applied yields no rows, as on a queryset."""
        request_path = self.session_data.get("request_path", "")
        filter_dict = self.session_data.get("filter", {}).get(request_path, {})
        # Rows without values have no columns to check the filter against
        if not filter_dict or not self.df_data:
            return
        try:
            rows = pd.DataFrame(self.df_data, dtype=object)
            mask = DataFrameFilter(filter_dict).mask(rows).to_numpy()
        except (ValueError, TypeError) as e:
            self.add_message(MontrekMessageError(f"Filter could not be applied: {e}"))
            mask = [False] * len(self.df_data)
        self.df_data = [
            row for row, keep in zip(self.df_data, mask, strict=True) if keep
        ]

    def _apply_order(self) -> None:
        """Sorts the rows by the order field, empty values last. Rows with equal
        values keep their order. A field the rows cannot be sorted by leaves
        them as given."""
        self.drop_unsortable_order_field()
        if not self.order_field or not self.df_data:
            return
        column = self._order_column()
        if not any(column in row for row in self.df_data):
            self.add_message(
                MontrekMessageError(f"Table could not be sorted: no field {column}")
            )
            return
        present: list[dict] = []
        empty: list[dict] = []
        for row in self.df_data:
            (empty if self._is_empty(row.get(column)) else present).append(row)
        try:
            present.sort(key=lambda row: row[column], reverse=self.order_descending)
        except TypeError as e:
            self.add_message(MontrekMessageError(f"Table could not be sorted: {e}"))
            return
        self.df_data = present + empty

    @staticmethod
    def _is_empty(value: Any) -> bool:
        """None, and the NaN or NaT of rows that come from a DataFrame."""
        return value is None or (pd.api.types.is_scalar(value) and pd.isna(value))

    def get_table(self) -> list[dict]:
        full_table = self.get_full_table()
        if self.is_paginated:
            return self._paginate_table(full_table)
        return full_table

    def get_full_table(self) -> list[dict]:
        return self.df_data

    def _paginate_table(self, full_table: list) -> list:
        page_number = int(self.session_data.get("page", [1])[0])
        paginate_by = self.paginate_by
        offset = (page_number - 1) * paginate_by
        len_full_table = len(full_table)

        self.paginator = MontrekTablePaginator(
            number=page_number,
            num_pages=math.ceil(len_full_table / paginate_by),
            show_paginator=len_full_table > paginate_by,
        )
        return full_table[offset : offset + paginate_by]

    @cached_property
    def df(self) -> pd.DataFrame:
        return pd.DataFrame(self.df_data, columns=self.df_columns)

    def get_excel_col_formats(self) -> dict[int, str | None]:
        """By the column of the data each element shows, as two columns may
        share a header."""
        formats = {
            element.attr: element.excel_format_str
            for element in self.table_elements
            if isinstance(element, te.AttrTableElement)
        }
        return {
            index: formats.get(column)
            for index, column in enumerate(self.get_output_columns())
        }

    def get_df(self) -> pd.DataFrame:
        return self.df.rename(columns=self.get_field_table_elements_name_map())

    def get_output_columns(self) -> list[str]:
        """The columns of ``df`` the exports write, in the order they write
        them. Number formats are assigned by them, so a subclass narrowing or
        reordering the output overrides this rather than ``get_output_df``."""
        return list(self.df.columns)

    def get_output_df(self) -> pd.DataFrame:
        df = self.get_df()
        return df.iloc[:, self._output_column_positions()]

    def get_markdown_elements(self) -> list[te.TableElement]:
        """The elements showing the output columns, in their order, as CSV and
        Excel write them. A column may be shown by several elements, e.g. as
        text and as a link."""
        elements_by_field: dict[str, list[te.TableElement]] = {}
        for element in super().get_markdown_elements():
            elements_by_field.setdefault(element.field_name, []).append(element)
        return [
            element
            for column in dict.fromkeys(self.get_output_columns())
            for element in elements_by_field.get(column, [])
        ]

    def _output_column_positions(self) -> list[int]:
        # Columns sharing a name are taken in their order in ``df``
        positions: dict[str, list[int]] = {}
        for index, column in enumerate(self.df.columns):
            positions.setdefault(column, []).append(index)
        return [positions[column].pop(0) for column in self.get_output_columns()]

    def _get_table_dimensions(self) -> int:
        return self.df.shape[0] * self.df.shape[1]

    def download(self) -> HttpResponse:
        return self.to_excel(HttpResponse())


EXCLUDE_COLUMNS = [
    "id",
    "created_at",
    "updated_at",
    "hash_identifier",
    "hash_value",
    "hub_entity",
    "hub_value_date",
]


class HistoryDataTableManager(MontrekTableManagerABC):
    is_current_compact_format = True
    order_field = "-created_at"

    def __init__(self, session_data: SessionDataType, title: str, queryset: QuerySet):
        super().__init__(session_data)
        self.title = title
        self.queryset = queryset
        self.change_map = self.get_change_map()
        self.table = self.to_html()

    def get_table(self) -> TableDataType:
        return self.queryset

    @property
    def table_elements(self) -> list[te.TableElement]:
        columns = self.queryset.model._meta.fields
        elements: list[te.TableElement] = []
        for column in columns:
            if column.name in EXCLUDE_COLUMNS:
                continue
            elements.append(
                te.HistoryStringTableElement(
                    attr=column.name, name=column.name, change_map=self.change_map
                )
            )
        return elements

    def get_change_map(self) -> te.ChangeMapType:
        sat_df = read_frame(self.queryset)
        return self.get_change_map_from_df(sat_df)

    @staticmethod
    def get_change_map_from_df(df: pd.DataFrame) -> te.ChangeMapType:
        is_timeseries = "value_date" in df.columns
        id_column = "id"

        exclude_cols = [id_column, "state_date_start", "state_date_end", "value_date"]
        # Make a copy of the dataframe sorted by id in descending order (bottom to top)
        sort_col = "value_date" if is_timeseries else id_column
        sorted_df = df.sort_values(by=sort_col, ascending=False).reset_index(drop=True)
        changes: te.ChangeMapType = {}

        # Iterate through rows from bottom to top (highest id to lowest)
        for i in range(len(sorted_df) - 1):
            current_row = sorted_df.iloc[i]
            next_row = sorted_df.iloc[i + 1]

            current_id = current_row[id_column]
            next_id = next_row[id_column]

            if is_timeseries and current_row["value_date"] != next_row["value_date"]:
                continue
            # Compare all columns except the id column
            for col in sorted_df.columns:
                if col not in exclude_cols and current_row[col] != next_row[col]:
                    # If there's a change, record it
                    if current_id not in changes:
                        changes[int(current_id)] = {}
                    if next_id not in changes:
                        changes[int(next_id)] = {}

                    changes[int(current_id)][col] = te.HistoryChangeState.NEW
                    changes[int(next_id)][col] = te.HistoryChangeState.OLD
        return changes
