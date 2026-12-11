import dataclasses
import datetime
import io
import json
import re
from decimal import Decimal
from pathlib import Path
from typing import cast
from unittest.mock import patch
from urllib.parse import unquote

import numpy as np
import pandas as pd
from baseclasses.tests.factories.baseclass_factories import TestMontrekSatelliteFactory
from bs4 import BeautifulSoup, Tag
from baseclasses.dataclasses.montrek_message import MontrekMessageWarning
from django.contrib.auth.models import Permission
from django.core import mail
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.test import TestCase, override_settings
from montrek.utils import SystemFormatting
from reporting.dataclasses.table_display_types import TableDisplay
from django.utils import timezone
from reporting.tests.mocks import (
    MockCountingTableElementsManager,
    MockDataTableManager,
    MockHubDataTableManager,
    MockLargeDataTableManager,
    MockSmallLimitDataTableManager,
    MockQuoteDataTableManager,
    MockSummaryRowDataTableManager,
    MockUnsortableColumnDataTableManager,
    MockDataFrameHookTableManager,
    MockEmptyDataFrameHookTableManager,
    MockEmptyMontrekTableManager,
    MockExportingMontrekTableManager,
    MockFilterFieldsTableManager,
    MockHiddenFilterFormDataFrameTableManager,
    MockHiddenFilterFormHubTableManager,
    MockHtmlMontrekTableManager,
    MockHubTableManager,
    MockLargeHubTableManager,
    MockLongMontrekTableManager,
    MockLongMontrekTableManager2,
    MockLargeDataFrameHookTableManager,
    MockMontrekDataFrameTableManager,
    MockMontrekTableManager,
    MockRepositoryFilterFieldsManager,
    MockRowsHookTableManager,
    MockSummaryRowDataFrameTableManager,
)
from testing.decorators.add_logged_in_user import add_logged_in_user
from user.tests.factories.montrek_user_factories import MontrekUserFactory


