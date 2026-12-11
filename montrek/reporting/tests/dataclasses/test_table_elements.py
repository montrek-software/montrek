import dataclasses
import datetime
from dataclasses import dataclass
from decimal import Decimal
from functools import wraps
from types import SimpleNamespace
from typing import Any, Protocol
from unittest import mock
from urllib.parse import parse_qs, urlparse
from montrek.utils import SystemFormatting

import reporting.dataclasses.table_elements as te
from baseclasses.tests.factories.baseclass_factories import TestMontrekSatelliteFactory
from django.db import models
from django.test import TestCase, override_settings
from encrypted_fields import EncryptedCharField, EncryptedTextField
from reporting.core.reporting_colors import ReportingColors


class MockTableElement(te.AttrTableElement):
    def __init__(self, attr: str) -> None:
        self.attr = attr

    def format(self, value: str) -> str:
        return value


class MockTableElementCustomHoverText(te.StringTableElement):
    def get_hover_text(self, obj: Any, _val: Any) -> str | None:
        return f"Hover from field {obj[str(self.hover_text)]}"


class MockActiveLinkTableElement(te.LinkTextTableElement):
    def is_active(self, value: Any, obj: Any) -> bool:
        if value == "is_active":
            return True
        if value == "is_not_active":
            return False
        return obj["is_active"]


class HasAssertEqual(Protocol):
    def assertEqual(self, first, second, msg=None): ...
    def subTest(self, msg="", **params) -> Any: ...


class TableElementTestingToolMixin(HasAssertEqual):
    def table_element_test_assertions_from_value(
        self,
        table_element: te.AttrTableElement,
        value: Any,
        expected_format: str,
        expected_format_latex: str,
        expected_style_attrs: te.StyleAttrsType | None = None,
        expected_td_classes: te.TdClassesType | None = None,
        expected_hover_text: str | None = None,
        expected_none_hover_text: str | None = None,
    ):
        if expected_style_attrs is None:
            expected_style_attrs = {}
        if expected_td_classes is None:
            expected_td_classes = ["text-start"]
        test_obj = {table_element.attr: value}
        self.table_element_test_assertions_from_object(
            table_element,
            test_obj,
            expected_format,
            expected_format_latex,
            expected_style_attrs,
            expected_td_classes,
            expected_hover_text,
        )
        with self.subTest("Test None Representation"):
            if value is not None:
                if expected_none_hover_text is None:
                    expected_none_hover_text = expected_hover_text
                self.table_element_test_assertions_from_value(
                    table_element=table_element,
                    value=None,
                    expected_format="-",
                    expected_format_latex=" \\color{textfaint} -- &",
                    expected_td_classes=["text-center"],
                    expected_hover_text=expected_none_hover_text,
                )

    def table_element_test_assertions_from_object(
        self,
        table_element: te.TableElement,
        test_obj: Any,
        expected_format: str,
        expected_format_latex: str,
        expected_style_attrs: te.StyleAttrsType | None = None,
        expected_td_classes: te.TdClassesType | None = None,
        expected_hover_text: str | None = None,
    ):
        if expected_style_attrs is None:
            expected_style_attrs = {}
        if expected_td_classes is None:
            expected_td_classes = ["text-start"]
        with self.subTest("Test HTML Representation"):
            self.assert_display_field_properties(
                table_element,
                test_obj,
                expected_format,
                expected_style_attrs,
                expected_td_classes,
                expected_hover_text,
            )

        with self.subTest("Test Latex Representation"):
            self.assertEqual(
                table_element.get_attribute(test_obj, "latex"), expected_format_latex
            )

    def assert_display_field_properties(
        self,
        table_element: te.TableElement,
        obj: Any,
        expected_format: str,
        expected_style_attrs: te.StyleAttrsType | None = None,
        expected_td_classes: te.TdClassesType | None = None,
        expected_hover_text: str | None = None,
    ):
        if expected_style_attrs is None:
            expected_style_attrs = {}
        if expected_td_classes is None:
            expected_td_classes = ["text-start"]
        test_display_field = table_element.get_display_field(obj)
        self.assertEqual(test_display_field.name, table_element.name)
        self.assertEqual(
            test_display_field.display_value.replace("\n", "").lstrip(),
            expected_format.replace("\n", "").lstrip(),
        )
        self.assertEqual(test_display_field.hover_text, expected_hover_text)
        self.assertEqual(
            test_display_field.td_classes_str, " ".join(expected_td_classes)
        )
        if len(expected_style_attrs) > 0:
            self.assertEqual(
                test_display_field.style_attrs_str,
                "; ".join(f"{k}: {v}" for k, v in expected_style_attrs.items()) + ";",
            )
        else:
            self.assertEqual(test_display_field.style_attrs_str, "")


