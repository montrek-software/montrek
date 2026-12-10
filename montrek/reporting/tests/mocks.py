import datetime
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, cast

import pandas as pd
from baseclasses.dataclasses.view_classes import TabElement
from baseclasses.forms import MontrekCreateForm
from baseclasses.pages import MontrekPage
from baseclasses.repositories.montrek_repository import MontrekRepository
from baseclasses.testing.models import TestMontrekHub, TestMontrekSatellite
from django import forms
from django.utils import timezone
from reporting.constants import ReportingPlotType
from reporting.core import reporting_text
from reporting.core.reporting_data import ReportingData
from reporting.core.reporting_grid_layout import ReportGridLayout
from reporting.core.reporting_plots import ReportingPlot
from reporting.dataclasses import table_elements as te
from reporting.dataclasses.table_display_types import TableDisplay
from reporting.forms import MontrekReportForm
from reporting.managers.latex_report_manager import LatexReportManager
from reporting.managers.montrek_details_manager import MontrekDetailsManager
from reporting.managers.montrek_report_manager import MontrekReportManager
from reporting.managers.montrek_table_manager import (
    MontrekDataFrameTableManager,
    MontrekTableManager,
)
from reporting.views import MontrekReportFieldEditView, MontrekReportView


class MockNoTemplateMontrekReportForm(MontrekReportForm): ...


class MockTemplateNotFoundMontrekReportForm(MontrekReportForm):
    form_template = "not_found"


class MockMontrekReportForm(MontrekReportForm):
    form_template = "test_form.html"
    field_1 = forms.CharField()


class MockNoCollectReportElements(MontrekReportManager):
    pass


class MockMontrekReportManager(MontrekReportManager):
    document_title = "Mock Report"

    def collect_report_elements(self):
        pass

    def generate_report(self) -> str:
        report = ""
        for report_element in self.report_elements:
            report += report_element.to_html()
            report += report_element.to_latex()
        return report


class MockMontrekReportManagerError(MontrekReportManager):
    document_title = "Mock Report"

    def collect_report_elements(self):
        raise ValueError("This fails!")


class MockMontrekDummyReportManager(MontrekReportManager):
    document_title = "Mock Report"

    def collect_report_elements(self):
        self.append_report_element(
            reporting_text.ReportingText(self.session_data.get("field_1", ["Init"])[0])
        )


class MockMontrekReportPage(MontrekPage):
    def get_tabs(self) -> list | tuple[TabElement]:
        return []


class MockMontrekReportView(MontrekReportView):
    manager_class = MockMontrekDummyReportManager
    page_class = MockMontrekReportPage


class MockMontrekReportWithFormView(MockMontrekReportView):
    report_form_class = MockMontrekReportForm


class MockReportElement:
    def to_html(self):
        return "html"

    def to_latex(self):
        return "latex"

    def to_json(self):
        return {}


class MockReportElementError:
    def to_html(self):
        raise ValueError("This fails!")

    def to_latex(self):
        raise ValueError("This fails!")

    def to_json(self):
        return {}


class MockReportElementWithPdfHtml:
    """Element that implements both to_html() and to_pdf_html()."""

    def to_html(self):
        return "html"

    def to_pdf_html(self):
        return "pdf_html"

    def to_latex(self):
        return "latex"

    def to_json(self):
        return {}


class MockReportElementPdfHtmlError:
    """Element whose to_pdf_html() raises."""

    def to_html(self):
        return "html"

    def to_pdf_html(self):
        raise ValueError("This fails!")

    def to_latex(self):
        return "latex"

    def to_json(self):
        return {}


class MockLatexReportManagerNoTemplate(LatexReportManager):
    latex_template = "no_template.tex"


class MockComprehensiveReportManager(MontrekReportManager):
    document_title = "Mock Comprehensive Report"

    def collect_report_elements(self):
        self.append_report_element(reporting_text.ReportingHeader1("Hallo"))
        self.append_report_element(self.grid())

    def grid(self):
        grid = ReportGridLayout(2, 2)
        grid.add_report_grid_element(reporting_text.ReportingParagraph("One"), 0, 0)
        grid.add_report_grid_element(reporting_text.ReportingParagraph("Two"), 0, 1)
        grid.add_report_grid_element(self.plot(grid.width), 1, 0)
        grid.add_report_grid_element(reporting_text.ReportingParagraph("Four"), 1, 1)
        return grid

    def plot(self, width):
        test_df = pd.DataFrame(
            {
                "Category": ["A", "B", "C", "D"],
                "Value": [10, 25, 15, 30],
            },
        )
        reporting_data = ReportingData(
            data_df=test_df,
            x_axis_column="Category",
            y_axis_columns=["Value"],
            plot_types=[ReportingPlotType.PIE],
            title="Test Plot",
        )
        reporting_plot = ReportingPlot(width=width)
        reporting_plot.generate(reporting_data)
        return reporting_plot