class TestMontrekTableManager(TestCase):
    BASE_DIR = Path(__file__).resolve().parent.parent
    rebase = False

    def setUp(self):
        self.user = MontrekUserFactory()

    def normailze_html(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        return soup.prettify()

    def test_to_html_empty_table_shows_empty_state(self):
        html = MockEmptyMontrekTableManager().to_html()
        self.assertIn("empty-state", html)
        self.assertIn("No entries found", html)

    def test_to_html_with_data_has_no_empty_state(self):
        html = MockMontrekTableManager().to_html()
        self.assertNotIn("empty-state", html)

    def test_to_html_exact_match(self):
        html = MockMontrekTableManager().to_html()
        soup = BeautifulSoup(html, "html.parser")
        table = soup.find("table")
        normalized = self.normailze_html(str(table))
        if self.rebase:
            (self.BASE_DIR / "data" / "html_exact.html").write_text(
                normalized, encoding="utf-8"
            )
            return

        expected = (self.BASE_DIR / "data" / "html_exact.html").read_text(
            encoding="utf-8"
        )

        self.assertEqual(normalized, expected)

    def test_get_display_fields_reads_table_elements_once(self):
        manager = MockCountingTableElementsManager()

        rows = manager.get_display_fields()

        self.assertEqual(len(rows), 3)
        self.assertEqual(manager.table_elements_reads, 1)

    def test_to_html_shows_help_icon_for_columns_with_help_text(self):
        soup = BeautifulSoup(MockMontrekTableManager().to_html(), "html.parser")
        icons = soup.select("thead th .th-help-icon")
        self.assertEqual(len(icons), 1)
        self.assertEqual(icons[0].get("data-bs-title"), "Help for field B")
        th = icons[0].find_parent("th")
        self.assertEqual(
            th.find("button")["onclick"],
            "document.getElementById('form-order_by-action').value='field_b'",
        )
        self.assertIsNone(th.get("data-bs-toggle"))

    def test_to_pdf_html_has_no_help_icons(self):
        html = MockMontrekTableManager().to_pdf_html()
        self.assertNotIn("th-help-icon", html)

    def test_to_html_reads_table_elements_once(self):
        manager = MockCountingTableElementsManager()

        manager.to_html()

        self.assertEqual(manager.table_elements_reads, 1)

    def test_get_display_fields_accepts_prebuilt_table_elements(self):
        manager = MockCountingTableElementsManager()
        table_elements = manager.table_elements

        rows = manager.get_display_fields(table_elements)

        self.assertEqual(len(rows), 3)
        self.assertEqual(manager.table_elements_reads, 1)

    def test_render_single_row_has_one_row_with_all_cells(self):
        manager = MockMontrekTableManager()
        row_obj = list(manager.get_table())[0]
        soup = BeautifulSoup(manager.render_single_row(row_obj), "html.parser")
        rows = soup.find_all("tr")
        self.assertEqual(len(rows), 1)
        # One <td> per table element, exactly like a full-table row.
        self.assertEqual(len(rows[0].find_all("td")), len(manager.table_elements))

    def test_render_single_row_markup_matches_full_table_row(self):
        manager = MockMontrekTableManager()
        row_obj = list(manager.get_table())[0]
        single_tr = BeautifulSoup(
            manager.render_single_row(row_obj), "html.parser"
        ).find("tr")
        full_first_tr = (
            BeautifulSoup(manager.to_html(), "html.parser").find("tbody").find("tr")
        )
        # A swapped-in row is byte-for-byte the same markup as the table's row.
        self.assertEqual(single_tr.prettify(), full_first_tr.prettify())

    def test_to_latex(self):
        test_latex = MockMontrekTableManager().to_latex()
        self.assertTrue(test_latex.startswith("\n\\begin{table}"))
        self.assertTrue(test_latex.endswith("\\end{table}\n\n"))

    def test_latex_rows_per_page_default(self):
        self.assertEqual(MockMontrekTableManager().latex_rows_per_page, 25)

    def test_latex_rows_per_page_custom_controls_page_breaks(self):
        # MockMontrekTableManager has 3 rows; rows_per_page=2 → break after row 2
        # → 1 extra \begin{tabularx} from the break + 1 outer = 2 total
        class TwoRowPageManager(MockMontrekTableManager):
            latex_rows_per_page = 2

        output = TwoRowPageManager().to_latex()
        self.assertEqual(output.count("\\begin{tabularx}"), 2)
        self.assertIn("\\newpage", output)

    def test_latex_rows_per_page_no_break_when_rows_fit(self):
        # MockMontrekTableManager has 3 rows; rows_per_page=10 → no break
        class LargePageManager(MockMontrekTableManager):
            latex_rows_per_page = 10

        output = LargePageManager().to_latex()
        self.assertEqual(output.count("\\begin{tabularx}"), 1)
        self.assertNotIn("\\newpage", output)

    def test_to_json(self):
        test_json = MockMontrekTableManager().to_json()
        expected_json = [
            {
                "field_a": "a",
                "field_b": 1,
                "field_c": 1.0,
                "field_d": "2024-07-13T00:00:00",
                "field_e": 1.0,
            },
            {
                "field_a": "b",
                "field_b": 2,
                "field_c": 2.0,
                "field_d": "2024-07-13T00:00:00",
                "field_e": 2.2,
            },
            {
                "field_a": "c",
                "field_b": 3,
                "field_c": 3.0,
                "field_d": "2024-07-13T00:00:00",
                "field_e": 3.0,
            },
        ]
        self.assertEqual(test_json, expected_json)

    @add_logged_in_user()
    def test_download_csv(self):
        manager = MockMontrekTableManager({"user_id": self.user.id})
        response = manager.download_or_mail_csv()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "text/csv",
        )
        content_disposition = response["Content-Disposition"]
        # Check the Content-Disposition header using regex
        filename_pattern = r'attachment; filename="mockmontrektablemanager_\d{14}\.csv"'
        self.assertRegex(content_disposition, filename_pattern)
        self.assertEqual(
            response.getvalue(),
            b"Field A,Field B,Field C,Field D,Field E,Link Text\na,1,1.0,2024-07-13,1.0,a\nb,2,2.0,2024-07-13,2.2,b\nc,3,3.0,2024-07-13,3.0,c\n",
        )

    @add_logged_in_user()
    def test_download_excel(self):
        manager = MockMontrekTableManager({"user_id": self.user.id})
        response = manager.download_or_mail_excel()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        # Check the Content-Disposition header using regex
        content_disposition = response["Content-Disposition"]
        filename_pattern = (
            r'attachment; filename="mockmontrektablemanager_\d{14}\.xlsx"'
        )
        self.assertRegex(content_disposition, filename_pattern)
        with io.BytesIO(response.content) as f:
            excel_file = pd.read_excel(f)
            expected_df = pd.DataFrame(
                {
                    "Field A": ["a", "b", "c"],
                    "Field B": [1, 2, 3],
                    "Field C": [1.0, 2.0, 3.0],
                    "Field D": [
                        datetime.datetime(2024, 7, 13),
                        datetime.datetime(2024, 7, 13),
                        datetime.datetime(2024, 7, 13),
                    ],
                    "Field E": [1, 2.2, 3],
                    "Link Text": ["a", "b", "c"],
                }
            )
            pd.testing.assert_frame_equal(excel_file, expected_df, check_dtype=False)

    def test_to_excel_with_show_table_title_places_title_and_offsets_data(self):
        from openpyxl import load_workbook

        manager = MockMontrekTableManager()
        output = io.BytesIO()
        manager.to_excel(output, show_table_title=True)
        output.seek(0)
        wb = load_workbook(output, read_only=True)
        ws = wb.active

        self.assertEqual(ws.cell(row=2, column=1).value, manager.table_title)
        header = [ws.cell(row=4, column=col).value for col in range(1, 7)]
        self.assertIn("Field A", header)
        self.assertIn("Field B", header)
        data_row = [ws.cell(row=5, column=col).value for col in range(1, 7)]
        self.assertIn("a", data_row)

    def test_to_excel_without_show_table_title_data_starts_at_row_1(self):
        from openpyxl import load_workbook

        manager = MockMontrekTableManager()
        output = io.BytesIO()
        manager.to_excel(output)
        output.seek(0)
        wb = load_workbook(output, read_only=True)
        ws = wb.active

        header = [ws.cell(row=1, column=col).value for col in range(1, 7)]
        self.assertIn("Field A", header)
        data_row = [ws.cell(row=2, column=col).value for col in range(1, 7)]
        self.assertIn("a", data_row)

    def test_get_table_elements_name_to_field_map(self):
        manager = MockMontrekTableManager()
        name_to_field_map = manager.get_table_elements_name_to_field_map()
        expected_map = {
            "Field A": "field_a",
            "Field B": "field_b",
            "Field C": "field_c",
            "Field D": "field_d",
            "Field E": "field_e",
            "Link": "",
            "Link Text": "field_a",
        }
        self.assertEqual(name_to_field_map, expected_map)

    def test_large_download_excel(self):
        for manager_cls in (MockLongMontrekTableManager, MockLongMontrekTableManager2):
            manager = manager_cls({"user_id": self.user.id, "host_url": "test_server"})
            response = manager.download_or_mail_excel()
            self.assertEqual(response.status_code, 302)
            sent_email = mail.outbox[0]
            self.assertTrue(sent_email.subject.endswith(".xlsx is ready for download"))
            self.assertEqual(sent_email.to, [self.user.email])
            self.assertTrue(
                "Please download the table from the link below:"
                in sent_email.message().as_string()
            )
            self.assertEqual(
                manager.messages[-1].message,
                "Table is too large to download. Sending it by mail.",
            )

    def test_mailed_link_downloads_the_table_for_its_user(self):
        for filetype, download in (
            ("csv", "download_or_mail_csv"),
            ("xlsx", "download_or_mail_excel"),
        ):
            with self.subTest(filetype):
                mail.outbox.clear()
                manager = MockLongMontrekTableManager(
                    {"user_id": self.user.id, "host_url": "test_server"}
                )
                getattr(manager, download)()
                link = re.search(
                    r"href='test_server([^']+)'", mail.outbox[0].message().as_string()
                )
                url = unquote(link.group(1))
                self.client.force_login(MontrekUserFactory())
                self.assertEqual(self.client.get(url).status_code, 404)
                self.client.force_login(self.user)
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                content = b"".join(response.streaming_content)
                self.assertTrue(content)
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_large_download_csv(self):
        for manager_cls in (MockLongMontrekTableManager, MockLongMontrekTableManager2):
            manager = manager_cls({"user_id": self.user.id, "host_url": "test_server"})
            response = manager.download_or_mail_csv()
            self.assertEqual(response.status_code, 302)
            sent_email = mail.outbox[0]
            self.assertTrue(sent_email.subject.endswith(".csv is ready for download"))
            self.assertEqual(sent_email.to, [self.user.email])
            self.assertTrue(
                "Please download the table from the link below:"
                in sent_email.message().as_string()
            )
            self.assertEqual(
                manager.messages[-1].message,
                "Table is too large to download. Sending it by mail.",
            )

    @add_logged_in_user()
    def test_download_markdown(self):
        manager = MockMontrekTableManager({"user_id": self.user.id})
        response = manager.download_or_mail_markdown()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/markdown")
        self.assertRegex(
            response["Content-Disposition"],
            r'attachment; filename="mockmontrektablemanager_\d{14}\.md"',
        )
        self.assertEqual(response.content.decode(), manager.to_markdown())

    @add_logged_in_user()
    def test_large_download_markdown(self):
        manager = MockLongMontrekTableManager(
            {"user_id": self.user.id, "host_url": "test_server"}
        )
        response = manager.download_or_mail_markdown()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(mail.outbox[0].subject.endswith(".md is ready for download"))

    def test_set_paginate_by(self):
        test_manager = MockLongMontrekTableManager({})
        self.assertEqual(test_manager.paginate_by, 10)
        query = test_manager.get_table()
        self.assertEqual(len(query), 10)

        test_manager = MockLongMontrekTableManager({"current_paginate_by": 20})
        self.assertEqual(test_manager.paginate_by, 20)
        query = test_manager.get_table()
        self.assertEqual(len(query), 20)
        test_manager = MockLongMontrekTableManager({"current_paginate_by": 0})
        self.assertEqual(test_manager.paginate_by, 5)
        query = test_manager.get_table()
        self.assertEqual(len(query), 5)

    def test_set_is_compact_format(self):
        test_manager = MockLongMontrekTableManager({})
        self.assertEqual(test_manager.is_current_compact_format, False)

        test_manager = MockLongMontrekTableManager({"current_is_compact_format": True})
        self.assertEqual(test_manager.is_current_compact_format, True)
        test_manager = MockLongMontrekTableManager({"current_is_compact_format": False})
        self.assertEqual(test_manager.is_current_compact_format, False)

    def test_order_field(self):
        test_manager = MockLongMontrekTableManager({})
        self.assertEqual(test_manager.order_field, None)
        self.assertEqual(test_manager.repository.get_order_fields(), None)

        test_manager = MockLongMontrekTableManager({"order_field": "field_a"})
        self.assertEqual(test_manager.order_field, "field_a")
        self.assertFalse(test_manager.order_descending)
        test_manager.get_table()
        self.assertEqual(test_manager.repository.get_order_fields(), ("field_a",))
        test_manager = MockLongMontrekTableManager({"order_field": "-field_a"})
        self.assertEqual(test_manager.order_field, "-field_a")
        self.assertTrue(test_manager.order_descending)
        test_manager.get_full_table()
        self.assertEqual(test_manager.repository.get_order_fields(), ("-field_a",))

    def test_df_without_html(self):
        manager = MockHtmlMontrekTableManager()
        test_df = manager.get_df()
        self.assertEqual(test_df.loc[0, "Field A"], " · &  <  < >  > and _ ")

    def test_to_pdf_html_has_no_sort_buttons(self):
        html = MockMontrekTableManager().to_pdf_html()
        soup = BeautifulSoup(html, "html.parser")
        self.assertEqual(len(soup.find_all("button")), 0)

    def test_to_pdf_html_column_names_in_th(self):
        html = MockMontrekTableManager().to_pdf_html()
        soup = BeautifulSoup(html, "html.parser")
        header_texts = [th.get_text(strip=True) for th in soup.find_all("th")]
        for col in ("Field A", "Field B", "Field C", "Field D", "Field E"):
            self.assertIn(col, header_texts)

    def test_to_pdf_html_excludes_link_table_elements(self):
        html = MockMontrekTableManager().to_pdf_html()
        soup = BeautifulSoup(html, "html.parser")
        header_texts = [th.get_text(strip=True) for th in soup.find_all("th")]
        self.assertNotIn("Link", header_texts)

    def test_to_pdf_html_includes_all_data_rows(self):
        html = MockMontrekTableManager().to_pdf_html()
        soup = BeautifulSoup(html, "html.parser")
        rows = soup.find("tbody").find_all("tr")
        self.assertEqual(len(rows), 3)