class TestTableElements(TestCase, TableElementTestingToolMixin):
    def test_th_classes_str_follows_td_classes_by_default(self):
        self.assertEqual(
            te.StringTableElement(name="test", attr="a").th_classes_str, "text-start"
        )
        self.assertEqual(
            te.BooleanTableElement(name="test", attr="a").th_classes_str, "text-center"
        )

    def test_th_classes_str_right_aligns_number_headers(self):
        for element_class in (
            te.NumberTableElement,
            te.FloatTableElement,
            te.IntTableElement,
            te.PercentTableElement,
            te.EuroTableElement,
        ):
            self.assertEqual(
                element_class(name="test", attr="a").th_classes_str,
                "text-end",
                msg=element_class.__name__,
            )

    def test_columns_are_sortable_by_default(self):
        self.assertTrue(te.StringTableElement(name="test", attr="a").sortable)
        self.assertFalse(
            te.StringTableElement(name="test", attr="a", sortable=False).sortable
        )

    def test_sortable_is_keyword_only(self):
        """A positional field would shift the positional arguments of every
        table element subclass."""
        sortable_field = next(
            field
            for field in dataclasses.fields(te.TableElement)
            if field.name == "sortable"
        )
        self.assertTrue(sortable_field.kw_only)

    def test_th_classes_str_centers_progress_bar_header(self):
        self.assertEqual(
            te.ProgressBarTableElement(name="test", attr="a").th_classes_str,
            "text-center",
        )

    def test_string_table_elements(self):
        test_element = te.StringTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="test",
            expected_format="test",
            expected_format_latex=" \\color{textdark} test &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1234,
            expected_format="1234",
            expected_format_latex=" \\color{textdark} 1234 &",
        )

    def test_string_table_elements_with_hover_text(self):
        test_element = te.StringTableElement(
            name="test", attr="test_value", hover_text="Hallo"
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="test",
            expected_format="test",
            expected_format_latex=" \\color{textdark} test &",
            expected_hover_text="Hallo",
        )

    def test_string_table_elements_with_custom_hover_text(self):
        test_element = MockTableElementCustomHoverText(
            name="test", attr="test_value", hover_text="field2"
        )
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj={"test_value": "test", "field2": "Hallo"},
            expected_format="test",
            expected_format_latex=" \\color{textdark} test &",
            expected_hover_text="Hover from field Hallo",
        )

    def test_text_table_element(self):
        test_element = te.TextTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="test",
            expected_format="test",
            expected_format_latex=" \\color{textdark} test &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1234,
            expected_format="1234",
            expected_format_latex=" \\color{textdark} 1234 &",
        )

    def test_secure_table_element(self):
        test_element = te.TextTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="<script>Malicious Hack</script><button>Here</button>",
            expected_format="&lt;script&gt;Malicious Hack&lt;/script&gt;&lt;button&gt;Here&lt;/button&gt;",  # Escaped version must appear
            expected_format_latex=" \\color{textdark} $<$script$>$Malicious Hack$<$/script$>$$<$button$>$Here$<$/button$>$ &",
        )

    def test_list_table_element(self):
        # Default behaviour parses the attribute value as JSON.
        test_element = te.ListTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value='["test1", "test2"]',
            expected_format="test1<br>    test2",
            expected_format_latex=' \\color{textdark} ["test1", "test2"] &',
        )

        # A custom out_separator is respected in JSON mode too.
        test_element = te.ListTableElement(
            name="test", attr="test_value", out_separator="|"
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value='["test1,2", "test2", "test4"]',
            expected_format="test1,2|    test2|    test4",
            expected_format_latex=' \\color{textdark} ["test1,2", "test2", "test4"] &',
        )

        # Non-string JSON entries are stringified.
        test_element = te.ListTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="[1, 2, 3]",
            expected_format="1<br>    2<br>    3",
            expected_format_latex=" \\color{textdark} [1, 2, 3] &",
        )

        # A value that is already a Python list (e.g. pre-parsed JSON) is accepted directly.
        test_element = te.ListTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=["test1", "test2"],
            expected_format="test1<br>    test2",
            expected_format_latex=" \\color{textdark} ['test1', 'test2'] &",
        )

    def test_list_table_element_legacy_separator_mode(self):
        # The legacy comma-separated behaviour is still available via parse_as_json=False.
        test_element = te.ListTableElement(
            name="test", attr="test_value", parse_as_json=False
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="test1,test2",
            expected_format="test1<br>    test2",
            expected_format_latex=" \\color{textdark} test1,test2 &",
        )

        test_element = te.ListTableElement(
            name="test",
            attr="test_value",
            in_separator=";",
            out_separator="|",
            parse_as_json=False,
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="test1,2;test2;test4",
            expected_format="test1,2|    test2|    test4",
            expected_format_latex=" \\color{textdark} test1,2;test2;test4 &",
        )

    def test_float_table_elements(self):
        test_element = te.FloatTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1234.5678,
            expected_format="1,234.568",
            expected_format_latex="\\color{textdark} 1,234.568 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=Decimal(1234.5678),
            expected_format="1,234.568",
            expected_format_latex="\\color{textdark} 1,234.568 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1234,
            expected_format="1,234.000",
            expected_format_latex="\\color{textdark} 1,234.000 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=-1234,
            expected_format="-1,234.000",
            expected_format_latex="\\color{red} -1,234.000 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={"color": "#BE0D3E"},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="bla",
            expected_format="bla",
            expected_format_latex="bla &",
            expected_td_classes=["text-start"],
        )

    def test_int_table_elements(self):
        test_element = te.IntTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1234.5678,
            expected_format="1,234",
            expected_format_latex="\\color{textdark} 1,234 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.assertEqual(test_element.get_value({"test_value": 1234.56}), 1234)
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=Decimal(1234.5678),
            expected_format="1,234",
            expected_format_latex="\\color{textdark} 1,234 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1234,
            expected_format="1,234",
            expected_format_latex="\\color{textdark} 1,234 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="1234",
            expected_format="1,234",
            expected_format_latex="\\color{textdark} 1,234 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=-1234,
            expected_format="-1,234",
            expected_format_latex="\\color{red} -1,234 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={"color": "#BE0D3E"},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="bla",
            expected_format="bla",
            expected_format_latex="bla &",
            expected_td_classes=["text-start"],
        )

    def test_int_table_element_without_thousands_separator(self):
        """A year must read 2024, not 2,024."""
        test_element = te.IntTableElement(name="test", attr="test_value", thousands="")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=2024,
            expected_format="2024",
            expected_format_latex="\\color{textdark} 2024 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=-1234567,
            expected_format="-1234567",
            expected_format_latex="\\color{red} -1234567 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={"color": "#BE0D3E"},
        )

    def test_int_table_element_with_underscore_thousands_separator(self):
        test_element = te.IntTableElement(name="test", attr="test_value", thousands="_")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1234567,
            expected_format="1_234_567",
            expected_format_latex="\\color{textdark} 1_234_567 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )

    def test_float_table_element_without_thousands_separator(self):
        test_element = te.FloatTableElement(
            name="test", attr="test_value", thousands=""
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1234.5678,
            expected_format="1234.568",
            expected_format_latex="\\color{textdark} 1234.568 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )

    def test_euro_table_element_without_thousands_separator(self):
        test_element = te.EuroTableElement(name="test", attr="test_value", thousands="")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1234.5678,
            expected_format="1234.57€",
            expected_format_latex="\\color{textdark} 1234.57€ &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )

    def test_percent_table_element_groups_thousands_by_default(self):
        """The HTML groups a percentage of 1000 or more, so the Excel format
        has to as well."""
        test_element = te.PercentTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=12.345,
            expected_format="1,234.50%",
            expected_format_latex="\\color{textdark} 1,234.50\\% &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.assertEqual(test_element.excel_format_str, "#,##0.00%")

    def test_percent_table_element_without_thousands_separator(self):
        test_element = te.PercentTableElement(
            name="test", attr="test_value", thousands=""
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=12.345,
            expected_format="1234.50%",
            expected_format_latex="\\color{textdark} 1234.50\\% &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )

    @override_settings(NUMBER_FORMATTING=SystemFormatting.DE)
    def test_int_table_element_without_thousands_separator_de(self):
        """Without grouping there is no separator for the German localisation
        to swap, so a year reads the same in both formats."""
        test_element = te.IntTableElement(name="test", attr="test_value", thousands="")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=2024,
            expected_format="2024",
            expected_format_latex="\\color{textdark} 2024 &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )

    def test_thousands_separator_is_keyword_only(self):
        """A positional field would shift the positional arguments of every
        number table element subclass."""
        thousands_field = next(
            field
            for field in dataclasses.fields(te.IntTableElement)
            if field.name == "thousands"
        )

        self.assertTrue(thousands_field.kw_only)

    def test_number_excel_format_follows_the_thousands_separator(self):
        cases = [
            (te.IntTableElement(name="t", attr="a"), "#,##0"),
            (te.IntTableElement(name="t", attr="a", thousands=""), "0"),
            (te.IntTableElement(name="t", attr="a", thousands="_"), "#,##0"),
            (te.FloatTableElement(name="t", attr="a"), "#,##0.000"),
            (te.FloatTableElement(name="t", attr="a", thousands=""), "0.000"),
            (te.EuroTableElement(name="t", attr="a"), "#,##0.00"),
            (te.EuroTableElement(name="t", attr="a", thousands=""), "0.00"),
            (te.PercentTableElement(name="t", attr="a"), "#,##0.00%"),
            (te.PercentTableElement(name="t", attr="a", thousands=""), "0.00%"),
            (te.PercentTableElement(name="t", attr="a", thousands="_"), "#,##0.00%"),
        ]
        for table_element, expected_format in cases:
            with self.subTest(
                element=type(table_element).__name__,
                thousands=table_element.thousands,
            ):
                self.assertEqual(table_element.excel_format_str, expected_format)

    def test_euro_table_elements(self):
        test_element = te.EuroTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1234.5678,
            expected_format="1,234.57€",
            expected_format_latex="\\color{textdark} 1,234.57€ &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1234,
            expected_format="1,234.00€",
            expected_format_latex="\\color{textdark} 1,234.00€ &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=-1234,
            expected_format="-1,234.00€",
            expected_format_latex="\\color{red} -1,234.00€ &",
            expected_td_classes=["text-end"],
            expected_style_attrs={"color": "#BE0D3E"},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="bla",
            expected_format="bla€",
            expected_format_latex="bla€ &",
            expected_td_classes=["text-start"],
        )

    def test_dollar_table_elements(self):
        test_element = te.DollarTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1234.5678,
            expected_format="1,234.57$",
            expected_format_latex="\\color{textdark} 1,234.57\\$ &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1234,
            expected_format="1,234.00$",
            expected_format_latex="\\color{textdark} 1,234.00\\$ &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=-1234,
            expected_format="-1,234.00$",
            expected_format_latex="\\color{red} -1,234.00\\$ &",
            expected_td_classes=["text-end"],
            expected_style_attrs={"color": "#BE0D3E"},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="bla",
            expected_format="bla$",
            expected_format_latex="bla\\$ &",
            expected_td_classes=["text-start"],
        )

    def test_percent_table_elements(self):
        test_element = te.PercentTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=0.2512,
            expected_format="25.12%",
            expected_format_latex="\\color{textdark} 25.12\\% &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=1.234,
            expected_format="123.40%",
            expected_format_latex="\\color{textdark} 123.40\\% &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=-1.234,
            expected_format="-123.40%",
            expected_format_latex="\\color{red} -123.40\\% &",
            expected_td_classes=["text-end"],
            expected_style_attrs={"color": "#BE0D3E"},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="bla",
            expected_format="bla",
            expected_format_latex="bla &",
            expected_td_classes=["text-start"],
        )

    def test_euro_get_value_len(self):
        element = te.EuroTableElement(name="test", attr="test_value")
        # Large value: formatted "1,292,100.00€" = 13 chars
        self.assertEqual(element.get_value_len({"test_value": 1292100.0}), 13)
        # Small value: formatted "1,234.57€" = 9 chars
        self.assertEqual(element.get_value_len({"test_value": 1234.57}), 9)
        # Non-numeric falls back to str() length
        self.assertEqual(element.get_value_len({"test_value": "bla"}), 3)

    def test_percent_get_value_len(self):
        element = te.PercentTableElement(name="test", attr="test_value")
        # 100% edge case: formatted "100.00%" = 7 chars (previously returned 3 from str(1.0))
        self.assertEqual(element.get_value_len({"test_value": 1.0}), 7)
        # Typical value: formatted "40.22%" = 6 chars
        self.assertEqual(element.get_value_len({"test_value": 0.4022}), 6)
        # Non-numeric falls back to str() length
        self.assertEqual(element.get_value_len({"test_value": "bla"}), 3)

    def test_date_table_elements(self):
        test_element = te.DateTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="2021-01-01",
            expected_format="2021-01-01",
            expected_format_latex=" \\color{textdark} 2021-01-01 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="01.01.2021",
            expected_format="2021-01-01",
            expected_format_latex=" \\color{textdark} 2021-01-01 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=datetime.date(2021, 1, 1),
            expected_format="2021-01-01",
            expected_format_latex=" \\color{textdark} 2021-01-01 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=datetime.datetime(2021, 1, 1, 12, 48),
            expected_format="2021-01-01",
            expected_format_latex=" \\color{textdark} 2021-01-01 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="bla",
            expected_format="bla",
            expected_format_latex=" \\color{textdark} bla &",
            expected_td_classes=["text-start"],
        )

    @override_settings(NUMBER_FORMATTING=SystemFormatting.DE)
    def test_date_de_table_elements(self):
        test_element = te.DateTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="2021-01-01",
            expected_format="01.01.2021",
            expected_format_latex=" \\color{textdark} 01.01.2021 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="01.01.2021",
            expected_format="01.01.2021",
            expected_format_latex=" \\color{textdark} 01.01.2021 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=datetime.date(2021, 1, 1),
            expected_format="01.01.2021",
            expected_format_latex=" \\color{textdark} 01.01.2021 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=datetime.datetime(2021, 1, 1, 12, 48),
            expected_format="01.01.2021",
            expected_format_latex=" \\color{textdark} 01.01.2021 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="bla",
            expected_format="bla",
            expected_format_latex=" \\color{textdark} bla &",
            expected_td_classes=["text-start"],
        )

    def test_date_german_table_elements(self):
        test_element = te.DateGermanTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="2021-01-01",
            expected_format="01.01.2021",
            expected_format_latex=" \\color{textdark} 01.01.2021 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="01.01.2021",
            expected_format="01.01.2021",
            expected_format_latex=" \\color{textdark} 01.01.2021 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=datetime.date(2021, 1, 1),
            expected_format="01.01.2021",
            expected_format_latex=" \\color{textdark} 01.01.2021 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=datetime.datetime(2021, 1, 1, 12, 48),
            expected_format="01.01.2021",
            expected_format_latex=" \\color{textdark} 01.01.2021 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="bla",
            expected_format="bla",
            expected_format_latex=" \\color{textdark} bla &",
            expected_td_classes=["text-start"],
        )

    def test_date_time_table_elements(self):
        test_element = te.DateTimeTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="2021-01-01",
            expected_format="2021-01-01 00:00:00",
            expected_format_latex=" \\color{textdark} 2021-01-01 00:00:00 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="01.01.2021",
            expected_format="2021-01-01 00:00:00",
            expected_format_latex=" \\color{textdark} 2021-01-01 00:00:00 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=datetime.date(2021, 1, 1),
            expected_format="2021-01-01 00:00:00",
            expected_format_latex=" \\color{textdark} 2021-01-01 00:00:00 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=datetime.datetime(2021, 1, 1, 12, 48),
            expected_format="2021-01-01 12:48:00",
            expected_format_latex=" \\color{textdark} 2021-01-01 12:48:00 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="bla",
            expected_format="bla",
            expected_format_latex=" \\color{textdark} bla &",
            expected_td_classes=["text-start"],
        )

    @override_settings(
        NUMBER_FORMATTING=SystemFormatting.DE,
    )
    def test_date_time_de_table_elements(self):
        test_element = te.DateTimeTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="2021-01-01",
            expected_format="01.01.2021 00:00:00",
            expected_format_latex=" \\color{textdark} 01.01.2021 00:00:00 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="01.01.2021",
            expected_format="01.01.2021 00:00:00",
            expected_format_latex=" \\color{textdark} 01.01.2021 00:00:00 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=datetime.date(2021, 1, 1),
            expected_format="01.01.2021 00:00:00",
            expected_format_latex=" \\color{textdark} 01.01.2021 00:00:00 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=datetime.datetime(2021, 1, 1, 12, 48),
            expected_format="01.01.2021 12:48:00",
            expected_format_latex=" \\color{textdark} 01.01.2021 12:48:00 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="bla",
            expected_format="bla",
            expected_format_latex=" \\color{textdark} bla &",
            expected_td_classes=["text-start"],
        )

    def test_date_year_table_elements(self):
        test_element = te.DateYearTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="2021-01-01",
            expected_format="2021",
            expected_format_latex=" \\color{textdark} 2021 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="01.01.2021",
            expected_format="2021",
            expected_format_latex=" \\color{textdark} 2021 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=datetime.date(2021, 1, 1),
            expected_format="2021",
            expected_format_latex=" \\color{textdark} 2021 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=datetime.datetime(2021, 1, 1, 12, 48),
            expected_format="2021",
            expected_format_latex=" \\color{textdark} 2021 &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="bla",
            expected_format="bla",
            expected_format_latex=" \\color{textdark} bla &",
            expected_td_classes=["text-start"],
        )

    def test_bool_table_elements(self):
        test_element = te.BooleanTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=True,
            expected_format='    <span class="bi bi-check-circle-fill text-success"></span>',
            expected_format_latex="\\twemoji{white_check_mark} &",
            expected_td_classes=["text-center"],
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value=False,
            expected_format='    <span class="bi bi-x-circle-fill text-danger"></span>',
            expected_format_latex="\\twemoji{cross mark} &",
            expected_td_classes=["text-center"],
        )

    def test_wrap_text_in_string_table_element(self):
        test_obj = TestMontrekSatelliteFactory.create(test_text="Test Name" * 20)
        table_element = te.StringTableElement(
            name="name",
            attr="test_text",
        )
        value = table_element.get_display_field(test_obj).display_value
        self.assertIn("<br>", value)

    def test_wrap_text_in_string_table_element__none(self):
        test_obj = TestMontrekSatelliteFactory.create()
        table_element = te.StringTableElement(
            name="name",
            attr="test_value",
        )
        value = table_element.get_value(test_obj)
        self.assertEqual("", value)

    def test_not_implemented_table_elements(self):
        test_element = te.TableElement(name="test")
        with self.assertRaises(NotImplementedError):
            test_element.format("bla")

    def test_get_value_color(self):
        self.assertEqual(te._get_value_color(1), ReportingColors.DARK_BLUE)
        self.assertEqual(te._get_value_color(0), ReportingColors.DARK_BLUE)
        self.assertEqual(te._get_value_color(-2), ReportingColors.RED)

    def test_alert_table_element(self):
        test_element = te.AlertTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="ok",
            expected_format="<b>ok</b>",
            expected_format_latex=" \\color{textdark} ok &",
            expected_td_classes=["text-center"],
            expected_style_attrs={"color": "#388E3C"},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="warning",
            expected_format="<b>warning</b>",
            expected_format_latex=" \\color{textdark} warning &",
            expected_td_classes=["text-center"],
            expected_style_attrs={"color": "#FDD835"},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="error",
            expected_format="<b>error</b>",
            expected_format_latex=" \\color{textdark} error &",
            expected_td_classes=["text-center"],
            expected_style_attrs={"color": "#BE0D3E"},
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="bla",
            expected_format="<b>bla</b>",
            expected_format_latex=" \\color{textdark} bla &",
            expected_td_classes=["text-center"],
            expected_style_attrs={"color": "#000000"},
        )

    def test_external_link_table_element__html(self):
        test_element = te.ExternalLinkTableElement(
            name="name",
            attr="test_attr",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="https://www.google.com",
            expected_format='<a href="https://www.google.com" target="_blank">https://www.google.com</a>',
            expected_format_latex=" \\url{https://www.google.com} &",
            expected_hover_text="https://www.google.com",
            expected_none_hover_text="No link",
        )

    def test_external_link_table_element__add_scheme(self):
        test_element = te.ExternalLinkTableElement(
            name="name",
            attr="test_attr",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="www.google.com",
            expected_format='<a href="https://www.google.com" target="_blank">https://www.google.com</a>',
            expected_format_latex=" \\url{https://www.google.com} &",
            expected_hover_text="https://www.google.com",
            expected_none_hover_text="No link",
        )

    def test_external_link_table_element__add_scheme_with_port(self):
        test_element = te.ExternalLinkTableElement(
            name="name",
            attr="test_attr",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="www.google.com:8080",
            expected_format='<a href="https://www.google.com:8080" target="_blank">https://www.google.com:8080</a>',
            expected_format_latex=" \\url{https://www.google.com:8080} &",
            expected_hover_text="https://www.google.com:8080",
            expected_none_hover_text="No link",
        )

    def test_latex_special_character_is_handled(self):
        table_element = te.StringTableElement(
            name="name",
            attr="test_attr",
        )
        test_str_latex = table_element.format_latex("this & that = 100%")
        self.assertEqual(
            test_str_latex,
            " \\color{textdark} this \\& that = 100\\% &",
        )

    def test_external_link_table_element__latex(self):
        table_element = te.ExternalLinkTableElement(
            name="name",
            attr="test_attr",
        )
        test_str_latex = table_element.format_latex("https://www.google.com")
        self.assertEqual(
            test_str_latex,
            " \\url{https://www.google.com} &",
        )

    def test_image_table_element(self):
        table_element = te.ImageTableElement(
            name="name",
            attr="test_attr",
        )
        self.table_element_test_assertions_from_value(
            table_element=table_element,
            value="pic.png",
            expected_format='<img src="pic.png" alt="image" width="100" height="100">',
            expected_format_latex="\\includegraphics[width=0.3\\linewidth]{pic.png} &",
        )
        table_element = te.ImageTableElement(
            name="name", attr="test_attr", alt="alt_image"
        )
        self.table_element_test_assertions_from_value(
            table_element=table_element,
            value="pic.png",
            expected_format='<img src="pic.png" alt="alt_image" width="100" height="100">',
            expected_format_latex="\\includegraphics[width=0.3\\linewidth]{pic.png} &",
        )

    def test_image_table_element__latex_image(self):
        table_element = te.ImageTableElement(
            name="name",
            attr="test_attr",
        )
        test_str = table_element.format_latex("pic.png")
        self.assertEqual(
            test_str,
            "\\includegraphics[width=0.3\\linewidth]{pic.png} &",
        )

    @mock.patch("tempfile.NamedTemporaryFile")
    @mock.patch("requests.get")
    def test_image_table_element__latex_url(self, mock_get, mock_tmpfile):
        table_element = te.ImageTableElement(
            name="name",
            attr="test_attr",
        )

        url = "https://example.com/image.png"

        # mock HTTP response
        mock_response = mock.Mock()
        mock_response.status_code = 200
        mock_response.content = b"fake image bytes"
        mock_get.return_value = mock_response

        # mock tempfile
        mock_file = mock.MagicMock()
        mock_file.name = "/mock_tmp/fake_image.png"
        mock_file.__enter__.return_value = mock_file
        mock_tmpfile.return_value = mock_file

        test_str = table_element.format_latex(url)

        mock_get.assert_called_once_with(url, timeout=10)
        mock_file.write.assert_called_once_with(b"fake image bytes")
        mock_file.__exit__.assert_called_once()

        self.assertEqual(
            test_str,
            "\\includegraphics[width=0.3\\linewidth]{/mock_tmp/fake_image.png} &",
        )

    @mock.patch("requests.get")
    def test_image_table_element__latex_url_not_found(self, mock_get):
        table_element = te.ImageTableElement(
            name="name",
            attr="test_attr",
        )

        url = "https://example.com/missing.png"

        mock_response = mock.Mock()
        mock_response.status_code = 404
        mock_get.return_value = mock_response

        test_str = table_element.format_latex(url)

        mock_get.assert_called_once_with(url, timeout=10)

        self.assertEqual(
            test_str,
            f"Image not found: {url} &",
        )

    def test_method_name_table_element(self):
        def my_decorator(func):
            @wraps(func)
            def wrapper(*args, **kwargs):
                return func(*args, **kwargs)

            return wrapper

        class Functions:
            def do_nothing(self):
                pass

            @staticmethod
            def return_one(arg1: str, arg2: int) -> int:
                """
                Returns 1.

                Parameters:
                arg1 (str): The first argument.
                arg2 (int): The second argument.

                Returns:
                int: 1
                """
                return 1

            @classmethod
            @my_decorator
            def return_two(cls) -> int:
                """Returns 2."""
                return 2

        test_element = te.MethodNameTableElement(
            name="name", attr="function_name", class_=Functions
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="do_nothing",
            expected_format=(
                '<div data-bs-toggle="tooltip" data-bs-html="true" '
                'data-bs-title="">do_nothing</div>'
            ),
            expected_format_latex=" \\color{textdark} do\\_nothing &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="return_one",
            expected_format=(
                '<div data-bs-toggle="tooltip" data-bs-html="true" '
                'data-bs-title="Returns 1.<br><br>Parameters:<br>'
                "arg1 (str): The first argument.<br>"
                "arg2 (int): The second argument.<br><br>"
                'Returns:<br>int: 1">return_one</div>'
            ),
            expected_format_latex=" \\color{textdark} return\\_one &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="return_two",
            expected_format=(
                '<div data-bs-toggle="tooltip" data-bs-html="true" '
                'data-bs-title="Returns 2.">return_two</div>'
            ),
            expected_format_latex=" \\color{textdark} return\\_two &",
        )
        self.table_element_test_assertions_from_value(
            table_element=test_element,
            value="unknown",
            expected_format=(
                '<div data-bs-toggle="tooltip" data-bs-html="true" '
                'data-bs-title="The type of the None singleton.">unknown</div>'
            ),
            expected_format_latex=" \\color{textdark} unknown &",
        )

    @mock.patch("reporting.dataclasses.table_elements.reverse")
    def test_link_list_table_element(self, mock_reverse):
        fake_url = "fake_url"

        def reverse_side_effect(*args, **kwargs):
            value = kwargs["kwargs"]["list_kwarg"]
            return f"/{fake_url}/{value}"

        mock_reverse.side_effect = reverse_side_effect
        test_element = te.LinkListTableElement(
            name="name",
            url=fake_url,
            hover_text="hover_text",
            text="text_attr",
            static_kwargs={},
            list_attr="list_attr",
            list_kwarg="list_kwarg",
            in_separator=",",
        )
        obj = {"list_attr": "1,2,3", "text_attr": "a,b,c"}
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj=obj,
            expected_format='<div style="max-height: 300px; overflow-y: auto;">      <div><a id="id__fake_url_1" href="/fake_url/1" class="fw-bold">a</a></div>      <div><a id="id__fake_url_2" href="/fake_url/2" class="fw-bold">b</a></div>      <div><a id="id__fake_url_3" href="/fake_url/3" class="fw-bold">c</a></div>  </div>',
            expected_format_latex=" \\color{textdark} a, b, c &",
            expected_hover_text="hover_text",
        )

    @mock.patch("reporting.dataclasses.table_elements.reverse")
    def test_link_list_table_element__with_recurring_elements(self, mock_reverse):
        fake_url = "fake_url"

        def reverse_side_effect(*args, **kwargs):
            value = kwargs["kwargs"]["list_kwarg"]
            return f"/{fake_url}/{value}"

        mock_reverse.side_effect = reverse_side_effect
        test_element = te.LinkListTableElement(
            name="name",
            url=fake_url,
            hover_text="hover_text",
            text="text_attr",
            static_kwargs={},
            list_attr="list_attr",
            list_kwarg="list_kwarg",
            in_separator=",",
        )
        obj = {"list_attr": "1,2,1", "text_attr": "a,b,a"}
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj=obj,
            expected_format='<div style="max-height: 300px; overflow-y: auto;">      <div><a id="id__fake_url_1" href="/fake_url/1" class="fw-bold">a</a></div>      <div><a id="id__fake_url_2" href="/fake_url/2" class="fw-bold">b</a></div>  </div>',
            expected_format_latex=" \\color{textdark} a, b &",
            expected_hover_text="hover_text",
        )

    @mock.patch("reporting.dataclasses.table_elements.reverse")
    def test_link_list_table_element_with_static_kwargs(self, mock_reverse):
        fake_url = "fake_url"

        def reverse_side_effect(*args, **kwargs):
            value = kwargs["kwargs"]["list_kwarg"]
            static = kwargs["kwargs"]["static"]
            return f"/{fake_url}/{value}/{static}"

        mock_reverse.side_effect = reverse_side_effect
        test_element = te.LinkListTableElement(
            name="name",
            url=fake_url,
            hover_text="hover_text",
            text="text_attr",
            static_kwargs={"static": "123"},
            list_attr="list_attr",
            list_kwarg="list_kwarg",
            in_separator=",",
        )
        obj = {"list_attr": "1,2,3", "text_attr": "a,b,c"}
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj=obj,
            expected_format=(
                '<div style="max-height: 300px; overflow-y: auto;">'
                '      <div><a id="id__fake_url_1_123" href="/fake_url/1/123" class="fw-bold">a</a></div>'
                '      <div><a id="id__fake_url_2_123" href="/fake_url/2/123" class="fw-bold">b</a></div>'
                '      <div><a id="id__fake_url_3_123" href="/fake_url/3/123" class="fw-bold">c</a></div>'
                "  </div>"
            ),
            expected_format_latex=" \\color{textdark} a, b, c &",
            expected_hover_text="hover_text",
        )

    @mock.patch("reporting.dataclasses.table_elements.reverse")
    def test_link_list_table_element__json_mode(self, mock_reverse):
        fake_url = "fake_url"

        def reverse_side_effect(*args, **kwargs):
            value = kwargs["kwargs"]["list_kwarg"]
            return f"/{fake_url}/{value}"

        mock_reverse.side_effect = reverse_side_effect
        test_element = te.LinkListTableElement(
            name="name",
            url=fake_url,
            hover_text="hover_text",
            text="text_attr",
            static_kwargs={},
            list_attr="list_attr",
            list_kwarg="list_kwarg",
            in_separator=None,
        )
        obj = {"list_attr": '["1", "2", "3"]', "text_attr": '["a", "b", "c"]'}
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj=obj,
            expected_format='<div style="max-height: 300px; overflow-y: auto;">      <div><a id="id__fake_url_1" href="/fake_url/1" class="fw-bold">a</a></div>      <div><a id="id__fake_url_2" href="/fake_url/2" class="fw-bold">b</a></div>      <div><a id="id__fake_url_3" href="/fake_url/3" class="fw-bold">c</a></div>  </div>',
            expected_format_latex=" \\color{textdark} a, b, c &",
            expected_hover_text="hover_text",
        )

    @mock.patch("reporting.dataclasses.table_elements.reverse")
    def test_link_list_table_element__json_mode__separator_in_value(self, mock_reverse):
        fake_url = "fake_url"

        def reverse_side_effect(*args, **kwargs):
            value = kwargs["kwargs"]["list_kwarg"]
            return f"/{fake_url}/{value}"

        mock_reverse.side_effect = reverse_side_effect
        test_element = te.LinkListTableElement(
            name="name",
            url=fake_url,
            hover_text="hover_text",
            text="text_attr",
            static_kwargs={},
            list_attr="list_attr",
            list_kwarg="list_kwarg",
            in_separator=None,
        )
        obj = {"list_attr": '["1"]', "text_attr": '["prompt; important"]'}
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj=obj,
            expected_format='<div style="max-height: 300px; overflow-y: auto;">      <div><a id="id__fake_url_1" href="/fake_url/1" class="fw-bold">prompt; important</a></div>  </div>',
            expected_format_latex=" \\color{textdark} prompt; important &",
            expected_hover_text="hover_text",
        )

    def test__get_dotted_attr_or_arg(self):
        """
        Test that the function returns the correct value when the
        attribute is a dotted path.
        """

        class TestClass:
            def __init__(self, attr):
                self.attr = attr

        test_obj = TestClass(attr="test_value")
        self.assertEqual(
            te.BaseLinkTableElement.get_dotted_attr_or_arg(test_obj, "attr"),
            "test_value",
        )

        class SecondTestClass:
            def __init__(self, attr):
                self.test_class = TestClass(attr=attr)

        second_test_obj = SecondTestClass(attr="test_value")
        self.assertEqual(
            te.BaseLinkTableElement.get_dotted_attr_or_arg(
                second_test_obj, "test_class.attr"
            ),
            "test_value",
        )
        self.assertEqual(
            te.BaseLinkTableElement.get_dotted_attr_or_arg(test_obj, "no_attr"), None
        )

    def test__get_link_text(self):
        test_obj = TestMontrekSatelliteFactory.create()
        test_element = te.LinkTextTableElement(
            name="name",
            url="dummy_detail",
            kwargs={"pk": "pk"},
            text="test_name",
            hover_text="hover_text",
        )
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj=test_obj,
            expected_format=f'<a id="id__baseclasses_{test_obj.id}_details" href="/baseclasses/{test_obj.id}/details" class="fw-bold">{test_obj.test_name}</a>',
            expected_format_latex=f" \\color{{textdark}} {test_obj.test_name} &",
            expected_hover_text="hover_text",
        )

    def test__get_link_text__active(self):
        test_element = MockActiveLinkTableElement(
            name="name",
            url="dummy_detail",
            kwargs={"pk": "pk"},
            text="test_name",
            hover_text="hover_text",
        )
        test_obj = {"pk": 1, "test_name": "Test_Name", "is_active": False}
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj=test_obj,
            expected_format='<a id="id__baseclasses_1_details" href="/baseclasses/1/details" class="fw-bold">Test_Name</a>',
            expected_format_latex=" \\color{textdark} Test\\_Name &",
            expected_hover_text="hover_text",
        )
        test_obj = {"pk": 1, "test_name": "Test_Name", "is_active": True}
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj=test_obj,
            expected_format='<a id="id__baseclasses_1_details" href="/baseclasses/1/details" class="fw-bold">Test_Name</a>',
            expected_format_latex=" \\color{textdark} Test\\_Name &",
            expected_hover_text="hover_text",
            expected_td_classes=["text-start fw-bold"],
        )
        test_obj = {"pk": 1, "test_name": "is_active", "is_active": False}
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj=test_obj,
            expected_format='<a id="id__baseclasses_1_details" href="/baseclasses/1/details" class="fw-bold">is_active</a>',
            expected_format_latex=" \\color{textdark} is\\_active &",
            expected_hover_text="hover_text",
            expected_td_classes=["text-start fw-bold"],
        )
        test_obj = {"pk": 1, "test_name": "is_not_active", "is_active": True}
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj=test_obj,
            expected_format='<a id="id__baseclasses_1_details" href="/baseclasses/1/details" class="fw-bold">is_not_active</a>',
            expected_format_latex=" \\color{textdark} is\\_not\\_active &",
            expected_hover_text="hover_text",
            expected_td_classes=["text-start"],
        )

    def test__get_link_text_filter(self):
        test_obj = TestMontrekSatelliteFactory.create()
        table_element = te.LinkTextTableElement(
            name="name",
            url="dummy_detail",
            text="test_name",
            hover_text="hover_text",
            kwargs={"pk": "pk", "filter": "test_name"},
        )
        test_display_field = table_element.get_display_field(test_obj)
        test_link = test_display_field.display_value
        self.assertTrue(
            f"?filter_field=test_name&amp;filter_lookup=in&amp;filter_value={test_obj.test_name.replace(' ', '%20')}"
            in test_link
        )

    def test__get_link_text_filter__with_filter_field(self):
        test_obj = TestMontrekSatelliteFactory.create()
        table_element = te.LinkTextTableElement(
            name="name",
            url="dummy_detail",
            text="test_name",
            hover_text="hover_text",
            kwargs={
                "pk": "pk",
                "filter": "test_name",
                "filter_field": "custom_filter_field",
            },
        )
        test_display_field = table_element.get_display_field(test_obj)
        test_link = test_display_field.display_value
        self.assertIn(
            f"?filter_field=custom_filter_field&amp;filter_lookup=in&amp;filter_value={test_obj.test_name.replace(' ', '%20')}",
            test_link,
        )
        self.assertNotIn("custom_filter_field", table_element.get_url_kwargs(test_obj))

    def test__get_link_text_filter__filter_field_falls_back_to_filter(self):
        test_obj = TestMontrekSatelliteFactory.create()
        table_element = te.LinkTextTableElement(
            name="name",
            url="dummy_detail",
            text="test_name",
            hover_text="hover_text",
            kwargs={"pk": "pk", "filter": "test_name"},
        )
        filter_params = table_element.get_filter(test_obj)
        self.assertEqual(filter_params["filter_field"], "test_name")
        self.assertEqual(filter_params["filter_value"], test_obj.test_name)

    def test__get_link_static_kwargs(self):
        test_obj = TestMontrekSatelliteFactory.create()
        table_element = te.LinkTextTableElement(
            name="name",
            url="dummy_detail_static",
            text="test_name",
            hover_text="hover_text",
            kwargs={"pk": "pk", "filter": "test_name"},
            static_kwargs={"static": "test_static"},
        )
        test_kwargs = table_element.get_url_kwargs(test_obj)
        self.assertEqual(test_kwargs["static"], "test_static")

    def test_link_icon(self):
        test_obj = TestMontrekSatelliteFactory.create(test_name="Test Name")
        table_element = te.LinkTableElement(
            name="name",
            url="dummy_detail",
            kwargs={"pk": "pk"},
            icon="icon",
            hover_text="hover_text",
        )
        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format=f'<a id="id__baseclasses_{test_obj.id}_details" href="/baseclasses/{test_obj.id}/details" class="fw-bold"><span class="bi bi-icon mt-prominent-icon"></span></a>',
            expected_format_latex=" \\color{textdark} \\twemoji{cross mark} &",
            expected_hover_text="hover_text",
            expected_td_classes=["text-center"],
        )

    def test_icon_table_element(self):
        test_element = te.IconTableElement(
            name="test", attr="test_value", icon="pencil"
        )
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj={"test_value": "ignored"},
            expected_format='<span class="bi bi-pencil"></span>',
            expected_format_latex=" \\color{textdark} \\twemoji{pencil} &",
        )

    def test_icon_table_element__default_icon(self):
        test_element = te.IconTableElement(name="test", attr="test_value")
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj={"test_value": "ignored"},
            expected_format='<span class="bi bi-sign-stop"></span>',
            expected_format_latex=" \\color{textdark} \\twemoji{cross mark} &",
        )

    def test_icon_table_element__with_hover_text(self):
        test_element = te.IconTableElement(
            name="test", attr="test_value", icon="trash", hover_text="Delete"
        )
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj={"test_value": "ignored"},
            expected_format='<span class="bi bi-trash"></span>',
            expected_format_latex=" \\color{textdark} \\twemoji{wastebasket} &",
            expected_hover_text="Delete",
        )

    def test_icon_table_element__get_value_ignores_object(self):
        test_element = te.IconTableElement(name="test", attr="test_value", icon="trash")
        self.assertEqual(test_element.get_value({"test_value": "something"}), "trash")
        self.assertEqual(test_element.get_value(None), "trash")

    def test_icon_table_element__latex_icon_map(self):
        for icon, latex_icon in (
            ("pencil", "pencil"),
            ("edit", "pencil"),
            ("trash", "wastebasket"),
            ("unknown-icon", "cross mark"),
        ):
            with self.subTest(icon=icon):
                test_element = te.IconTableElement(
                    name="test", attr="test_value", icon=icon
                )
                self.assertEqual(
                    test_element.format_latex(icon),
                    f" \\color{{textdark}} \\twemoji{{{latex_icon}}} &",
                )

    def test_icon_table_element__html_icon_map(self):
        test_element = te.IconTableElement(name="test", attr="test_value", icon="edit")
        self.table_element_test_assertions_from_object(
            table_element=test_element,
            test_obj={"test_value": "ignored"},
            expected_format='<span class="bi bi-pencil"></span>',
            expected_format_latex=" \\color{textdark} \\twemoji{pencil} &",
        )

    def test_get_attibute__object_is_dict(self):
        test_obj = {"test_name": "Test Name"}
        table_element = MockTableElement(
            attr="test_name",
        )
        test_str = table_element.get_attribute(test_obj)
        self.assertEqual(test_str, "Test Name")

    def test_get_attibute__object_is_dict_no_col(self):
        test_obj = {}
        table_element = MockTableElement(
            attr="test_name",
        )
        test_str = table_element.get_attribute(test_obj)
        self.assertEqual(test_str, "test_name")

    def test_progress_bar__html(self):
        table_element = te.ProgressBarTableElement(
            name="name",
            attr="test_attr",
        )
        self.table_element_test_assertions_from_value(
            table_element=table_element,
            value=0.50,
            expected_format='<div class="bar-container"> <div class="bar" style="width: 50.0%;"></div> <span class="bar-value">50%</span> </div>',
            expected_format_latex="\\progressbar{ 50.0 }{ 50.00\\% } &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )

    @override_settings(NUMBER_FORMATTING=SystemFormatting.DE)
    def test_progress_bar__html_german(self):
        table_element = te.ProgressBarTableElement(
            name="name",
            attr="test_attr",
        )
        self.table_element_test_assertions_from_value(
            table_element=table_element,
            value=0.50,
            expected_format='<div class="bar-container"> <div class="bar" style="width: 50.0%;"></div> <span class="bar-value">50%</span> </div>',
            expected_format_latex="\\progressbar{ 50.0 }{ 50.00\\% } &",
            expected_td_classes=["text-end"],
            expected_style_attrs={},
        )

    def test_color_coded_table_element__html(self):
        color_codes = {
            "abc": ReportingColors.MEDIUM_BLUE,
            "def": ReportingColors.SOFT_ROSE,
        }
        table_element = te.ColorCodedStringTableElement(
            name="name", attr="test_attr", color_codes=color_codes
        )
        self.table_element_test_assertions_from_value(
            table_element=table_element,
            value="abc",
            expected_format="abc",
            expected_format_latex=" \\color{mediumblue} abc &",
            expected_td_classes=["text-start"],
            expected_style_attrs={"color": "#2B6D8B"},
        )
        self.table_element_test_assertions_from_value(
            table_element=table_element,
            value="def",
            expected_format="def",
            expected_format_latex=" \\color{softrose} def &",
            expected_td_classes=["text-start"],
            expected_style_attrs={"color": "#D3A9A1"},
        )
        self.table_element_test_assertions_from_value(
            table_element=table_element,
            value="ghi",
            expected_format="ghi",
            expected_format_latex=" \\color{blue} ghi &",
            expected_td_classes=["text-start"],
            expected_style_attrs={"color": "#004767"},
        )

    def test_label_table_element__html(self):
        color_codes = {
            "abc": ReportingColors.MEDIUM_BLUE,
            "def": ReportingColors.SOFT_ROSE,
        }
        table_element = te.LabelTableElement(
            name="name", attr="test_attr", color_codes=color_codes
        )
        self.table_element_test_assertions_from_value(
            table_element=table_element,
            value="abc",
            expected_format='<span class="badge" style="background-color:#2B6D8B;color:#FFFFFF;">abc</span>',
            expected_format_latex="\\colorbox[rgb]{0.169,0.427,0.545}{\\textcolor[HTML]{FFFFFF}{\\textbf{abc}}} &",
            expected_td_classes=["text-center"],
        )
        self.table_element_test_assertions_from_value(
            table_element=table_element,
            value="def",
            expected_format='<span class="badge" style="background-color:#D3A9A1;color:#000000;">def</span>',
            expected_format_latex="\\colorbox[rgb]{0.827,0.663,0.631}{\\textcolor[HTML]{000000}{\\textbf{def}}} &",
            expected_td_classes=["text-center"],
        )
        self.table_element_test_assertions_from_value(
            table_element=table_element,
            value="ghi",
            expected_format='<span class="badge" style="background-color:#004767;color:#FFFFFF;">ghi</span>',
            expected_format_latex="\\colorbox[rgb]{0.000,0.278,0.404}{\\textcolor[HTML]{FFFFFF}{\\textbf{ghi}}} &",
            expected_td_classes=["text-center"],
        )

    def test_comparison_table_element__equal(self):
        test_obj = {"value_1": 1, "value_2": 1}
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format='<span class="bi bi-arrow-right-circle-fill text-success"></span>',
            expected_format_latex=te.CompValues.EQUAL.value.latex_val + " &",
            expected_hover_text="1 = 1",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__greater(self):
        # 20 % above comp_value → within much_comp_limit (0.5) → GREATER
        test_obj = {"value_1": 12, "value_2": 10}
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format='<span class="bi bi-arrow-up-right-circle-fill text-warning"></span>',
            expected_format_latex=te.CompValues.GREATER.value.latex_val + " &",
            expected_hover_text="12 > 10",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__much_greater(self):
        # 60 % above comp_value → exceeds much_comp_limit (0.5) → MUCH_GREATER
        test_obj = {"value_1": 16, "value_2": 10}
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format='<span class="bi bi-arrow-up-circle-fill text-danger"></span>',
            expected_format_latex=te.CompValues.MUCH_GREATER.value.latex_val + " &",
            expected_hover_text="16 >> 10",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__less(self):
        # 20 % below comp_value → within much_comp_limit (0.5) → LESS
        test_obj = {"value_1": 8, "value_2": 10}
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format='<span class="bi bi-arrow-down-right-circle-fill text-warning"></span>',
            expected_format_latex=te.CompValues.LESS.value.latex_val + " &",
            expected_hover_text="8 < 10",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__much_less(self):
        # 60 % below comp_value → exceeds much_comp_limit (0.5) → MUCH_LESS
        test_obj = {"value_1": 4, "value_2": 10}
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format='<span class="bi bi-arrow-down-circle-fill text-danger"></span>',
            expected_format_latex=te.CompValues.MUCH_LESS.value.latex_val + " &",
            expected_hover_text="4 << 10",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__none_value(self):
        test_obj = {"value_1": None, "value_2": 10}
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format="",
            expected_format_latex=" &",
            expected_hover_text="None Unknown 10",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__none_comp_value(self):
        test_obj = {"value_1": 10, "value_2": None}
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format="",
            expected_format_latex=" &",
            expected_hover_text="10 Unknown None",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__custom_much_comp_limit(self):
        # With a tighter limit of 0.1, a 20 % difference triggers MUCH_GREATER/MUCH_LESS

        class TightComparisonTableElement(te.ComparisonTableElement):
            much_comp_limit = 0.1

        table_element = TightComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj={"value_1": 12, "value_2": 10},
            expected_format='<span class="bi bi-arrow-up-circle-fill text-danger"></span>',
            expected_format_latex=te.CompValues.MUCH_GREATER.value.latex_val + " &",
            expected_hover_text="12 >> 10",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )
        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj={"value_1": 8, "value_2": 10},
            expected_format='<span class="bi bi-arrow-down-circle-fill text-danger"></span>',
            expected_format_latex=te.CompValues.MUCH_LESS.value.latex_val + " &",
            expected_hover_text="8 << 10",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__much_with_negative_comp_value(self):
        # -5 is 400 % below -1: the relative change uses |comp_value|
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj={"value_1": -5, "value_2": -1},
            expected_format='<span class="bi bi-arrow-down-circle-fill text-danger"></span>',
            expected_format_latex=te.CompValues.MUCH_LESS.value.latex_val + " &",
            expected_hover_text="-5 << -1",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )
        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj={"value_1": -1.1, "value_2": -1},
            expected_format='<span class="bi bi-arrow-down-right-circle-fill text-warning"></span>',
            expected_format_latex=te.CompValues.LESS.value.latex_val + " &",
            expected_hover_text="-1.1 < -1",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__good_direction_tones(self):
        # value_1 against comp_value 10 → 16 (>>), 12 (>), 10 (=), 8 (<), 4 (<<)
        expected_tones = {
            te.CompGoodDirection.STABLE: [
                "danger",
                "warning",
                "success",
                "warning",
                "danger",
            ],
            te.CompGoodDirection.UP: [
                "success",
                "success",
                "warning",
                "warning",
                "danger",
            ],
            te.CompGoodDirection.DOWN: [
                "danger",
                "warning",
                "warning",
                "success",
                "success",
            ],
        }
        values = [16, 12, 10, 8, 4]
        for good_direction, tones in expected_tones.items():
            table_element = te.ComparisonTableElement(
                name="name",
                attr="value_1",
                comp_attr="value_2",
                good_direction=good_direction,
            )
            for value, tone in zip(values, tones, strict=True):
                with self.subTest(good_direction=good_direction.name, value=value):
                    comp_data = table_element.get_value(
                        {"value_1": value, "value_2": 10}
                    )
                    self.assertEqual(comp_data.tone, tone)
                    latex_color = te.CompTone(tone).latex_color
                    self.assertIn(f"\\fill[{latex_color}]", comp_data.latex_val)

    def test_comparison_table_element__good_direction_up(self):
        table_element = te.ComparisonTableElement(
            name="name",
            attr="value_1",
            comp_attr="value_2",
            good_direction=te.CompGoodDirection.UP,
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj={"value_1": 16, "value_2": 10},
            expected_format='<span class="bi bi-arrow-up-circle-fill text-success"></span>',
            expected_format_latex=te.CompData.for_direction(
                2, ">>", te.CompTone.SUCCESS
            ).latex_val
            + " &",
            expected_hover_text="16 >> 10",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__good_direction_keeps_none(self):
        table_element = te.ComparisonTableElement(
            name="name",
            attr="value_1",
            comp_attr="value_2",
            good_direction=te.CompGoodDirection.DOWN,
        )

        self.assertEqual(
            table_element.get_value({"value_1": None, "value_2": 10}),
            te.CompValues.NONE.value,
        )

    def test_comparison_table_element__comp_value_zero_greater(self):
        # comp_value == 0 with a positive value → always MUCH_GREATER (no division)
        test_obj = {"value_1": 5, "value_2": 0}
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format='<span class="bi bi-arrow-up-circle-fill text-danger"></span>',
            expected_format_latex=te.CompValues.MUCH_GREATER.value.latex_val + " &",
            expected_hover_text="5 >> 0",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__comp_value_zero_less(self):
        # comp_value == 0 with a negative value → always MUCH_LESS (no division)
        test_obj = {"value_1": -5, "value_2": 0}
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format='<span class="bi bi-arrow-down-circle-fill text-danger"></span>',
            expected_format_latex=te.CompValues.MUCH_LESS.value.latex_val + " &",
            expected_hover_text="-5 << 0",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__equal_after_default_rounding(self):
        # Differences below the default 2 digits are not shown as a change
        test_obj = {"value_1": 1.004, "value_2": 1.0}
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format='<span class="bi bi-arrow-right-circle-fill text-success"></span>',
            expected_format_latex=te.CompValues.EQUAL.value.latex_val + " &",
            expected_hover_text="1.0 = 1.0",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__greater_after_default_rounding(self):
        test_obj = {"value_1": 1.006, "value_2": 1.0}
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format='<span class="bi bi-arrow-up-right-circle-fill text-warning"></span>',
            expected_format_latex=te.CompValues.GREATER.value.latex_val + " &",
            expected_hover_text="1.01 > 1.0",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__custom_round_ndigits(self):
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2", round_ndigits=4
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj={"value_1": 0.12341, "value_2": 0.12344},
            expected_format='<span class="bi bi-arrow-right-circle-fill text-success"></span>',
            expected_format_latex=te.CompValues.EQUAL.value.latex_val + " &",
            expected_hover_text="0.1234 = 0.1234",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )
        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj={"value_1": 0.1235, "value_2": 0.1234},
            expected_format='<span class="bi bi-arrow-up-right-circle-fill text-warning"></span>',
            expected_format_latex=te.CompValues.GREATER.value.latex_val + " &",
            expected_hover_text="0.1235 > 0.1234",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__rounds_decimals(self):
        test_obj = {"value_1": Decimal("2.504"), "value_2": Decimal("2.501")}
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format='<span class="bi bi-arrow-right-circle-fill text-success"></span>',
            expected_format_latex=te.CompValues.EQUAL.value.latex_val + " &",
            expected_hover_text="2.50 = 2.50",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    def test_comparison_table_element__non_numeric_values_are_not_rounded(self):
        test_obj = {"value_1": "abc", "value_2": "abc"}
        table_element = te.ComparisonTableElement(
            name="name", attr="value_1", comp_attr="value_2"
        )

        self.table_element_test_assertions_from_object(
            table_element=table_element,
            test_obj=test_obj,
            expected_format='<span class="bi bi-arrow-right-circle-fill text-success"></span>',
            expected_format_latex=te.CompValues.EQUAL.value.latex_val + " &",
            expected_hover_text="abc = abc",
            expected_td_classes=["align-top", "text-start", "ps-1"],
        )

    @mock.patch("reporting.dataclasses.table_elements.reverse")
    def test_htmx_link_table_element_renders_hx_attributes(self, mock_reverse):
        mock_reverse.return_value = "/do/action/1"
        element = te.HtmxLinkTableElement(
            name="", url="do_action", icon="chevron-left", kwargs={"pk": "pk"}
        )
        link = element.get_link({"pk": 1})
        self.assertIn('hx-get="/do/action/1"', link)
        # Default: swap the row the button lives in.
        self.assertIn('hx-target="closest tr"', link)
        self.assertIn('hx-swap="outerHTML"', link)
        self.assertIn("bi-chevron-left", link)
        # Plain href kept as a no-JS progressive-enhancement fallback.
        self.assertIn('href="/do/action/1"', link)

    @mock.patch("reporting.dataclasses.table_elements.reverse")
    def test_htmx_link_table_element_custom_target_and_swap(self, mock_reverse):
        mock_reverse.return_value = "/do/action/1"
        element = te.HtmxLinkTableElement(
            name="",
            url="do_action",
            icon="check",
            kwargs={"pk": "pk"},
            hx_target="#summary",
            hx_swap="innerHTML",
        )
        link = element.get_link({"pk": 1})
        self.assertIn('hx-target="#summary"', link)
        self.assertIn('hx-swap="innerHTML"', link)

    @mock.patch("reporting.dataclasses.table_elements.reverse")
    def test_post_action_table_element_renders_a_posting_button(self, mock_reverse):
        mock_reverse.return_value = "/do/action/1"
        element = te.PostActionTableElement(
            name="",
            url="do_action",
            icon="arrow-repeat",
            kwargs={"pk": "pk"},
            hover_text="Setze um",
        )
        link = element.get_link({"pk": 1})
        self.assertIn('hx-post="/do/action/1"', link)
        self.assertIn('hx-target="closest tr"', link)
        self.assertIn('hx-swap="outerHTML"', link)
        self.assertIn("bi-arrow-repeat", link)
        # A state change must not be reachable by following a link.
        self.assertNotIn("href=", link)
        self.assertNotIn("hx-get=", link)
        self.assertIn("<button", link)
        # The icon-only button takes its accessible name from the hover text.
        self.assertIn('aria-label="Setze um"', link)

    @mock.patch("reporting.dataclasses.table_elements.reverse")
    def test_post_action_table_element_custom_target_and_swap(self, mock_reverse):
        mock_reverse.return_value = "/do/action/1"
        element = te.PostActionTableElement(
            name="",
            url="do_action",
            icon="check",
            kwargs={"pk": "pk"},
            hx_target="#summary",
            hx_swap="innerHTML",
        )
        link = element.get_link({"pk": 1})
        self.assertIn('hx-target="#summary"', link)
        self.assertIn('hx-swap="innerHTML"', link)

    @mock.patch("reporting.dataclasses.table_elements.reverse")
    def test_post_action_table_element_get_method_renders_a_link(self, mock_reverse):
        # Rows whose target is a navigation URL rather than an action opt out.
        mock_reverse.return_value = "/open/editor/1"

        class NavigationElement(te.PostActionTableElement):
            def get_method(self, _obj):
                return "get"

        element = NavigationElement(
            name="", url="open_editor", icon="pencil-square", kwargs={"pk": "pk"}
        )
        link = element.get_link({"pk": 1})
        self.assertIn('hx-get="/open/editor/1"', link)
        self.assertNotIn("hx-post=", link)

    def test_post_action_table_element_without_url_renders_none(self):
        element = te.PostActionTableElement(
            name="", url="nonexistent_url_name", icon="x", kwargs={}
        )
        self.assertIsNone(element.get_link({}))
        self.assertEqual(element.get_display_field({}).display_value, "-")

    def test_htmx_link_table_element_without_url_renders_none(self):
        # No reverse match -> get_url returns "" -> no link (cell shows "-").
        element = te.HtmxLinkTableElement(
            name="", url="nonexistent_url_name", icon="x", kwargs={}
        )
        self.assertIsNone(element.get_link({}))
        self.assertEqual(element.get_display_field({}).display_value, "-")