class MockMeta:
    def get_field(self, field: str):
        return field


@dataclass
class MockData:
    field_a: str
    field_b: int
    field_c: float
    field_d: datetime.datetime | datetime.date
    field_e: Decimal
    _meta: MockMeta = MockMeta()


class MockQuerySet:
    def __init__(self, *args):
        self.items = args

    def __iter__(self):
        return iter(self.items)

    def __len__(self):
        return len(self.items)

    def __getitem__(self, index):
        return self.items[index]

    def __eq__(self, other):
        if isinstance(other, list):
            return list(self.items) == other
        return NotImplemented

    def all(self):
        return self.items

    def count(self) -> int:
        return len(self.items)

    def get(self, **kwargs):
        return self.items[0]


@dataclass
class MockHub:
    pk: int = 1


@dataclass
class MockHubValueDate:
    """Stand-in for the HubValueDate a pk is resolved through.

    ``MontrekManager.get_object_from_pk`` looks the pk up as a HubValueDate and
    then fetches the row by its hub, so a repository mock has to offer both.
    """

    pk: int = 1
    hub: MockHub = field(default_factory=MockHub)


class MockRepository:
    display_field_names = {"field_a": "Repository Field A"}
    field_help_texts = {"field_b": "Help for field B"}

    def __init__(self, session_data: dict):
        self.session_data = session_data

    def get_all_fields(self) -> list[str]:
        return ["field_a", "field_b", "field_c", "field_d", "field_e"]

    def get_hub_value_date_object(self, pk: int) -> MockHubValueDate:
        return MockHubValueDate(pk=pk)

    def receive(self):
        return MockQuerySet(
            MockData(
                "a",
                1,
                1.0,
                timezone.make_aware(datetime.datetime(2024, 7, 13)),
                Decimal(1),
            ),
            MockData("b", 2, 2.0, datetime.datetime(2024, 7, 13), Decimal(2.2)),
            MockData("c", 3, 3.0, datetime.datetime(2024, 7, 13), Decimal(3)),
        )

    def set_order_fields(self, value):
        self._order_field = value

    def object_to_dict(self, obj: Any) -> dict:
        return {
            "field_a": "TestField",
            "field_b": 5,
            "field_c": 5.3,
            "field_d": timezone.make_aware(datetime.datetime(2025, 11, 7)),
            "field_e": Decimal(1),
        }

    def create_by_dict(self, _): ...


class MockHtmlRepository(MockRepository):
    def receive(self):
        return MockQuerySet(
            MockData(
                " &middot; &amp;  &lt;  &lt; &gt;  &gt; and &lowbar; ",
                1,
                1.0,
                timezone.make_aware(datetime.datetime(2024, 7, 13)),
                Decimal(1),
            ),
        )


class MockLongRepository:
    field_help_texts: dict[str, str] = {}

    def __init__(self, session_data: dict):
        self.session_data = session_data
        self._order_field = None

    def receive(self):
        mock_data = [
            MockData(
                str(i), i, 1.0, timezone.make_aware(datetime.datetime(2024, 7, 13)), i
            )
            for i in range(10000)
        ]
        return MockQuerySet(*mock_data)

    def get_order_fields(self):
        return self._order_field

    def set_order_fields(self, value):
        self._order_field = value


class MockIntTableElement(te.IntTableElement):
    def get_hover_text(self, obj: Any, _value: Any) -> str | None:
        return obj.field_a


class MockEmptyRepository(MockRepository):
    def receive(self):
        return MockQuerySet()


class MockHubRepository(MontrekRepository):
    hub_class = TestMontrekHub

    def set_annotations(self):
        self.add_satellite_fields_annotations(
            TestMontrekSatellite, ["test_name", "test_value"]
        )


class MockHubTableManager(MontrekTableManager):
    repository_class = MockHubRepository

    @property
    def table_elements(self) -> tuple[te.TableElement, ...]:
        return (
            te.StringTableElement(attr="test_name", name="Name"),
            te.StringTableElement(attr="test_value", name="Value"),
        )


class MockLargeHubTableManager(MockHubTableManager):
    is_large = True


class MockHiddenFilterFormHubTableManager(MockHubTableManager):
    show_filter_form = False