class TestExportManager(TestCase):
    def setUp(self):
        self.user = MontrekUserFactory()

    def test_export_manager_defaults_to_self(self):
        manager = MockMontrekTableManager()
        self.assertIs(manager.export_manager, manager)

    def test_export_manager_shares_messages(self):
        manager = MockExportingMontrekTableManager()
        self.assertIsInstance(manager.export_manager, MockMontrekTableManager)
        self.assertIs(manager.export_manager.messages, manager.messages)

    def test_to_json_uses_export_manager(self):
        self.assertEqual(
            MockExportingMontrekTableManager().to_json(),
            MockMontrekTableManager().to_json(),
        )

    @add_logged_in_user()
    def test_download_csv_uses_export_manager(self):
        manager = MockExportingMontrekTableManager({"user_id": self.user.id})
        response = manager.download_or_mail_csv()
        self.assertEqual(response.status_code, 200)
        header = response.getvalue().decode().splitlines()[0]
        self.assertEqual(header, "Field A,Field B,Field C,Field D,Field E,Link Text")

    @add_logged_in_user()
    def test_download_excel_uses_export_manager(self):
        manager = MockExportingMontrekTableManager({"user_id": self.user.id})
        response = manager.download_or_mail_excel()
        self.assertEqual(response.status_code, 200)
        with io.BytesIO(response.content) as f:
            excel_file = pd.read_excel(f)
        self.assertEqual(
            excel_file.columns.to_list(),
            ["Field A", "Field B", "Field C", "Field D", "Field E", "Link Text"],
        )


class TestTableElementFilterFields(TestCase):
    """Filter fields of a table manager are derived from its table elements.

    With ``has_table_elements_filter_field`` the user filters on what the table
    actually shows, labelled by the column header, instead of on every field the
    repository happens to annotate. Managers can opt out and fall back to the
    repository.
    """

    def test_all_fields_are_the_fields_of_the_table_elements(self):
        manager = MockFilterFieldsTableManager()
        self.assertEqual(manager.get_all_fields(), ["field_a", "field_b"])

    def test_all_fields_match_the_display_field_names(self):
        manager = MockFilterFieldsTableManager()
        self.assertEqual(
            manager.get_all_fields(), list(manager.get_display_field_names())
        )

    def test_display_field_names_are_the_column_headers(self):
        manager = MockMontrekTableManager()
        display_field_names = manager.get_display_field_names()
        self.assertEqual(display_field_names["field_b"], "Field B")
        self.assertEqual(display_field_names["field_e"], "Field E")

    def test_link_text_element_contributes_its_text_field(self):
        # ``LinkTextTableElement`` holds its field in ``text``, not in ``attr``.
        manager = MockFilterFieldsTableManager()
        self.assertIn("field_a", manager.get_all_fields())

    def test_field_less_elements_are_not_filterable(self):
        # The icon-only ``LinkTableElement`` has no field to filter on.
        manager = MockFilterFieldsTableManager()
        self.assertNotIn("", manager.get_all_fields())
        self.assertNotIn("", manager.get_display_field_names())
        self.assertNotIn("Link", manager.get_display_field_names().values())

    def test_field_used_by_several_elements_appears_once(self):
        # ``field_a`` is reached by a string, a link text and a link list column.
        manager = MockFilterFieldsTableManager()
        fields = manager.get_all_fields()
        self.assertEqual(fields.count("field_a"), 1)

    def test_field_used_by_several_elements_is_labelled_by_the_last_one(self):
        manager = MockFilterFieldsTableManager()
        self.assertEqual(manager.get_display_field_names()["field_a"], "Link List")

    def test_field_choices_are_labelled_and_sorted_by_label(self):
        manager = MockFilterFieldsTableManager()
        self.assertEqual(
            manager.get_std_queryset_field_choices(),
            [("field_b", "Field B"), ("field_a", "Link List")],
        )

    def test_field_choices_never_contain_an_empty_choice(self):
        manager = MockMontrekTableManager()
        for field, description in manager.get_std_queryset_field_choices():
            with self.subTest(field=field):
                self.assertTrue(field)
                self.assertTrue(description)

    def test_opting_out_falls_back_to_the_repository_fields(self):
        manager = MockRepositoryFilterFieldsManager()
        self.assertEqual(
            manager.get_all_fields(),
            manager.repository.get_all_fields(),
        )

    def test_opting_out_falls_back_to_the_repository_display_names(self):
        manager = MockRepositoryFilterFieldsManager()
        choices = dict(manager.get_std_queryset_field_choices())
        # ``field_a`` is renamed by the repository, ``field_b`` is titleised.
        self.assertEqual(choices["field_a"], "Repository Field A")
        self.assertEqual(choices["field_b"], "Field B")

    def test_opting_out_ignores_the_table_elements(self):
        # ``MockRepository`` knows nothing about the link columns.
        manager = MockRepositoryFilterFieldsManager()
        descriptions = [
            description for _, description in manager.get_std_queryset_field_choices()
        ]
        self.assertNotIn("Link Text", descriptions)
        self.assertEqual(descriptions.count("Field A"), 0)

    def test_table_elements_are_read_once_per_choices_call(self):
        manager = MockCountingTableElementsManager()
        manager.get_std_queryset_field_choices()
        self.assertEqual(manager.table_elements_reads, 1)