class TestCompDataField(TestCase):
    """Tests for CompDataField and its wiring into ComparisonTableElement.

    Before the fix, ComparisonTableElement inherited ``serializer_field_class =
    serializers.CharField`` from AttrTableElement, which caused DRF to call
    ``str()`` on CompData instances.  That made the DRF JSON response contain a
    plain string while ``manager.to_json()`` returned the raw Python object —
    the two sides of the REST-API test assertion would differ in type.

    The fix introduces CompDataField (which emits a structured dict) and
    TableSerializer._format_value also converts CompData → dict, so both
    serialisation paths agree.
    """

    def setUp(self):
        self.field = te.CompDataField()

    def test_to_representation_with_comp_data_instance(self):
        """A raw CompData instance is converted to a dict."""
        comp_data = te.CompValues.EQUAL.value
        result = self.field.to_representation(comp_data)
        self.assertIsInstance(result, dict)
        self.assertEqual(result["num"], 0)
        self.assertEqual(result["hover_text"], "=")
        self.assertEqual(result["latex_val"], te.CompValues.EQUAL.value.latex_val)

    def test_to_representation_with_already_converted_dict(self):
        """A pre-converted dict (from TableSerializer) is returned unchanged.

        manager.to_json() pre-processes values via TableSerializer._format_value,
        so by the time DRF's CompDataField.to_representation is called the value
        is already a dict.  The field must pass it through without raising.
        """
        already_dict = {
            "num": 1,
            "latex_val": "{\\color{brighterorange}$\\nearrow$}",
            "hover_text": ">",
        }
        result = self.field.to_representation(already_dict)
        self.assertEqual(result, already_dict)

    def test_to_representation_with_none(self):
        """None is returned as-is (represents a missing value)."""
        self.assertIsNone(self.field.to_representation(None))

    def test_to_representation_with_unexpected_type_raises(self):
        """Any type other than CompData, dict, or None raises ValidationError.

        Without this guard, dataclasses.asdict() would raise TypeError and
        surface as a 500 instead of a clean API error.
        """
        from rest_framework.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            self.field.to_representation("CompData(num=0, ...)")  # stale string

    def test_to_internal_value_reconstructs_comp_data(self):
        """A dict round-trips back to a CompData instance."""
        data = {
            "num": -1,
            "latex_val": "{\\color{brighterorange}$\\searrow$}",
            "hover_text": "<",
        }
        result = self.field.to_internal_value(data)
        self.assertIsInstance(result, te.CompData)
        self.assertEqual(result.num, -1)
        self.assertEqual(result.hover_text, "<")

    def test_to_internal_value_keeps_tone(self):
        data = {"num": 1, "latex_val": "", "hover_text": ">", "tone": "success"}
        result = self.field.to_internal_value(data)
        self.assertEqual(result.tone, "success")

    def test_to_internal_value_without_tone_falls_back_to_stable(self):
        """Payloads from before the tone field get the STABLE tone of their num."""
        data = {"num": 2, "latex_val": "", "hover_text": ">>"}
        result = self.field.to_internal_value(data)
        self.assertEqual(result.tone, "danger")

    def test_to_internal_value_coerces_num_to_int(self):
        """num is coerced to int so e.g. "0" from a JSON string body still works."""
        data = {"num": "0", "latex_val": "", "hover_text": "="}
        result = self.field.to_internal_value(data)
        self.assertIsInstance(result.num, int)

    def test_to_internal_value_not_a_dict_raises(self):
        """Passing a non-dict raises ValidationError, not TypeError → no 500."""
        from rest_framework.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            self.field.to_internal_value("bad input")

    def test_to_internal_value_missing_keys_raises(self):
        """A dict missing any required key raises ValidationError."""
        from rest_framework.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            self.field.to_internal_value({"num": 0})  # latex_val and hover_text absent

    def test_comparison_table_element_uses_comp_data_field(self):
        """ComparisonTableElement.serializer_field_class is CompDataField."""
        elem = te.ComparisonTableElement(name="test", attr="val", comp_attr="other")
        self.assertIs(elem.serializer_field_class, te.CompDataField)