class MockMontrekTableManager(MontrekTableManager):
    repository_class = cast(type[MontrekRepository], MockRepository)
    table_title = "Mock Table"

    @property
    def table_elements(
        self,
    ) -> tuple[te.TableElement, ...]:
        return (
            te.StringTableElement(attr="field_a", name="Field A"),
            MockIntTableElement(attr="field_b", name="Field B"),
            te.FloatTableElement(attr="field_c", name="Field C"),
            te.DateTimeTableElement(attr="field_d", name="Field D"),
            te.EuroTableElement(attr="field_e", name="Field E"),
            te.LinkTableElement(
                name="Link",
                url="home",
                kwargs={},
                hover_text="Link",
                icon="icon",
            ),
            te.LinkTextTableElement(
                name="Link Text",
                url="home",
                kwargs={},
                hover_text="Link Text",
                text="field_a",
            ),
        )


class MockEmptyMontrekTableManager(MockMontrekTableManager):
    repository_class = cast(type[MontrekRepository], MockEmptyRepository)


class MockExportingMontrekTableManager(MontrekTableManager):
    """Shows one column on screen, exports all columns of the export manager."""

    repository_class = cast(type[MontrekRepository], MockRepository)
    export_manager_class = MockMontrekTableManager

    @property
    def table_elements(self) -> tuple[te.TableElement, ...]:
        return (te.StringTableElement(attr="field_a", name="Field A"),)


class MockRepositoryFilterFieldsManager(MockMontrekTableManager):
    """Opts out of table-element filter fields: falls back to the repository."""

    has_table_elements_filter_field = False


class MockFilterFieldsTableManager(MockMontrekTableManager):
    """Covers every way an element maps (or fails to map) to a filter field.

    ``LinkTableElement`` carries no field at all, ``LinkTextTableElement`` and
    ``LinkListTableElement`` carry theirs in ``text`` rather than ``attr``, and
    ``field_a`` is reached by three elements at once.
    """

    @property
    def table_elements(
        self,
    ) -> tuple[te.TableElement, ...]:
        return (
            te.StringTableElement(attr="field_a", name="Field A"),
            te.IntTableElement(attr="field_b", name="Field B"),
            te.LinkTableElement(
                name="Link",
                url="home",
                kwargs={},
                hover_text="Link",
                icon="icon",
            ),
            te.LinkTextTableElement(
                name="Link Text",
                url="home",
                kwargs={},
                hover_text="Link Text",
                text="field_a",
            ),
            te.LinkListTableElement(
                name="Link List",
                url="home",
                hover_text="Link List",
                text="field_a",
                list_attr="field_b",
                list_kwarg="pk",
            ),
        )


class MockMontrekDetailsManager(MontrekDetailsManager):
    repository_class = cast(type[MontrekRepository], MockRepository)

    @property
    def table_elements(
        self,
    ) -> tuple[te.TableElement, ...]:
        return (
            te.StringTableElement(attr="field_a", name="Field A"),
            te.IntTableElement(attr="field_b", name="Field B"),
            te.FloatTableElement(attr="field_c", name="Field C"),
            te.DateTimeTableElement(attr="field_d", name="Field D"),
            te.EuroTableElement(attr="field_e", name="Field E"),
            te.LinkTableElement(
                name="Link",
                url="home",
                kwargs={},
                hover_text="Link",
                icon="pencil",
            ),
            te.LinkTextTableElement(
                name="Link Text",
                url="home",
                kwargs={},
                hover_text="Link Text",
                text="field_a",
            ),
        )


class MockComparisonMontrekDetailsManager(MockMontrekDetailsManager):
    @property
    def table_elements(self) -> tuple[te.TableElement, ...]:
        return (
            te.ComparisonTableElement(
                attr="field_b", name="Field B vs C", comp_attr="field_c"
            ),
        )


class MockMontrekDetailsManager5Cols(MockMontrekDetailsManager):
    table_cols: int = 5
    header_col_width: float = 0.5


class MockHtmlMontrekTableManager(MockMontrekTableManager):
    repository_class = cast(type[MontrekRepository], MockHtmlRepository)


class MockCountingTableElementsManager(MockMontrekTableManager):
    """Records how often the ``table_elements`` property is read.

    Subclasses may build per-table state in that property (caches, shared
    containers), which is lost if it is re-evaluated for every row.
    """

    def __init__(self, session_data: dict | None = None):
        self.table_elements_reads = 0
        super().__init__(session_data)

    @property
    def table_elements(self) -> tuple[te.TableElement, ...]:
        self.table_elements_reads += 1
        return super().table_elements


class MockLongMontrekTableManager(MockMontrekTableManager):
    repository_class = cast(type[MontrekRepository], MockLongRepository)


class MockLongMontrekTableManager2(MockMontrekTableManager):
    is_large = True