class UnsortableFieldBDataFrameTableManager(MockMontrekDataFrameTableManager):
    @property
    def table_elements(self):
        return tuple(
            (
                dataclasses.replace(element, sortable=False)
                if getattr(element, "attr", None) == "field_b"
                else element
            )
            for element in super().table_elements
        )


class TestMontrekDataFrameTableManager(TestCase):
    def setUp(self):
        self.user = MontrekUserFactory()
        input_df = pd.DataFrame(
            {
                "field_a": ["a", "b", "c"],
                "field_b": [1, 2, 3],
                "field_c": [1.0, 2.0, 3.0],
                "field_d": [
                    datetime.datetime(2024, 7, 13),
                    datetime.datetime(2024, 7, 13),
                    timezone.datetime(2024, 7, 13),
                ],
                "field_e": [Decimal(1), Decimal(2), Decimal(3)],
                "Link Text": ["a", "b", "c"],
            }
        )
        large_df = pd.DataFrame(
            {
                "field_a": ["a", "b", "c"] * 10000,
                "field_b": [1, 2, 3] * 10000,
                "field_c": [1.0, 2.0, 3.0] * 10000,
                "field_d": [
                    datetime.datetime(2024, 7, 13),
                    datetime.datetime(2024, 7, 13),
                    timezone.datetime(2024, 7, 13),
                ]
                * 10000,
                "Link Text": ["a", "b", "c"] * 10000,
            }
        )
        self.manager = MockMontrekDataFrameTableManager(
            {
                "user_id": self.user.id,
                "host_url": "test_server",
                "df_data": input_df.to_dict(orient="records"),
            }
        )
        self.large_manager = MockMontrekDataFrameTableManager(
            {
                "user_id": self.user.id,
                "host_url": "test_server",
                "df_data": large_df.to_dict(orient="records"),
            }
        )

    def test_to_html(self):
        test_html = self.manager.to_html()
        soup = BeautifulSoup(test_html, "html.parser")
        table = soup.find("table")
        rows = table.find_all("tr")
        self.assertEqual(len(rows), 4)
        headers = soup.find_all("th")
        expected_headers = [
            "Field_A",
            "Field B",
            "Field C",
            "Field D",
            "Field E",
            "Link",
            "Link Text",
        ]
        header_texts = [th.get_text(strip=True) for th in headers]
        self.assertEqual(header_texts, expected_headers)

    def test_to_latex(self):
        test_latex = self.manager.to_latex()
        self.assertTrue(test_latex.startswith("\n\\begin{table}"))
        self.assertTrue(test_latex.endswith("\\end{table}\n\n"))
        self.assertIn("Field\\_A", test_latex)

    def test_download_csv(self):
        response = self.manager.download_or_mail_csv()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "text/csv",
        )
        # Check the Content-Disposition header using regex
        content_disposition = response["Content-Disposition"]
        filename_pattern = (
            r'attachment; filename="mockmontrekdataframetablemanager_\d{14}\.csv"'
        )
        self.assertRegex(content_disposition, filename_pattern)
        self.assertEqual(
            response.getvalue(),
            b"Field_A,Field B,Field C,Field D,Field E,Link Text\na,1,1.0,2024-07-13,1,a\nb,2,2.0,2024-07-13,2,b\nc,3,3.0,2024-07-13,3,c\n",
        )

    def test_download_excel(self):
        response = self.manager.download_or_mail_excel()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        # Check the Content-Disposition header using regex
        content_disposition = response["Content-Disposition"]
        filename_pattern = (
            r'attachment; filename="mockmontrekdataframetablemanager_\d{14}\.xlsx"'
        )
        self.assertRegex(content_disposition, filename_pattern)
        with io.BytesIO(response.content) as f:
            excel_file = pd.read_excel(f)
            expected_df = pd.DataFrame(
                {
                    "Field_A": ["a", "b", "c"],
                    "Field B": [1, 2, 3],
                    "Field C": [1.0, 2.0, 3.0],
                    "Field D": [
                        datetime.datetime(2024, 7, 13),
                        datetime.datetime(2024, 7, 13),
                        timezone.datetime(2024, 7, 13),
                    ],
                    "Field E": [1.0, 2.0, 3.0],
                    "Link Text": ["a", "b", "c"],
                }
            )
            pd.testing.assert_frame_equal(excel_file, expected_df, check_dtype=False)

    def test_get_table_elements_name_to_field_map(self):
        name_to_field_map = self.manager.get_table_elements_name_to_field_map()
        expected_map = {
            "Field_A": "field_a",
            "Field B": "field_b",
            "Field C": "field_c",
            "Field D": "field_d",
            "Field E": "field_e",
            "Link": "",
            "Link Text": "field_a",
        }
        self.assertEqual(name_to_field_map, expected_map)

    def test_large_download_excel(self):
        response = self.large_manager.download_or_mail_excel()
        self.assertEqual(response.status_code, 302)
        sent_email = mail.outbox[0]
        self.assertTrue(sent_email.subject.endswith(".xlsx is ready for download"))
        self.assertEqual(sent_email.to, [self.user.email])
        self.assertTrue(
            "Please download the table from the link below:"
            in sent_email.message().as_string()
        )
        self.assertEqual(
            self.large_manager.messages[-1].message,
            "Table is too large to download. Sending it by mail.",
        )

    def test_large_download_csv(self):
        response = self.large_manager.download_or_mail_csv()

        self.assertEqual(response.status_code, 302)
        sent_email = mail.outbox[0]
        self.assertTrue(sent_email.subject.endswith(".csv is ready for download"))
        self.assertEqual(sent_email.to, [self.user.email])
        self.assertTrue(
            "Please download the table from the link below:"
            in sent_email.message().as_string()
        )
        self.assertEqual(
            self.large_manager.messages[-1].message,
            "Table is too large to download. Sending it by mail.",
        )

    def filtered_manager(self, filter_dict: dict) -> MockMontrekDataFrameTableManager:
        return MockMontrekDataFrameTableManager(
            {
                "user_id": self.user.id,
                "host_url": "test_server",
                "request_path": "/table",
                "filter": {"/table": filter_dict},
                "df_data": self.manager.df_data,
            }
        )

    def test_filter_limits_the_rows(self):
        manager = self.filtered_manager(
            {"field_b__gte": {"filter_value": "2", "filter_negate": False}}
        )
        self.assertEqual([row["field_a"] for row in manager.get_table()], ["b", "c"])
        # The rows are kept as given
        self.assertIs(manager.get_full_table()[0], self.manager.df_data[1])
        self.assertEqual(manager.messages, [])

    def test_filter_applies_to_the_download(self):
        manager = self.filtered_manager(
            {"field_a__exact": {"filter_value": "b", "filter_negate": True}}
        )
        response = manager.download_or_mail_csv()
        self.assertEqual(
            response.getvalue(),
            b"Field_A,Field B,Field C,Field D,Field E,Link Text\na,1,1.0,2024-07-13,1,a\nc,3,3.0,2024-07-13,3,c\n",
        )

    def test_datatable_shows_all_rows_with_their_raw_values(self):
        rows = [
            {"field_a": f"r{i}", "field_b": i, "Link Text": f"r{i}"} for i in range(12)
        ]
        with patch.object(
            MockMontrekDataFrameTableManager, "table_display", TableDisplay.DATATABLE
        ):
            manager = MockMontrekDataFrameTableManager(
                {"user_id": self.user.id, "df_data": rows}
            )
            soup = BeautifulSoup(manager.to_html(), "html.parser")
        body_rows = soup.select("table.montrek-datatable tbody tr")
        self.assertEqual(len(body_rows), 12)
        self.assertEqual(body_rows[11].find_all("td")[1]["data-order"], "11")

    def test_datatable_sorts_missing_values_as_empty(self):
        rows = [
            {"field_a": "a", "field_b": 10, "field_c": float("nan"), "Link Text": "a"},
            {"field_a": "b", "field_b": 2, "field_c": 1.5, "Link Text": "b"},
        ]
        with patch.object(
            MockMontrekDataFrameTableManager, "table_display", TableDisplay.DATATABLE
        ):
            manager = MockMontrekDataFrameTableManager(
                {"user_id": self.user.id, "df_data": rows}
            )
            soup = BeautifulSoup(manager.to_html(), "html.parser")
        first, second = soup.select("table.montrek-datatable tbody tr")
        self.assertEqual(first.find_all("td")[2]["data-order"], "")
        self.assertEqual(second.find_all("td")[2]["data-order"], "1.5")

    def test_datatable_with_too_many_rows_falls_back(self):
        with patch.object(
            MockMontrekDataFrameTableManager, "table_display", TableDisplay.DATATABLE
        ):
            html = self.large_manager.to_html()
        self.assertNotIn("montrek-datatable", html)
        self.assertIsInstance(self.large_manager.messages[0], MontrekMessageWarning)

    def test_filter_is_ignored_without_filter_form(self):
        session_data = self.filtered_manager(
            {"field_b__gte": {"filter_value": "2", "filter_negate": False}}
        ).session_data
        manager = MockHiddenFilterFormDataFrameTableManager(session_data)
        self.assertEqual(
            [row["field_a"] for row in manager.get_table()], ["a", "b", "c"]
        )

    def test_filter_of_another_path_does_not_apply(self):
        manager = self.filtered_manager({})
        manager_other = MockMontrekDataFrameTableManager(
            manager.session_data
            | {
                "filter": {
                    "/other": {
                        "field_a__exact": {"filter_value": "b", "filter_negate": False}
                    }
                }
            }
        )
        self.assertEqual(len(manager_other.get_table()), 3)

    def test_filter_that_cannot_be_applied_yields_no_rows(self):
        manager = self.filtered_manager(
            {"field_b__exact": {"filter_value": "1.5", "filter_negate": False}}
        )
        self.assertEqual(manager.get_table(), [])
        self.assertTrue(manager.get_df().empty)
        self.assertEqual(len(manager.messages), 1)
        self.assertIn("Filter could not be applied", manager.messages[0].message)

    def test_filter_without_matching_rows_keeps_the_headers(self):
        manager = self.filtered_manager(
            {"field_a__exact": {"filter_value": "x", "filter_negate": False}}
        )
        self.assertEqual(manager.get_table(), [])
        self.assertEqual(
            manager.download_or_mail_csv().getvalue(),
            b"Field_A,Field B,Field C,Field D,Field E,Link Text\n",
        )

    def test_filtered_excel_frame_keeps_the_rows_above_the_summary(self):
        manager = MockSummaryRowDataFrameTableManager(
            self.filtered_manager(
                {"field_b__gte": {"filter_value": "2", "filter_negate": False}}
            ).session_data
        )
        frame = manager.get_excel_frame()
        self.assertEqual(list(frame["Field_A"][:2]), ["b", "c"])
        self.assertEqual(len(frame), 3)

    def test_filter_on_a_table_without_rows(self):
        manager = MockMontrekDataFrameTableManager(
            self.filtered_manager({}).session_data
            | {
                "filter": {
                    "/table": {
                        "field_a__exact": {"filter_value": "b", "filter_negate": False}
                    }
                },
                "df_data": [],
            }
        )
        self.assertEqual(manager.get_table(), [])
        self.assertEqual(manager.messages, [])

    def ordered_manager(
        self, order_field: str, df_data: list[dict] | None = None
    ) -> MockMontrekDataFrameTableManager:
        return MockMontrekDataFrameTableManager(
            {
                "user_id": self.user.id,
                "host_url": "test_server",
                "order_field": order_field,
                "df_data": self.manager.df_data if df_data is None else df_data,
            }
        )

    def test_order_sorts_the_rows(self):
        manager = self.ordered_manager("-field_b")
        self.assertEqual(
            [row["field_a"] for row in manager.get_table()], ["c", "b", "a"]
        )
        # The rows are kept as given
        self.assertIs(manager.get_full_table()[0], self.manager.df_data[2])
        self.assertEqual(manager.messages, [])

    def test_order_applies_to_the_download(self):
        manager = self.ordered_manager("-field_b")
        self.assertEqual(list(manager.get_df()["Field_A"]), ["c", "b", "a"])
        self.assertEqual(list(manager.get_df().index), [0, 1, 2])

    def test_order_puts_empty_values_last_and_keeps_ties(self):
        df_data = [
            {"field_a": "a", "field_b": 2},
            {"field_a": "b", "field_b": None},
            {"field_a": "c", "field_b": 1},
            {"field_a": "d", "field_b": 2},
        ]
        ascending = self.ordered_manager("field_b", df_data)
        descending = self.ordered_manager("-field_b", df_data)
        self.assertEqual(
            [row["field_a"] for row in ascending.get_table()], ["c", "a", "d", "b"]
        )
        self.assertEqual(
            [row["field_a"] for row in descending.get_table()], ["a", "d", "c", "b"]
        )

    def test_order_follows_the_filter(self):
        manager = MockMontrekDataFrameTableManager(
            self.filtered_manager(
                {"field_b__gte": {"filter_value": "2", "filter_negate": False}}
            ).session_data
            | {"order_field": "-field_b"}
        )
        self.assertEqual([row["field_a"] for row in manager.get_table()], ["c", "b"])

    def test_order_by_an_unknown_field_keeps_the_rows(self):
        manager = self.ordered_manager("unknown")
        self.assertEqual(
            [row["field_a"] for row in manager.get_table()], ["a", "b", "c"]
        )
        self.assertEqual(len(manager.messages), 1)
        self.assertIn("Table could not be sorted", manager.messages[0].message)

    def test_order_by_values_that_cannot_be_compared_keeps_the_rows(self):
        df_data = [{"field_a": "a", "field_b": 1}, {"field_a": "b", "field_b": "x"}]
        manager = self.ordered_manager("field_b", df_data)
        self.assertEqual([row["field_a"] for row in manager.get_table()], ["a", "b"])
        self.assertIn("Table could not be sorted", manager.messages[0].message)

    def test_order_on_a_table_without_rows(self):
        manager = self.ordered_manager("field_b", [])
        self.assertEqual(manager.get_table(), [])
        self.assertEqual(manager.messages, [])

    def test_order_by_an_unsortable_column_keeps_the_rows(self):
        manager = UnsortableFieldBDataFrameTableManager(
            self.ordered_manager("-field_b").session_data
        )
        self.assertEqual(
            [row["field_a"] for row in manager.get_table()], ["a", "b", "c"]
        )
        self.assertIsNone(manager.order_field)
        self.assertEqual(manager.messages, [])

    def test_source_session_data_has_no_filter(self):
        session_data = self.filtered_manager({}).session_data
        source_session_data = MockMontrekDataFrameTableManager.get_source_session_data(
            session_data
        )
        self.assertNotIn("filter", source_session_data)
        self.assertEqual(source_session_data["request_path"], "/table")
        self.assertIn("filter", session_data)

    def test_convert_nan_to_json(self):
        input_df = pd.DataFrame(
            {
                "field_b": ["a", "b", np.nan],
            }
        )
        manager = MockMontrekDataFrameTableManager(
            {
                "user_id": self.user.id,
                "host_url": "test_server",
                "df_data": input_df.to_dict(orient="records"),
            }
        )
        test_json = manager.to_json()
        test_output = [dd["field_b"] for dd in test_json]
        self.assertEqual(test_output[2], None)