@dataclass
class MockObject:
    name: str
    nested: dict


class TestGetDottedAttrOrArgTests(TestCase):
    def test_get_dotted_attr_or_arg_dict(self):
        mixin = te.GetDottetAttrsOrArgMixin
        obj = {"level1": {"level2": "value"}}
        result = mixin.get_dotted_attr_or_arg(obj, "level1.level2")
        self.assertEqual("value", result)

    def test_get_dotted_attr_or_arg_missing(self):
        mixin = te.GetDottetAttrsOrArgMixin
        obj = {"level1": {}}
        result = mixin.get_dotted_attr_or_arg(obj, "level1.missing")
        self.assertIsNone(result)

    def test_get_dotted_attr_or_arg_obj(self):
        mixin = te.GetDottetAttrsOrArgMixin
        obj = MockObject(name="Test Name", nested={"value": "Nested Value"})
        result = mixin.get_dotted_attr_or_arg(obj, "nested.value")
        self.assertEqual("Nested Value", result)


class TestTableElementFieldName(TestCase):
    """``field_name`` is the single source of truth for the queryset field.

    Filter fields, serializers and column maps all need to know which field an
    element reads. Most elements answer with ``attr``, the link elements that
    render a value answer with ``text``, and elements that render no field at
    all (icon links, inline-edit pencils) answer with an empty string.
    """

    def test_attr_elements_report_their_attr(self):
        elements = (
            te.StringTableElement(name="A", attr="field_a"),
            te.IntTableElement(name="B", attr="field_b"),
            te.FloatTableElement(name="C", attr="field_c"),
            te.DateTableElement(name="D", attr="field_d"),
            te.AlertTableElement(name="E", attr="alert_level"),
        )
        for element in elements:
            with self.subTest(element=type(element).__name__):
                self.assertEqual(element.field_name, element.attr)

    def test_link_text_element_reports_its_text(self):
        element = te.LinkTextTableElement(
            name="Link Text", url="home", kwargs={}, text="field_a"
        )
        self.assertEqual(element.field_name, "field_a")

    def test_link_list_element_reports_its_text_not_its_list_attr(self):
        element = te.LinkListTableElement(
            name="Link List",
            url="home",
            text="field_a",
            list_attr="hub_b_id",
            list_kwarg="pk",
        )
        self.assertEqual(element.field_name, "field_a")

    def test_field_less_elements_report_empty_string(self):
        elements = (
            te.LinkTableElement(name="Link", url="home", kwargs={}, icon="eye-open"),
            te.InlineEditTableElement(name="", url="home", kwargs={}),
            te.NoneTableElement(name="None"),
        )
        for element in elements:
            with self.subTest(element=type(element).__name__):
                self.assertEqual(element.field_name, "")