class MockTwelveRowsRepository(MockRepository):
    def receive(self):
        return MockQuerySet(
            *(
                MockData(
                    f"row {i:02}", i, i / 2, datetime.date(2024, 7, 13), Decimal(i)
                )
                for i in range(12)
            )
        )


class MockDataTableManager(MockMontrekTableManager):
    repository_class = cast(type[MontrekRepository], MockTwelveRowsRepository)
    table_display = TableDisplay.DATATABLE


class MockHubDataTableManager(MockHubTableManager):
    table_display = TableDisplay.DATATABLE


class MockSmallLimitDataTableManager(MockDataTableManager):
    datatable_max_rows = 11


class MockLargeDataTableManager(MockDataTableManager):
    is_large = True


class MockSummaryRowDataTableManager(MockDataTableManager):
    show_summary_row = True


class MockUnsortableColumnDataTableManager(MockDataTableManager):
    @property
    def table_elements(self) -> tuple[te.TableElement, ...]:
        return (
            te.StringTableElement(attr="field_a", name="Field A"),
            te.IntTableElement(attr="field_b", name="Field B", sortable=False),
        )


class MockQuoteRepository(MockRepository):
    def receive(self):
        return MockQuerySet(
            MockData('a" onclick="x', 1, 1.0, datetime.date(2024, 7, 13), Decimal(1))
        )


class MockQuoteDataTableManager(MockDataTableManager):
    repository_class = cast(type[MontrekRepository], MockQuoteRepository)


class MockHttpResponse:
    content: str = ""

    def write(self, content):
        self.content += content

    def getvalue(self):
        return self.content


class MockMontrekDataFrameTableManager(MontrekDataFrameTableManager):
    repository_class = cast(type[MontrekRepository], MockLongRepository)

    @property
    def table_elements(
        self,
    ) -> tuple[te.TableElement, ...]:
        return (
            te.StringTableElement(attr="field_a", name="Field_A"),
            te.IntTableElement(attr="field_b", name="Field B"),
            te.FloatTableElement(attr="field_c", name="Field C"),
            te.DateTimeTableElement(attr="field_d", name="Field D"),
            te.EuroTableElement(attr="field_e", name="Field E"),
            te.LinkTableElement(
                name="Link",
                url="home",
                kwargs={},
                hover_text="Link",
                icon="icon",
            ),
            te.LinkTextTableElement(
                name="Link Text",
                url="home",
                kwargs={},
                hover_text="Link Text",
                text="field_a",
            ),
        )


class MockHiddenFilterFormDataFrameTableManager(MockMontrekDataFrameTableManager):
    show_filter_form = False


class MockField:
    def clean(self, field):
        return field


class MockErrorClass:
    def __init__(self, err_msg): ...


class MockFieldForm:
    fields = {"field_a": MockField()}
    error_class = MockErrorClass
    errors = {"error": ["error"]}

    def __init__(self, *args, **kwargs):
        pass

    def __getitem__(self, index):
        return "Test"


class MockMontrekReportFieldEditView(MontrekReportFieldEditView):
    manager_class = MockMontrekTableManager
    form_class = cast(type[MontrekCreateForm], MockFieldForm)


class MockMontrekReportFieldEditViewValidationError(MockMontrekReportFieldEditView):
    def form_valid(self, form, edit_data: dict, request, field):
        raise forms.ValidationError("Validation Error raised!")


class MockSummaryRowTableManager(MockMontrekTableManager):
    show_summary_row = True


class MockLongSummaryRowTableManager(MockLongMontrekTableManager):
    show_summary_row = True


class MockSummaryRowDataFrameTableManager(MockMontrekDataFrameTableManager):
    show_summary_row = True


class MockDataFrameHookTableManager(MockMontrekDataFrameTableManager):
    """Builds its rows from a DataFrame instead of taking them from the
    session data."""

    row_count = 3

    def get_dataframe(self) -> pd.DataFrame:
        # Read through the repository, as a table built from a query would
        self.source_repository_session_data = self.source_repository.session_data
        return pd.DataFrame(
            {
                "field_a": [f"row {index}" for index in range(self.row_count)],
                "field_b": list(range(self.row_count)),
            }
        )


class MockLargeDataFrameHookTableManager(MockDataFrameHookTableManager):
    row_count = 30000


class MockEmptyDataFrameHookTableManager(MockDataFrameHookTableManager):
    row_count = 0


class MockRowsHookTableManager(MockMontrekDataFrameTableManager):
    """Builds its rows as dicts, keeping None as it is."""

    def get_rows(self) -> list[dict]:
        return [
            {"field_a": "a", "field_b": None},
            {"field_a": "b", "field_b": 2},
        ]