class TestMontrekDataFrameTableManagerHooks(TestCase):
    def setUp(self):
        self.user = MontrekUserFactory()
        self.session_data = {
            "user_id": self.user.id,
            "host_url": "test_server",
            "request_path": "/table",
        }

    def test_rows_from_the_dataframe(self):
        manager = MockDataFrameHookTableManager(self.session_data)
        self.assertEqual(
            manager.get_table(),
            [
                {"field_a": "row 0", "field_b": 0},
                {"field_a": "row 1", "field_b": 1},
                {"field_a": "row 2", "field_b": 2},
            ],
        )
        self.assertEqual(list(manager.get_df()["Field_A"]), ["row 0", "row 1", "row 2"])

    def test_rows_from_get_rows(self):
        manager = MockRowsHookTableManager(self.session_data)
        self.assertEqual(
            manager.get_table(),
            [{"field_a": "a", "field_b": None}, {"field_a": "b", "field_b": 2}],
        )

    def test_filter_and_order_apply_to_the_built_rows(self):
        manager = MockDataFrameHookTableManager(
            self.session_data
            | {
                "filter": {
                    "/table": {
                        "field_b__gte": {"filter_value": "1", "filter_negate": False}
                    }
                },
                "order_field": "-field_b",
            }
        )
        self.assertEqual(
            [row["field_a"] for row in manager.get_table()], ["row 2", "row 1"]
        )
        self.assertEqual(manager.messages, [])

    def test_source_repository_gets_no_filter(self):
        filter_dict = {
            "/table": {"field_b__gte": {"filter_value": "1", "filter_negate": False}}
        }
        manager = MockDataFrameHookTableManager(
            self.session_data | {"filter": filter_dict}
        )
        self.assertNotIn("filter", manager.source_repository_session_data)
        self.assertEqual(
            manager.source_repository_session_data["request_path"], "/table"
        )
        # Other users of the repository, e.g. uploads, keep the filter
        self.assertEqual(manager.repository.session_data["filter"], filter_dict)

    def test_empty_table_keeps_the_columns_of_the_dataframe(self):
        manager = MockDataFrameHookTableManager(self.session_data)
        manager_empty = MockEmptyDataFrameHookTableManager(self.session_data)
        self.assertEqual(manager_empty.get_table(), [])
        self.assertEqual(
            list(manager_empty.get_df().columns), list(manager.get_df().columns)
        )
        self.assertEqual(
            manager_empty.download_or_mail_csv().getvalue(), b"Field_A,Field B\n"
        )

    def test_session_data_does_not_carry_the_rows(self):
        manager = MockDataFrameHookTableManager(self.session_data)
        self.assertNotIn("df_data", manager.session_data)

    def test_large_download_rebuilds_the_rows(self):
        manager = MockLargeDataFrameHookTableManager(self.session_data)
        response = manager.download_or_mail_csv()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(mail.outbox[0].subject.endswith(".csv is ready for download"))

    def test_without_rows_or_hook(self):
        with self.assertRaisesMessage(
            ValueError, "DataFrame data not set in session_data['df_data']."
        ):
            MockMontrekDataFrameTableManager(self.session_data)