class TestEncryptedFieldMasking(TestCase):
    @staticmethod
    def _obj_with_field(model_field, value):
        model_field.name = "secret"
        meta = SimpleNamespace(get_field=lambda _name: model_field)
        return SimpleNamespace(_meta=meta, secret=value)

    def test_masks_every_encrypted_field_type(self):
        element = te.StringTableElement(name="Secret", attr="secret")
        for model_field in (EncryptedCharField(), EncryptedTextField()):
            with self.subTest(field=type(model_field).__name__):
                obj = self._obj_with_field(model_field, "line-1\nline-2")
                self.assertEqual(element.get_value(obj), "*" * 13)

    def test_does_not_mask_missing_encrypted_value(self):
        element = te.StringTableElement(name="Secret", attr="secret")
        obj = self._obj_with_field(EncryptedTextField(), None)
        self.assertIsNone(element.get_value(obj))

    def test_does_not_mask_plain_field(self):
        element = te.StringTableElement(name="Secret", attr="secret")
        obj = self._obj_with_field(models.TextField(), "visible")
        self.assertEqual(element.get_value(obj), "visible")

    def test_history_element_masks_encrypted_text_field(self):
        element = te.HistoryStringTableElement(name="Secret", attr="secret")
        obj = self._obj_with_field(EncryptedTextField(), "private-key")
        obj.id = 1
        html = element.get_attribute(obj, "html")
        self.assertNotIn("private-key", html)
        self.assertIn("*" * len("private-key"), html)