@override_settings(NUMBER_FORMATTING=SystemFormatting.EN)
class TestMontrekTableManagerMarkdown(TestCase):
    def test_to_markdown(self):
        markdown = MockMontrekTableManager({"host_url": "https://host"}).to_markdown()
        self.assertEqual(
            markdown,
            "## Mock Table\n\n"
            "| Field A | Field B | Field C | Field D | Field E | Link Text |\n"
            "| --- | ---: | ---: | --- | ---: | --- |\n"
            "| a | 1 | 1.000 | 2024-07-13 00:00:00 | 1.00€ | [a](https://host/home) |\n"
            "| b | 2 | 2.000 | 2024-07-13 00:00:00 | 2.20€ | [b](https://host/home) |\n"
            "| c | 3 | 3.000 | 2024-07-13 00:00:00 | 3.00€ | [c](https://host/home) |\n",
        )

    def test_explicit_base_url(self):
        markdown = MockMontrekTableManager({"host_url": "https://host"}).to_markdown(
            base_url=""
        )
        self.assertIn("[a](/home)", markdown)

    def test_summary_row(self):
        class SummaryManager(MockMontrekTableManager):
            show_summary_row = True

        markdown = SummaryManager().to_markdown()
        self.assertTrue(
            markdown.endswith("| **Sum** | **6** | **6.000** |  | **6.20€** |  |\n")
        )

    def test_columns_of_the_export_manager(self):
        markdown = MockExportingMontrekTableManager().to_markdown()
        self.assertIn("| Field A | Field B |", markdown)

    def test_empty_table(self):
        markdown = MockEmptyMontrekTableManager().to_markdown()
        self.assertTrue(markdown.endswith("| --- | ---: | ---: | --- | ---: | --- |\n"))


@override_settings(NUMBER_FORMATTING=SystemFormatting.EN)
class TestMontrekDataFrameTableManagerMarkdown(TestCase):
    df_data = [
        {
            "field_a": "a",
            "helper": True,
            "field_b": 1000,
            "field_c": 1.5,
            "field_d": datetime.date(2024, 7, 13),
            "field_e": Decimal("2.25"),
        }
    ]

    def test_columns_of_the_data_frame(self):
        markdown = MockMontrekDataFrameTableManager(
            {"df_data": self.df_data}
        ).to_markdown(base_url="")
        self.assertIn(
            "| Field_A | Link Text | Field B | Field C | Field D | Field E |", markdown
        )

    def test_columns_follow_a_narrowed_output(self):
        class NarrowedManager(MockMontrekDataFrameTableManager):
            def get_output_columns(self) -> list[str]:
                return ["field_a", "field_e", "field_b"]

        markdown = NarrowedManager({"df_data": self.df_data}).to_markdown(base_url="")
        self.assertEqual(
            markdown.splitlines()[:3],
            [
                "| Field_A | Link Text | Field E | Field B |",
                "| --- | --- | ---: | ---: |",
                "| a | [a](/home) | 2.25€ | 1,000 |",
            ],
        )


class TestMontrekTableManagerPagination(TestCase):
    def setUp(self):
        self.user = MontrekUserFactory()
        self.hub_ids = {
            TestMontrekSatelliteFactory(
                test_name=f"row {i}", test_value="same"
            ).hub_entity_id
            for i in range(23)
        }

    def _hub_ids_of_all_pages(self, session_data: dict) -> list[int]:
        hub_ids = []
        for page in range(1, 4):
            manager = MockHubTableManager(
                {"user_id": self.user.id, "page": [page], **session_data}
            )
            hub_ids += [row.hub_id for row in manager.get_table()]
        return hub_ids

    def test_pages_of_unordered_table_show_every_row_once(self):
        hub_ids = self._hub_ids_of_all_pages({})
        self.assertEqual(len(hub_ids), 23)
        self.assertEqual(set(hub_ids), self.hub_ids)

    def test_pages_ordered_by_equal_values_show_every_row_once(self):
        hub_ids = self._hub_ids_of_all_pages({"order_field": "test_value"})
        self.assertEqual(len(hub_ids), 23)
        self.assertEqual(set(hub_ids), self.hub_ids)

    def test_full_table_unordered_is_ordered_by_pk(self):
        manager = MockHubTableManager({"user_id": self.user.id})
        self.assertEqual(manager.get_full_table().query.order_by, ("pk",))

    def test_full_table_sorted_gets_pk_as_tiebreaker(self):
        manager = MockHubTableManager(
            {"user_id": self.user.id, "order_field": "test_value"}
        )
        self.assertEqual(manager.get_full_table().query.order_by, ("test_value", "pk"))

    def test_full_table_unsortable_order_falls_back_to_pk(self):
        manager = MockHubTableManager(
            {"user_id": self.user.id, "order_field": "no_such_field"}
        )
        self.assertEqual(manager.get_full_table().query.order_by, ("pk",))

    def test_meta_ordering_gets_pk_as_tiebreaker(self):
        manager = MockHubTableManager({"user_id": self.user.id})
        queryset = manager._order_uniquely(Permission.objects.all())
        self.assertEqual(
            queryset.query.order_by,
            (*Permission._meta.ordering, "pk"),
        )

    def test_cleared_order_does_not_bring_back_meta_ordering(self):
        manager = MockHubTableManager({"user_id": self.user.id})
        queryset = manager._order_uniquely(Permission.objects.order_by())
        self.assertEqual(queryset.query.order_by, ("pk",))

    def test_large_full_table_unordered_stays_unordered(self):
        manager = MockLargeHubTableManager({"user_id": self.user.id})
        self.assertEqual(manager.get_full_table().query.order_by, ())

    def test_large_full_table_sorted_gets_pk_as_tiebreaker(self):
        manager = MockLargeHubTableManager(
            {"user_id": self.user.id, "order_field": "test_value"}
        )
        self.assertEqual(manager.get_full_table().query.order_by, ("test_value", "pk"))


class TestHiddenFilterForm(TestCase):
    """A table without a filter form ignores the filter stored for its path:
    the user could neither see nor remove it."""

    def setUp(self):
        self.user = MontrekUserFactory()
        for name in ("keep", "drop"):
            TestMontrekSatelliteFactory(test_name=name)
        self.session_data = {
            "user_id": self.user.id,
            "request_path": "/table",
            "filter": {
                "/table": {
                    "test_name__exact": {"filter_value": "keep", "filter_negate": False}
                }
            },
        }

    def test_filter_form_is_shown_by_default(self):
        self.assertTrue(MockHubTableManager.show_filter_form)

    def test_stored_filter_narrows_a_table_with_filter_form(self):
        manager = MockHubTableManager(self.session_data)
        self.assertEqual([row.test_name for row in manager.get_table()], ["keep"])

    def test_stored_filter_is_ignored_without_filter_form(self):
        manager = MockHiddenFilterFormHubTableManager(self.session_data)
        self.assertEqual(
            sorted(row.test_name for row in manager.get_table()), ["drop", "keep"]
        )