class TestHistoryStringTableElementStyling(TestCase):
    def _display_field(self, change_map: te.ChangeMapType):
        element = te.HistoryStringTableElement(
            name="Field", attr="field", change_map=change_map
        )
        obj = SimpleNamespace(id=1, field="value")
        return element.get_display_field(obj)

    def test_unchanged_value_keeps_theme_text_colour(self):
        field = self._display_field({})
        self.assertEqual(field.style_attrs_str, "")
        self.assertEqual(field.td_classes_str, "")

    def test_changed_values_use_theme_classes(self):
        for state, colour_class in (
            (te.HistoryChangeState.OLD, "text-danger"),
            (te.HistoryChangeState.NEW, "text-success"),
        ):
            with self.subTest(state=state):
                field = self._display_field({1: {"field": state}})
                self.assertEqual(field.style_attrs_str, "")
                self.assertEqual(field.td_classes_str, f"fw-bold {colour_class}")


class TestLiveLabelTableElement(TestCase):
    def _element(self, **kwargs) -> te.LiveLabelTableElement:
        kwargs.setdefault("rows_path", "/example/list")
        return te.LiveLabelTableElement(
            name="Status",
            attr="status",
            color_codes={"running": ReportingColors.YELLOW},
            active_values=("running",),
            **kwargs,
        )

    def _html(self, element: te.LiveLabelTableElement, status: str) -> str:
        obj = {"id": 7, "status": status}
        return str(element.get_display_field(obj).display_value)

    def test_active_label_polls_its_row(self):
        html = self._html(self._element(poll_interval=5), "running")
        self.assertIn('hx-get="/example/list?live_row=7&amp;live_shown=running"', html)
        self.assertIn("every 5s", html)
        self.assertIn('hx-target="closest tr"', html)
        self.assertIn("hx-on:htmx:response-error", html)
        self.assertIn("mt-live-label-active", html)
        self.assertIn('id="id_live_label_status_7"', html)

    def test_inactive_label_stops_polling(self):
        html = self._html(self._element(), "done")
        self.assertNotIn("hx-get", html)
        self.assertNotIn("mt-live-label-active", html)
        self.assertIn('id="id_live_label_status_7"', html)

    def test_label_without_rows_path_stays_still(self):
        html = self._html(self._element(rows_path=""), "running")
        self.assertNotIn("hx-get", html)
        self.assertIn("mt-live-label-active", html)

    def test_changed_value_is_marked(self):
        for previous_value, is_changed in (
            (None, False),
            ("running", False),
            ("pending", True),
        ):
            with self.subTest(previous_value=previous_value):
                html = self._html(
                    self._element(previous_value=previous_value), "running"
                )
                self.assertEqual("mt-live-label-changed" in html, is_changed)