class TestDataTableDisplay(TestCase):
    def setUp(self):
        self.user = MontrekUserFactory()

    def soup(self, manager) -> BeautifulSoup:
        return BeautifulSoup(manager.to_html(), "html.parser")

    def manager(self, **session_data) -> MockDataTableManager:
        return MockDataTableManager({"user_id": self.user.id, **session_data})

    def test_table_is_marked_for_datatables(self):
        tables = self.soup(self.manager()).find_all("table")
        self.assertEqual(len(tables), 1)
        self.assertIn("montrek-datatable", tables[0]["class"])

    def test_all_rows_are_rendered_not_only_one_page(self):
        body_rows = self.soup(self.manager()).select("tbody tr")
        self.assertEqual(len(body_rows), 12)

    def cells_of_row(self, soup: BeautifulSoup, index: int) -> list:
        return soup.select("tbody tr")[index].find_all("td")

    def test_cells_carry_the_raw_value_for_sorting_and_searching(self):
        cells = self.cells_of_row(self.soup(self.manager()), 3)
        # Field A to Field E: the raw values, not the formatted ones
        expected = ["row 03", "3", "1.5", "2024-07-13", "3.0"]
        self.assertEqual([cell["data-order"] for cell in cells[:5]], expected)
        self.assertEqual([cell["data-search"] for cell in cells[:5]], expected)

    def test_cells_keep_the_formatting_of_the_montrek_table(self):
        datatable_cells = self.cells_of_row(self.soup(self.manager()), 3)
        with patch.object(MockDataTableManager, "table_display", TableDisplay.MONTREK):
            montrek_cells = self.cells_of_row(self.soup(self.manager()), 3)
        for datatable_cell, montrek_cell in zip(
            datatable_cells, montrek_cells, strict=True
        ):
            for attribute in ("class", "style", "data-bs-title"):
                self.assertEqual(
                    datatable_cell.get(attribute), montrek_cell.get(attribute)
                )
            self.assertEqual(
                datatable_cell.decode_contents(), montrek_cell.decode_contents()
            )

    def test_link_cells_sort_and_search_by_their_text(self):
        link_text_cell = self.cells_of_row(self.soup(self.manager()), 3)[6]
        self.assertEqual(link_text_cell["data-order"], "row 03")
        self.assertEqual(link_text_cell["data-search"], "row 03")

    def test_quotes_in_values_stay_inside_the_attribute(self):
        manager = MockQuoteDataTableManager({"user_id": self.user.id})
        cell = self.cells_of_row(self.soup(manager), 0)[0]
        self.assertEqual(cell["data-order"], 'a" onclick="x')
        self.assertNotIn("onclick", cell.attrs)
        link_text_cell = self.cells_of_row(self.soup(manager), 0)[6]
        self.assertEqual(link_text_cell["data-search"], 'a" onclick="x')

    def table(self, manager) -> Tag:
        return cast(Tag, self.soup(manager).find("table"))

    def test_single_row_carries_the_raw_values(self):
        manager = self.manager()
        row = list(manager.get_full_table())[3]
        soup = BeautifulSoup(manager.render_single_row(row), "html.parser")
        self.assertEqual(soup.find_all("td")[2]["data-order"], "1.5")

    def test_header_text_is_the_column_name_alone(self):
        # DataTables labels the sort control of a column with this text
        headers = self.soup(self.manager()).select("thead th")
        self.assertEqual(headers[0].get_text(), "Field A")
        self.assertEqual(headers[1].get_text(), "Field B")

    def test_header_has_no_order_buttons(self):
        self.assertEqual(self.soup(self.manager()).select("thead button"), [])

    def column_defs(self, manager) -> list[dict]:
        return json.loads(str(self.table(manager)["data-column-defs"]))

    def test_table_carries_the_search_placeholders_of_its_column_types(self):
        placeholders = json.loads(
            str(self.table(self.manager())["data-search-placeholders"])
        )
        self.assertEqual(
            placeholders, {"number": "e.g. 1234.5", "date": "e.g. 2024-07-13"}
        )

    def test_headers_carry_no_options_of_their_column(self):
        headers = self.soup(self.manager()).select("thead th")
        for header in headers:
            self.assertNotIn("data-orderable", header.attrs)
            self.assertNotIn("data-filterable", header.attrs)

    def test_unsortable_columns_cannot_be_ordered(self):
        manager = MockUnsortableColumnDataTableManager({"user_id": self.user.id})
        defs = self.column_defs(manager)
        self.assertEqual([d["targets"] for d in defs], [0, 1])
        self.assertIn("order", defs[0]["columnControl"])
        self.assertNotIn("order", defs[1]["columnControl"])

    def test_starts_unordered_without_order_field(self):
        self.assertEqual(self.table(self.manager())["data-order"], "[]")

    def test_starts_ordered_by_the_order_field(self):
        manager = self.manager(order_field="-field_b")
        self.assertEqual(self.table(manager)["data-order"], '[[1, "desc"]]')
        manager = self.manager(order_field="field_c")
        self.assertEqual(self.table(manager)["data-order"], '[[2, "asc"]]')

    def test_page_length_is_the_tables_paginate_by(self):
        manager = self.manager(current_paginate_by=25)
        self.assertEqual(self.table(manager)["data-page-length"], "25")

    def test_summary_row_is_the_footer_over_all_rows(self):
        manager = MockSummaryRowDataTableManager({"user_id": self.user.id})
        footer = self.soup(manager).select("tfoot tr")
        self.assertEqual(len(footer), 1)
        field_b_sum = footer[0].find_all("td")[1].get_text(strip=True)
        self.assertEqual(field_b_sum, "66")

    def test_table_without_summary_row_has_no_footer(self):
        self.assertIsNone(self.soup(self.manager()).find("tfoot"))

    def test_icon_link_column_has_no_column_filter(self):
        defs = self.column_defs(self.manager())
        # Field A to Field E, the icon link, the link text
        has_menu = [
            any(isinstance(entry, list) for entry in d["columnControl"]) for d in defs
        ]
        self.assertEqual(has_menu, [True] * 5 + [False, True])

    def test_cells_carry_their_text_for_the_column_filter(self):
        cells = self.cells_of_row(self.soup(self.manager()), 3)
        self.assertEqual(cells[0]["data-cc-label"], "row 03")
        self.assertEqual(cells[4]["data-cc-label"], "3.00€")
        self.assertEqual(cells[6]["data-cc-label"], "row 03")

    def test_table_carries_the_captions_of_datatables(self):
        language = json.loads(self.table(self.manager())["data-language"])
        self.assertEqual(language["search"], "Search:")
        self.assertNotIn("montrek", language)

    def test_reset_button_is_there_hidden_with_its_caption(self):
        button = self.soup(self.manager()).select_one("button.mt-datatable-reset")
        self.assertIsNotNone(button)
        self.assertEqual(button.get_text(strip=True), "Reset filters")
        self.assertIn("d-none", button["class"])
        self.assertEqual(button["type"], "button")

    def test_summary_row_has_a_hidden_note_in_its_first_cell_only(self):
        manager = MockSummaryRowDataTableManager({"user_id": self.user.id})
        cells = self.soup(manager).select("tfoot tr td")
        notes = [cell.select(".mt-summary-all-rows") for cell in cells]
        self.assertEqual(len(notes[0]), 1)
        self.assertEqual(notes[0][0].get_text(strip=True), "(all rows)")
        self.assertIn("d-none", notes[0][0]["class"])
        self.assertTrue(all(note == [] for note in notes[1:]))

    def test_body_cells_have_no_summary_note(self):
        manager = MockSummaryRowDataTableManager({"user_id": self.user.id})
        self.assertEqual(self.soup(manager).select("tbody .mt-summary-all-rows"), [])


class TestDataTableFallback(TestCase):
    """Tables too large for the browser show as the montrek table."""

    def setUp(self):
        self.user = MontrekUserFactory()

    def assert_falls_back(self, manager) -> None:
        soup = BeautifulSoup(manager.to_html(), "html.parser")
        table = cast(Tag, soup.find("table"))
        self.assertNotIn("montrek-datatable", table["class"])
        self.assertEqual(len(soup.select("tbody tr")), 10)
        self.assertEqual(len(manager.messages), 1)
        self.assertIsInstance(manager.messages[0], MontrekMessageWarning)

    def test_table_with_more_rows_than_the_limit_falls_back(self):
        manager = MockSmallLimitDataTableManager({"user_id": self.user.id})
        self.assert_falls_back(manager)
        self.assertIn("11", manager.messages[0].message)

    def test_large_table_falls_back(self):
        manager = MockLargeDataTableManager({"user_id": self.user.id})
        self.assert_falls_back(manager)
        # A large table may have fewer rows than the limit
        self.assertNotIn("5000", manager.messages[0].message)
        self.assertIn("too large", manager.messages[0].message)

    def test_rows_are_read_once_without_counting_them(self):
        for i in range(3):
            TestMontrekSatelliteFactory(test_name=f"row {i}")
        manager = MockHubDataTableManager({"user_id": self.user.id})
        with CaptureQueriesContext(connection) as queries:
            html = manager.to_html()
        self.assertIn("montrek-datatable", html)
        self.assertFalse(
            [query for query in queries if "COUNT(" in query["sql"].upper()]
        )

    def test_table_within_the_limit_shows_as_datatable(self):
        manager = MockDataTableManager({"user_id": self.user.id})
        manager.datatable_max_rows = 12
        self.assertIn("montrek-datatable", manager.to_html())
        self.assertEqual(manager.messages, [])