class TestLinkTableElementQueryKwargs(TestCase):
    """``query_kwargs`` add query parameters read off the row."""

    def setUp(self):
        self.row = {
            "pk": 1,
            "company": {"hub_id": 42},
            "year": 2024,
            "timestamp": datetime.datetime(
                2026, 11, 5, 9, 3, 12, 345678, tzinfo=datetime.UTC
            ),
            "value_date": datetime.date(2024, 12, 31),
            "name": "Beta SE",
            "empty": None,
        }

    def build_element(self, **kwargs) -> te.LinkTableElement:
        return te.LinkTableElement(
            name="name",
            url="dummy_detail",
            kwargs={"pk": "pk"},
            icon="chevron-right",
            **kwargs,
        )

    def get_query(self, table_element: te.LinkTableElement) -> dict[str, list[str]]:
        url = table_element.get_url(self.row)
        return parse_qs(urlparse(url).query)

    def test_without_query_kwargs_the_url_has_no_query(self):
        self.assertEqual(
            self.build_element().get_url(self.row), "/baseclasses/1/details"
        )

    def test_query_parameters_are_read_off_the_row(self):
        table_element = self.build_element(
            query_kwargs={"company": "company.hub_id", "year": "year"}
        )

        self.assertEqual(
            table_element.get_url(self.row),
            "/baseclasses/1/details?company=42&year=2024",
        )

    def test_a_value_the_row_does_not_have_is_left_out(self):
        table_element = self.build_element(
            query_kwargs={"year": "year", "empty": "empty", "missing": "no_such"}
        )

        self.assertEqual(self.get_query(table_element), {"year": ["2024"]})

    def test_a_datetime_goes_out_as_iso_and_parses_back(self):
        """A reference date in the query string is parsed with
        ``fromisoformat``, so the link has to round-trip exactly."""
        table_element = self.build_element(query_kwargs={"reference_date": "timestamp"})

        value = self.get_query(table_element)["reference_date"][0]

        self.assertEqual(datetime.datetime.fromisoformat(value), self.row["timestamp"])

    def test_a_date_goes_out_as_iso(self):
        table_element = self.build_element(query_kwargs={"value_date": "value_date"})

        self.assertEqual(self.get_query(table_element), {"value_date": ["2024-12-31"]})

    def test_values_are_url_encoded(self):
        table_element = self.build_element(query_kwargs={"name": "name"})

        self.assertTrue(table_element.get_url(self.row).endswith("?name=Beta%20SE"))

    def test_query_kwargs_and_the_filter_share_the_query_string(self):
        table_element = te.LinkTableElement(
            name="name",
            url="dummy_detail",
            kwargs={"pk": "pk", "filter": "name"},
            query_kwargs={"year": "year"},
        )

        self.assertEqual(
            self.get_query(table_element),
            {
                "year": ["2024"],
                "filter_field": ["name"],
                "filter_lookup": ["in"],
                "filter_value": ["Beta SE"],
            },
        )

    def test_query_kwargs_do_not_reach_the_path(self):
        table_element = self.build_element(query_kwargs={"year": "year"})

        self.assertEqual(table_element.get_url_kwargs(self.row), {"pk": "1"})

    def test_the_link_is_rendered_with_the_query(self):
        table_element = self.build_element(query_kwargs={"year": "year"})

        display_field = table_element.get_display_field(self.row)

        self.assertIn(
            'href="/baseclasses/1/details?year=2024"', display_field.display_value
        )

    def test_query_kwargs_is_keyword_only(self):
        """A positional field would shift the positional arguments of every
        link table element subclass."""
        query_kwargs_field = next(
            field
            for field in dataclasses.fields(te.LinkTableElement)
            if field.name == "query_kwargs"
        )

        self.assertTrue(query_kwargs_field.kw_only)


class TestMoneyTableElementRowCurrency(TestCase):
    def build_element(self) -> te.MoneyTableElement:
        return te.MoneyTableElement(
            name="NAV", attr="nav", ccy_symbol_field="ccy_symbol"
        )

    def rows(self, symbol: Any) -> dict[str, Any]:
        """The same row as a dict, as from a dataframe, and as an object."""
        row = {"nav": 1234.5, "ccy_symbol": symbol}
        return {"dict": row, "object": SimpleNamespace(**row)}

    def test_html_shows_the_symbol_of_the_row(self):
        for kind, row in self.rows("€").items():
            with self.subTest(kind=kind):
                display_field = self.build_element().get_display_field(row)

                self.assertEqual(display_field.display_value.strip(), "1,234.50€")

    def test_latex_shows_the_symbol_of_the_row(self):
        for kind, row in self.rows("€").items():
            with self.subTest(kind=kind):
                self.assertEqual(
                    self.build_element().get_attribute(row, "latex"),
                    "\\color{textdark} 1,234.50€ &",
                )

    def test_latex_escapes_the_symbol(self):
        for symbol, expected in (
            ("$", "\\$"),
            ("R$", "R\\$"),
            ("{x}", "\\{x\\}"),
            ("A&B", "A\\&B"),
            ("#%_", "\\#\\%\\_"),
            ("<", "$<$"),
            ("\\#", "\\textbackslash{}\\#"),
        ):
            with self.subTest(symbol=symbol):
                row = self.rows(symbol)["dict"]

                self.assertEqual(
                    self.build_element().get_attribute(row, "latex"),
                    f"\\color{{textdark}} 1,234.50{expected} &",
                )

    def test_html_does_not_escape_the_symbol_for_latex(self):
        row = self.rows("$")["dict"]

        display_field = self.build_element().get_display_field(row)

        self.assertEqual(display_field.display_value.strip(), "1,234.50$")

    def test_width_includes_the_symbol_of_the_row(self):
        for kind, row in self.rows("CHF").items():
            with self.subTest(kind=kind):
                self.assertEqual(
                    self.build_element().get_value_len(row), len("1,234.50CHF")
                )

    def test_a_row_without_a_symbol_shows_none(self):
        missing_rows = {
            "None in dict": {"nav": 1234.5, "ccy_symbol": None},
            "NaN in dict": {"nav": 1234.5, "ccy_symbol": float("nan")},
            "key missing": {"nav": 1234.5},
            "None attribute": SimpleNamespace(nav=1234.5, ccy_symbol=None),
            "attribute missing": SimpleNamespace(nav=1234.5),
        }
        for kind, row in missing_rows.items():
            with self.subTest(kind=kind):
                element = self.build_element()

                self.assertEqual(
                    element.get_display_field(row).display_value.strip(), "1,234.50"
                )
                self.assertEqual(
                    element.get_attribute(row, "latex"),
                    "\\color{textdark} 1,234.50 &",
                )
                self.assertEqual(element.get_value_len(row), len("1,234.50"))

    def test_empty_value_renders_as_empty_cell(self):
        row = {"nav": None, "ccy_symbol": "€"}

        self.assertEqual(
            self.build_element().get_attribute(row, "latex"),
            " \\color{textfaint} -- &",
        )

    def test_the_symbol_does_not_carry_over_between_rows(self):
        element = self.build_element()
        element.get_display_field({"nav": 1.0, "ccy_symbol": "€"})

        display_field = element.get_display_field({"nav": 2.0, "ccy_symbol": "$"})

        self.assertEqual(display_field.display_value.strip(), "2.00$")

    def test_the_total_has_no_symbol(self):
        element = self.build_element()
        element.get_display_field({"nav": 1.0, "ccy_symbol": "€"})

        self.assertEqual(
            element.get_sum_display_field(1000).display_value.strip(), "1,000.00"
        )
        self.assertEqual(
            element.get_sum_latex(1000), "\\bfseries \\color{textdark} 1,000.00 &"
        )
        self.assertEqual(element.get_sum_value_len(1000), len("1,000.00"))

    def test_a_column_symbol_needs_no_row_first(self):
        element = te.EuroTableElement(name="test", attr="test_value")

        self.assertEqual(element.format_latex(1.0), "\\color{textdark} 1.00€ &")
        self.assertEqual(element.get_sum_value_len(1000), len("1,000.00€"))
        self.assertEqual(
            element.get_sum_display_field(1000).display_value.strip(), "1,000.00€"
        )

    def test_the_row_symbol_field_is_keyword_only(self):
        """A positional field would shift the positional arguments of every
        money table element subclass."""
        ccy_symbol_field = next(
            field
            for field in dataclasses.fields(te.MoneyTableElement)
            if field.name == "ccy_symbol_field"
        )

        self.assertTrue(ccy_symbol_field.kw_only)


class TestMoneyTableElementColumnCurrency(TestCase):
    def build_element(self) -> te.MoneyTableElement:
        return te.MoneyTableElement(name="Value", attr="value", ccy_symbol="CHF")

    def test_every_row_shows_the_column_symbol(self):
        for row in ({"value": 1.0}, SimpleNamespace(value=1.0)):
            with self.subTest(row=row):
                element = self.build_element()

                self.assertEqual(
                    element.get_display_field(row).display_value.strip(), "1.00CHF"
                )
                self.assertEqual(
                    element.get_attribute(row, "latex"), "\\color{textdark} 1.00CHF &"
                )

    def test_the_total_shows_the_column_symbol(self):
        element = self.build_element()

        self.assertEqual(
            element.get_sum_display_field(1000).display_value.strip(), "1,000.00CHF"
        )
        self.assertEqual(
            element.get_sum_latex(1000), "\\bfseries \\color{textdark} 1,000.00CHF &"
        )
        self.assertEqual(element.get_sum_value_len(1000), len("1,000.00CHF"))

    def test_the_column_symbol_is_escaped_for_latex(self):
        element = te.MoneyTableElement(name="Value", attr="value", ccy_symbol="$")

        self.assertEqual(element.format_latex(1.0), "\\color{textdark} 1.00\\$ &")

    def test_a_row_symbol_field_overrides_the_column_symbol(self):
        element = te.MoneyTableElement(
            name="Value", attr="value", ccy_symbol="CHF", ccy_symbol_field="symbol"
        )

        display_field = element.get_display_field({"value": 1.0, "symbol": "€"})

        self.assertEqual(display_field.display_value.strip(), "1.00€")
        self.assertEqual(element.get_sum_value_len(1000), len("1,000.00"))

    def test_euro_and_dollar_keep_their_symbol(self):
        self.assertEqual(te.EuroTableElement(name="t", attr="a").ccy_symbol, "€")
        self.assertEqual(te.DollarTableElement(name="t", attr="a").ccy_symbol, "$")

    def test_euro_and_dollar_positional_arguments_are_unchanged(self):
        """The keyword-only symbol does not shift positional arguments."""
        element = te.EuroTableElement("Name", "attr", "Hover")

        self.assertEqual(
            (element.name, element.attr, element.hover_text), ("Name", "attr", "Hover")
        )


@override_settings(NUMBER_FORMATTING=SystemFormatting.EN)
class TestTableElementMarkdown(TestCase):
    def test_empty_value(self):
        element = te.StringTableElement(name="A", attr="a")
        self.assertEqual(element.get_markdown({"a": None}), "-")

    def test_html_becomes_markdown(self):
        element = te.StringTableElement(name="A", attr="a")
        self.assertEqual(
            element.get_markdown({"a": "<ul><li><b>x</b></li><li>y</li></ul>"}),
            "- **x**\n- y",
        )

    def test_markdown_tag_of_get_attribute(self):
        element = te.IntTableElement(name="A", attr="a")
        self.assertEqual(element.get_attribute({"a": 1234}, "markdown"), "1,234")

    def test_numbers(self):
        self.assertEqual(
            te.FloatTableElement(name="A", attr="a").get_markdown({"a": 1234.5}),
            "1,234.500",
        )
        self.assertEqual(
            te.PercentTableElement(name="A", attr="a").get_markdown({"a": 0.125}),
            "12.50%",
        )
        self.assertEqual(
            te.ProgressBarTableElement(name="A", attr="a").get_markdown({"a": 0.5}),
            "50%",
        )
        self.assertEqual(
            te.IntTableElement(name="A", attr="a").get_markdown({"a": "n/a"}), "n/a"
        )

    def test_money_with_the_row_symbol(self):
        element = te.MoneyTableElement(name="A", attr="a", ccy_symbol_field="ccy")
        self.assertEqual(element.get_markdown({"a": 2.5, "ccy": "$"}), "2.50$")
        self.assertEqual(
            te.EuroTableElement(name="A", attr="a").get_sum_markdown(3), "**3.00€**"
        )

    def test_dates_and_booleans(self):
        self.assertEqual(
            te.DateTableElement(name="A", attr="a").get_markdown(
                {"a": datetime.date(2026, 11, 24)}
            ),
            "2026-11-24",
        )
        element = te.BooleanTableElement(name="A", attr="a")
        self.assertEqual(element.get_markdown({"a": True}), "✅")
        self.assertEqual(element.get_markdown({"a": False}), "❌")

    def test_list_and_image(self):
        self.assertEqual(
            te.ListTableElement(name="A", attr="a").get_markdown({"a": '["x", "y"]'}),
            "x\ny",
        )
        self.assertEqual(
            te.ImageTableElement(name="A", attr="a", alt="Logo").get_markdown(
                {"a": "https://example.com/logo.png"}
            ),
            "![Logo](https://example.com/logo.png)",
        )

    def test_external_link(self):
        element = te.ExternalLinkTableElement(name="A", attr="a")
        self.assertEqual(
            element.get_markdown({"a": "example.com"}), "<https://example.com>"
        )

    def test_external_link_element_with_a_note_instead_of_a_url(self):
        class NoteElement(te.ExternalLinkTableElement):
            def get_value(self, obj):
                return "No link yet"

        self.assertEqual(
            NoteElement(name="A", attr="a").get_markdown({}), "No link yet"
        )

    def test_link_text_with_base_url(self):
        element = te.LinkTextTableElement(name="A", url="home", kwargs={}, text="a")
        self.assertEqual(
            element.get_markdown({"a": "Go [here]"}, "https://host"),
            "[Go \\[here\\]](https://host/home)",
        )
        self.assertEqual(element.get_markdown({"a": "Go"}), "[Go](/home)")
        self.assertEqual(element.get_markdown({"a": None}), "-")

    def test_link_without_url_keeps_its_text(self):
        element = te.LinkTextTableElement(
            name="A", url="no_such_url", kwargs={}, text="a"
        )
        self.assertEqual(element.get_markdown({"a": "Text"}), "Text")

    def test_icon_link_is_named_by_its_hover_text(self):
        element = te.LinkTableElement(
            name="Edit", url="home", kwargs={}, hover_text="Edit it", icon="edit"
        )
        self.assertEqual(element.get_markdown({}), "[Edit it](/home)")

    def test_post_action_is_no_link(self):
        element = te.PostActionTableElement(
            name="Delete", url="home", kwargs={}, hover_text="Delete it"
        )
        self.assertEqual(element.get_markdown({}), "Delete it")

    def test_comparison(self):
        element = te.ComparisonTableElement(name="A", attr="a", comp_attr="b")
        self.assertEqual(element.get_markdown({"a": 2, "b": 1}), "2 >> 1")
        self.assertEqual(element.get_markdown({"a": None, "b": 1}), "-")

    def test_only_text_elements_are_markdown_sections(self):
        self.assertTrue(te.TextTableElement(name="A", attr="a").markdown_section)
        self.assertFalse(te.StringTableElement(name="A", attr="a").markdown_section)
        self.assertTrue(
            te.StringTableElement(
                name="A", attr="a", markdown_section=True
            ).markdown_section
        )


class TestTableElementFilterable(TestCase):
    def test_columns_with_values_are_filterable(self):
        elements = [
            te.StringTableElement(name="Name", attr="name"),
            te.FloatTableElement(name="Value", attr="value"),
            te.DateTableElement(name="Date", attr="date"),
            te.LinkTextTableElement(name="Link", url="home", text="name"),
            te.LabelTableElement(name="Label", attr="label"),
            te.BooleanTableElement(name="Flag", attr="flag"),
        ]
        for element in elements:
            with self.subTest(element=type(element).__name__):
                self.assertTrue(element.is_filterable)

    def test_comparisons_are_not_filterable(self):
        element = te.ComparisonTableElement(name="Trend", attr="value", comp_attr="x")
        self.assertFalse(element.is_filterable)


class TestBooleanTableElementFilterLabel(TestCase):
    def label_of(self, value: Any) -> str:
        element = te.BooleanTableElement(name="Flag", attr="flag")
        return element.get_display_field({"flag": value}).label_value

    @override_settings(LANGUAGE_CODE="de")
    def test_german_setup_lists_ja_and_nein(self):
        self.assertEqual(self.label_of(True), "Ja")
        self.assertEqual(self.label_of(False), "Nein")

    @override_settings(LANGUAGE_CODE="en-us")
    def test_english_setup_lists_yes_and_no(self):
        self.assertEqual(self.label_of(True), "Yes")
        self.assertEqual(self.label_of(False), "No")

    @override_settings(LANGUAGE_CODE="de")
    def test_missing_value_keeps_the_cell_text(self):
        self.assertNotIn(self.label_of(None), ("Ja", "Nein"))

    def test_columns_with_the_same_value_in_each_row_are_not_filterable(self):
        elements = [
            te.LinkTableElement(name="Edit", url="home", icon="edit"),
            te.HtmxLinkTableElement(name="Edit", url="home", icon="edit"),
            te.IconTableElement(name="Icon", attr="icon"),
            te.ImageTableElement(name="Image", attr="image"),
            te.SecretStringTableElement(name="Secret", attr="secret"),
        ]
        for element in elements:
            with self.subTest(element=type(element).__name__):
                self.assertFalse(element.is_filterable)

    def test_a_column_overrides_the_default_of_its_class(self):
        string = te.StringTableElement(name="Name", attr="name", filterable=False)
        icon = te.IconTableElement(name="Icon", attr="icon", filterable=True)
        self.assertFalse(string.is_filterable)
        self.assertTrue(icon.is_filterable)

    def test_filterable_does_not_follow_sortable(self):
        element = te.StringTableElement(name="Name", attr="name", sortable=False)
        self.assertTrue(element.is_filterable)
