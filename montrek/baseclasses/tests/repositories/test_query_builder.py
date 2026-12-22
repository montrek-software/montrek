import datetime
import re

from django.test import TestCase
from django.utils import timezone

from baseclasses.testing import models as bc_test_models
from baseclasses.testing.models import (
    TestMontrekHub,
    TestMontrekSatellite,
    TestMontrekTimeSeriesSatellite,
)
from baseclasses.datetime_boundaries import DatetimeBoundaries
from baseclasses.repositories.annotator import (
    Annotator,
)
from baseclasses.repositories.query_builder import QueryBuilder
from baseclasses.repositories.subquery_builder import (
    LinkedSatelliteSubqueryBuilder,
    SatelliteSubqueryBuilder,
    TSSatelliteSubqueryBuilder,
)
from baseclasses.tests.factories.baseclass_factories import (
    LinkTestMontrekTestLinkFactory,
    TestHubValueDateFactory,
    TestLinkSatelliteFactory,
    TestMontrekHubFactory,
    TestMontrekSatelliteFactory,
    TestMontrekTimeSeriesSatelliteFactory,
)
from baseclasses.tests.factories.montrek_factory_schemas import ValueDateListFactory
from baseclasses.utils import montrek_time
from user.tests.factories.montrek_user_factories import MontrekUserFactory


class TestQueryBuilder(TestCase):
    def setUp(self):
        self.annotator = Annotator(TestMontrekHub)
        self.query_builder = QueryBuilder(self.annotator, {})
        self.reference_date = timezone.now()

    def test_query_builder__build_queryset(self):
        test_sat = TestMontrekSatelliteFactory.create(test_name="Test Name")
        self.annotator.subquery_builder_to_annotations(
            ["test_name"], TestMontrekSatellite, SatelliteSubqueryBuilder
        )
        test_query = self.query_builder.build_queryset(self.reference_date)
        self.assertEqual(test_query.count(), 1)
        self.assertEqual(test_query.first().test_name, test_sat.test_name)

    def test_query_builder__build_queryset__no_annotations(self):
        test_query = self.query_builder.build_queryset(self.reference_date)
        self.assertEqual(test_query.count(), 0)

    def test_query_builder__build_queryset__hub_fields_without_subqueries(self):
        user = MontrekUserFactory.create()
        hub = TestMontrekHubFactory.create(created_by=user, comment="Hub comment")

        test_query = self.query_builder.build_queryset(self.reference_date)

        self.assertEqual(str(test_query.query).upper().count("SELECT"), 1)
        row = test_query.get()
        self.assertEqual(row.hub_entity_id, hub.pk)
        self.assertEqual(row.created_at, hub.created_at)
        self.assertEqual(row.created_by, user.email)
        self.assertEqual(row.comment, "Hub comment")
        self.assertIsNone(row.value_date)

    def test_query_builder__build_queryset__satellite_fields_without_subqueries(self):
        current = TestMontrekSatelliteFactory.create(
            test_name="Current", test_value="Value", test_text="Text"
        )
        TestMontrekSatelliteFactory.create(
            hub_entity=current.hub_entity,
            test_name="Outdated",
            state_date_end=montrek_time(2020, 1, 1),
        )
        TestMontrekHubFactory.create()
        self.annotator.subquery_builder_to_annotations(
            ["test_name", "test_value", "test_text"],
            TestMontrekSatellite,
            SatelliteSubqueryBuilder,
        )

        test_query = self.query_builder.build_queryset(self.reference_date)

        # One LEFT JOIN on the current satellite version, not one subquery
        # per field.
        self.assertEqual(str(test_query.query).upper().count("SELECT"), 1)
        rows = list(test_query.order_by("hub_entity_id"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            (rows[0].test_name, rows[0].test_value, rows[0].test_text),
            ("Current", "Value", "Text"),
        )
        self.assertIsNone(rows[1].test_name)

    def test_query_builder__build_queryset__ts_satellite_fields_share_one_join(self):
        ts_sat = TestMontrekTimeSeriesSatelliteFactory.create(
            test_decimal=12.5, comment="TS comment"
        )

        def select_count(fields: list[str]) -> int:
            annotator = Annotator(TestMontrekHub)
            annotator.subquery_builder_to_annotations(
                fields,
                TestMontrekTimeSeriesSatellite,
                TSSatelliteSubqueryBuilder,
                rename_field_map={"comment": "ts_comment"},
            )
            query = QueryBuilder(annotator, {}).build_queryset(self.reference_date)
            row = query.get(pk=ts_sat.hub_value_date_id)
            self.assertEqual(row.test_decimal, ts_sat.test_decimal)
            return str(query.query).upper().count("SELECT")

        self.assertEqual(
            select_count(["test_decimal"]),
            select_count(["test_decimal", "comment"]),
        )

    def test_query_builder__build_queryset__static_sats_read_undated_rows(self):
        sat = TestMontrekSatelliteFactory.create(test_name="Static")
        TestHubValueDateFactory.create(
            hub=sat.hub_entity,
            value_date_list=ValueDateListFactory(value_date=datetime.date(2024, 1, 15)),
        )
        self.annotator.subquery_builder_to_annotations(
            ["test_name"], TestMontrekSatellite, SatelliteSubqueryBuilder
        )

        test_query = self.query_builder.build_queryset(self.reference_date)

        row = test_query.get()
        self.assertEqual(row.test_name, "Static")
        self.assertIsNone(row.value_date)
        self.assertIn('"value_date_copy" IS NULL', str(test_query.query))

    def test_query_builder__build_queryset__hub_scope_pk_restricts_to_hub(self):
        scoped_sat = TestMontrekSatelliteFactory.create(test_name="Scoped")
        other_sat = TestMontrekSatelliteFactory.create(test_name="Other")
        scoped_hub_pk = scoped_sat.hub_entity_id
        self.annotator.subquery_builder_to_annotations(
            ["test_name"], TestMontrekSatellite, SatelliteSubqueryBuilder
        )

        scoped_builder = QueryBuilder(self.annotator, {}, hub_scope_pk=scoped_hub_pk)
        scoped_query = scoped_builder.build_queryset(self.reference_date)

        self.assertEqual(scoped_query.count(), 1)
        self.assertEqual(scoped_query.first().test_name, scoped_sat.test_name)
        self.assertNotIn(
            other_sat.test_name, list(scoped_query.values_list("test_name", flat=True))
        )

    def test_query_builder__build_queryset__hub_scope_pk_none_returns_all(self):
        TestMontrekSatelliteFactory.create(test_name="First")
        TestMontrekSatelliteFactory.create(test_name="Second")
        self.annotator.subquery_builder_to_annotations(
            ["test_name"], TestMontrekSatellite, SatelliteSubqueryBuilder
        )

        unscoped_query = self.query_builder.build_queryset(self.reference_date)

        self.assertIsNone(self.query_builder.hub_scope_pk)
        self.assertEqual(unscoped_query.count(), 2)

    def test_query_builder__build_queryset__with_reference_date(self):
        TestMontrekSatelliteFactory.create(
            test_name="Test Name", hub_entity__state_date_end=montrek_time(2024, 11, 7)
        )
        ref_date_1 = montrek_time(2024, 11, 6)
        ref_date_2 = montrek_time(2024, 11, 8)
        self.annotator.subquery_builder_to_annotations(
            ["test_name"], TestMontrekSatellite, SatelliteSubqueryBuilder
        )
        test_query_1 = self.query_builder.build_queryset(ref_date_1)
        test_query_2 = self.query_builder.build_queryset(ref_date_2)
        self.assertEqual(test_query_1.count(), 1)
        self.assertEqual(test_query_2.count(), 0)

    def test_query_builder__build_queryset__with_filter(self):
        TestMontrekSatelliteFactory.create(
            test_name="Test Name 0",
            test_value=0,
        )
        TestMontrekSatelliteFactory.create(
            test_name="Test Name 1",
            test_value=1,
        )
        self.annotator.subquery_builder_to_annotations(
            ["test_name", "test_value"], TestMontrekSatellite, SatelliteSubqueryBuilder
        )
        filter_dict = {
            "filter": {
                "": {"test_value__exact": {"filter_value": 0, "filter_negate": False}}
            }
        }
        query_builder = QueryBuilder(self.annotator, session_data=filter_dict)
        test_query = query_builder.build_queryset(self.reference_date)
        self.assertEqual(test_query.count(), 1)
        self.assertEqual(test_query.first().test_name, "Test Name 0")

    def test_query_builder__build_queryset__with_and_filter(self):
        TestMontrekSatelliteFactory.create(
            test_name="Test Name 0",
            test_value=0,
        )
        TestMontrekSatelliteFactory.create(
            test_name="Test Name 1",
            test_value=1,
        )
        TestMontrekSatelliteFactory.create(
            test_name="Test Name 2",
            test_value=2,
        )
        self.annotator.subquery_builder_to_annotations(
            ["test_name", "test_value"], TestMontrekSatellite, SatelliteSubqueryBuilder
        )
        filter_dict = {
            "filter": {
                "": {
                    "test_value__gte": {"filter_value": 1, "filter_negate": False},
                    "test_name__exact": {
                        "filter_value": "Test Name 1",
                        "filter_negate": False,
                    },
                }
            }
        }
        query_builder = QueryBuilder(self.annotator, session_data=filter_dict)
        test_query = query_builder.build_queryset(self.reference_date)
        self.assertEqual(test_query.count(), 1)
        self.assertEqual(test_query.last().test_name, "Test Name 1")

    def test_query_builder__build_queryset__with_or_filter(self):
        TestMontrekSatelliteFactory.create(
            test_name="Test Name 0",
            test_value=0,
        )
        TestMontrekSatelliteFactory.create(
            test_name="Test Name 1",
            test_value=1,
        )
        TestMontrekSatelliteFactory.create(
            test_name="Test Name 2",
            test_value=2,
        )
        self.annotator.subquery_builder_to_annotations(
            ["test_name", "test_value"], TestMontrekSatellite, SatelliteSubqueryBuilder
        )
        filter_dict = {
            "filter": {
                "": {
                    "or": {
                        "test_value__exact": {
                            "filter_value": 1,
                            "filter_negate": False,
                        },
                        "test_name__exact": {
                            "filter_value": "Test Name 0",
                            "filter_negate": False,
                        },
                    }
                }
            }
        }
        query_builder = QueryBuilder(self.annotator, session_data=filter_dict)
        test_query = query_builder.build_queryset(self.reference_date)
        self.assertEqual(test_query.count(), 2)
        self.assertEqual(test_query.first().test_name, "Test Name 0")
        self.assertEqual(test_query.last().test_name, "Test Name 1")

    def test_query_builder__build_queryset__with_scalar_linked_satellite_alias(self):
        reference_date = montrek_time(2023, 6, 25)
        link = LinkTestMontrekTestLinkFactory()
        sat = TestLinkSatelliteFactory(hub_entity=link.hub_out)

        annotator = Annotator(TestMontrekHub)
        query_builder = QueryBuilder(annotator, {})
        annotator.subquery_builder_to_annotations(
            ["test_id"],
            bc_test_models.TestLinkSatellite,
            LinkedSatelliteSubqueryBuilder,
            link_class=bc_test_models.LinkTestMontrekTestLink,
            agg_func="string_concat",
        )

        # Alias path should be taken for OneToOne link
        self.assertEqual(len(annotator.linked_satellite_aliases), 1)

        queryset = query_builder.build_queryset(reference_date)
        self.assertEqual(queryset.count(), 1)
        self.assertEqual(queryset.first().test_id, sat.test_id)

    def test_query_builder__build_queryset__scalar_linked_satellite_is_joined(self):
        reference_date = montrek_time(2023, 6, 25)
        linked = LinkTestMontrekTestLinkFactory()
        TestLinkSatelliteFactory(hub_entity=linked.hub_out, test_id=7)
        filtered_out = LinkTestMontrekTestLinkFactory()
        TestLinkSatelliteFactory(hub_entity=filtered_out.hub_out, test_id=3)
        expired = LinkTestMontrekTestLinkFactory(
            state_date_end=montrek_time(2023, 1, 1)
        )
        TestLinkSatelliteFactory(hub_entity=expired.hub_out, test_id=9)

        annotator = Annotator(TestMontrekHub)
        annotator.subquery_builder_to_annotations(
            ["test_id", "hub_entity_id"],
            bc_test_models.TestLinkSatellite,
            LinkedSatelliteSubqueryBuilder,
            link_class=bc_test_models.LinkTestMontrekTestLink,
            agg_func="string_concat",
            link_satellite_filter={"test_id__gte": 5},
            rename_field_map={"hub_entity_id": "link_hub_id"},
        )
        queryset = QueryBuilder(annotator, {}).build_queryset(reference_date)

        self.assertEqual(str(queryset.query).upper().count("SELECT"), 1)
        values = {row.hub_id: (row.test_id, row.link_hub_id) for row in queryset}
        self.assertEqual(
            values,
            {
                linked.hub_in_id: (7, linked.hub_out_id),
                filtered_out.hub_in_id: (None, None),
                expired.hub_in_id: (None, None),
            },
        )

    def test_query_builder__build_queryset__linked_filter_on_relation_keeps_subquery(
        self,
    ):
        reference_date = montrek_time(2023, 6, 25)
        link = LinkTestMontrekTestLinkFactory()
        sat = TestLinkSatelliteFactory(hub_entity=link.hub_out, test_id=7)

        annotator = Annotator(TestMontrekHub)
        annotator.subquery_builder_to_annotations(
            ["test_id"],
            bc_test_models.TestLinkSatellite,
            LinkedSatelliteSubqueryBuilder,
            link_class=bc_test_models.LinkTestMontrekTestLink,
            agg_func="string_concat",
            link_satellite_filter={"hub_entity__state_date_start__lte": reference_date},
        )
        queryset = QueryBuilder(annotator, {}).build_queryset(reference_date)

        self.assertGreater(str(queryset.query).upper().count("SELECT"), 1)
        self.assertEqual(queryset.get().test_id, sat.test_id)

    def test_query_builder__build_queryset__linked_alias_shared_across_fields(self):
        reference_date = montrek_time(2023, 6, 25)
        link = LinkTestMontrekTestLinkFactory()
        sat = TestLinkSatelliteFactory(hub_entity=link.hub_out)

        annotator = Annotator(TestMontrekHub)
        query_builder = QueryBuilder(annotator, {})
        # Register the same satellite twice with different fields — should share one alias
        annotator.subquery_builder_to_annotations(
            ["test_id"],
            bc_test_models.TestLinkSatellite,
            LinkedSatelliteSubqueryBuilder,
            link_class=bc_test_models.LinkTestMontrekTestLink,
            agg_func="string_concat",
        )
        annotator.subquery_builder_to_annotations(
            ["test_id"],
            bc_test_models.TestLinkSatellite,
            LinkedSatelliteSubqueryBuilder,
            link_class=bc_test_models.LinkTestMontrekTestLink,
            agg_func="string_concat",
            rename_field_map={"test_id": "test_id_copy"},
        )

        self.assertEqual(len(annotator.linked_satellite_aliases), 1)

        queryset = query_builder.build_queryset(reference_date)
        self.assertEqual(queryset.count(), 1)
        row = queryset.first()
        self.assertEqual(row.test_id, sat.test_id)
        self.assertEqual(row.test_id_copy, sat.test_id)

    def test_failure_with_filter(self):
        TestMontrekSatelliteFactory.create(
            test_name="Test Name 0",
            test_value=0,
        )
        TestMontrekSatelliteFactory.create(
            test_name="Test Name 1",
            test_value=1,
        )
        self.annotator.subquery_builder_to_annotations(
            ["test_name", "test_value"], TestMontrekSatellite, SatelliteSubqueryBuilder
        )
        filter_dict = {
            "filter": {
                "": {
                    "test_value__nonsense": {
                        "filter_value": 0,
                        "filter_negate": "Flumms",
                    }
                }
            }
        }
        query_builder = QueryBuilder(self.annotator, session_data=filter_dict)
        test_query = query_builder.build_queryset(self.reference_date)
        self.assertEqual(query_builder.messages[0].message_type, "error")
        self.assertEqual(test_query.count(), 0)

    def _build_with_failing_filter(
        self, filter_key: str, filter_value: str, messages: list | None = None
    ):
        TestMontrekSatelliteFactory.create(test_name="Test Name 0")
        self.annotator.subquery_builder_to_annotations(
            ["test_name", "test_date"], TestMontrekSatellite, SatelliteSubqueryBuilder
        )
        filter_dict = {
            "filter": {
                "": {
                    filter_key: {
                        "filter_value": filter_value,
                        "filter_negate": False,
                    }
                }
            }
        }
        query_builder = QueryBuilder(
            self.annotator, session_data=filter_dict, messages=messages
        )
        return query_builder, query_builder.build_queryset(self.reference_date)

    def test_filter_with_invalid_value_returns_no_rows(self):
        query_builder, test_query = self._build_with_failing_filter("id__in", ["1.0"])
        self.assertEqual(test_query.count(), 0)
        self.assertEqual(len(query_builder.messages), 1)
        self.assertEqual(query_builder.messages[0].message_type, "error")
        self.assertIn("1.0", query_builder.messages[0].message)

    def test_filter_with_invalid_date_returns_no_rows(self):
        query_builder, test_query = self._build_with_failing_filter(
            "test_date__exact", "no date"
        )
        self.assertEqual(test_query.count(), 0)
        self.assertEqual(query_builder.messages[0].message_type, "error")

    def test_failing_filter_reports_once_to_the_passed_messages(self):
        messages: list = []
        query_builder, _ = self._build_with_failing_filter(
            "id__in", ["1.0"], messages=messages
        )
        query_builder.build_queryset(self.reference_date)
        self.assertIs(query_builder.messages, messages)
        self.assertEqual(len(messages), 1)


class TestQueryBuilderSessionDates(TestCase):
    def _value_dates(self, start_date: datetime.datetime, end_date: datetime.datetime):
        annotator = Annotator(TestMontrekHub)
        annotator.subquery_builder_to_annotations(
            ["test_decimal"], TestMontrekTimeSeriesSatellite, TSSatelliteSubqueryBuilder
        )
        queryset = QueryBuilder(
            annotator, {}, session_start_date=start_date, session_end_date=end_date
        ).build_queryset(timezone.now())
        return sorted(row.value_date for row in queryset)

    def setUp(self):
        hub = TestMontrekHubFactory.create()
        for day in (1, 2, 3):
            TestMontrekTimeSeriesSatelliteFactory.create(
                hub_value_date__hub=hub,
                value_date=datetime.date(2024, 1, day),
            )

    def test_aware_bounds_are_compared_in_the_local_time_zone(self):
        # 23:30 UTC is already the next day in Berlin (UTC+1 in January).
        start = datetime.datetime(2024, 1, 1, 23, 30, tzinfo=datetime.UTC)
        end = datetime.datetime(2024, 1, 2, 23, 30, tzinfo=datetime.UTC)
        with timezone.override("Europe/Berlin"):
            value_dates = self._value_dates(start, end)
        self.assertEqual(
            value_dates, [datetime.date(2024, 1, 2), datetime.date(2024, 1, 3)]
        )

    def test_calendar_boundaries_include_all_value_dates(self):
        with timezone.override("Europe/Berlin"):
            value_dates = self._value_dates(
                DatetimeBoundaries.MIN, DatetimeBoundaries.MAX
            )
        self.assertEqual(len(value_dates), 3)


class TestQueryBuilderLatestTs(TestCase):
    """Tests for _filter_ts_rows with latest_ts=True."""

    def _build_queryset(self):
        annotator = Annotator(TestMontrekHub)
        annotator.subquery_builder_to_annotations(
            ["test_decimal"], TestMontrekTimeSeriesSatellite, TSSatelliteSubqueryBuilder
        )
        return QueryBuilder(annotator, {}, latest_ts=True).build_queryset(
            timezone.now()
        )

    def test_only_latest_non_null_date_per_hub_is_returned(self):
        """Hub with two non-null dates: only the latest row is returned and the older one excluded."""
        sat_old = TestMontrekTimeSeriesSatelliteFactory.create(
            value_date=datetime.date(2024, 1, 15)
        )
        hub = sat_old.hub_value_date.hub
        vdl_new = ValueDateListFactory.create(value_date=datetime.date(2024, 1, 20))
        hvd_new = TestHubValueDateFactory.create(hub=hub, value_date_list=vdl_new)
        TestMontrekTimeSeriesSatelliteFactory.create(hub_value_date=hvd_new)

        hub_rows = self._build_queryset().filter(hub=hub)

        self.assertEqual(hub_rows.count(), 1)
        self.assertEqual(hub_rows.first().value_date, datetime.date(2024, 1, 20))
        dates = list(hub_rows.values_list("value_date", flat=True))
        self.assertNotIn(datetime.date(2024, 1, 15), dates)

    def test_all_rows_on_the_latest_date_are_returned(self):
        sat = TestMontrekTimeSeriesSatelliteFactory.create(
            value_date=datetime.date(2024, 1, 15)
        )
        hub_value_date = sat.hub_value_date
        TestHubValueDateFactory.create(
            hub=hub_value_date.hub, value_date_list=hub_value_date.value_date_list
        )

        hub_rows = self._build_queryset().filter(hub=hub_value_date.hub)

        self.assertEqual(hub_rows.count(), 2)

    def test_all_undated_rows_of_a_hub_without_dated_rows_are_returned(self):
        hub = TestMontrekHubFactory.create()
        TestHubValueDateFactory.create(
            hub=hub, value_date_list=ValueDateListFactory.create(value_date=None)
        )

        hub_rows = self._build_queryset().filter(hub=hub)

        self.assertEqual(hub_rows.count(), 2)

    def test_hub_with_only_null_value_date_is_included(self):
        """A hub that has no non-null value_date rows is still returned with value_date=None."""
        hub = TestMontrekHubFactory.create()

        hub_rows = self._build_queryset().filter(hub=hub)

        self.assertEqual(hub_rows.count(), 1)
        self.assertIsNone(hub_rows.first().value_date)

    def test_null_value_date_row_excluded_when_non_null_exists(self):
        """The static (null) HubValueDate row is dropped once any non-null row exists for the hub."""
        sat = TestMontrekTimeSeriesSatelliteFactory.create(
            value_date=datetime.date(2024, 1, 15)
        )
        hub = sat.hub_value_date.hub

        hub_rows = self._build_queryset().filter(hub=hub)

        self.assertEqual(hub_rows.count(), 1)
        self.assertIsNotNone(hub_rows.first().value_date)

    def test_latest_row_is_chosen_per_hub(self):
        """Each hub keeps its own latest row, not the latest date of all hubs."""
        hub_dates = {}
        for latest in (datetime.date(2024, 1, 20), datetime.date(2024, 1, 10)):
            sat = TestMontrekTimeSeriesSatelliteFactory.create(
                value_date=latest - datetime.timedelta(days=5)
            )
            hub = sat.hub_value_date.hub
            hvd = TestHubValueDateFactory.create(
                hub=hub, value_date_list=ValueDateListFactory.create(value_date=latest)
            )
            TestMontrekTimeSeriesSatelliteFactory.create(hub_value_date=hvd)
            hub_dates[hub.pk] = latest
        undated_hub = TestMontrekHubFactory.create()

        rows = self._build_queryset()

        self.assertEqual(
            {row.hub_id: row.value_date for row in rows},
            {**hub_dates, undated_hub.pk: None},
        )

    def test_latest_filter_is_not_left_to_the_semi_join_planner(self):
        """A bare ``id IN (window)`` becomes a semi join that Postgres may run
        as a nested loop, re-ranking the whole table for every outer row."""
        sql = str(self._build_queryset().query)

        self.assertRegex(sql, r"\(\S+\.\"id\" IN \(SELECT .+\) IS TRUE")

    def test_hub_scope_pk_keeps_the_latest_row_of_that_hub(self):
        sat = TestMontrekTimeSeriesSatelliteFactory.create(
            value_date=datetime.date(2024, 1, 15)
        )
        hub = sat.hub_value_date.hub
        hvd_new = TestHubValueDateFactory.create(
            hub=hub,
            value_date_list=ValueDateListFactory.create(
                value_date=datetime.date(2024, 1, 20)
            ),
        )
        TestMontrekTimeSeriesSatelliteFactory.create(hub_value_date=hvd_new)
        TestMontrekTimeSeriesSatelliteFactory.create(
            value_date=datetime.date(2024, 2, 1)
        )
        annotator = Annotator(TestMontrekHub)
        annotator.subquery_builder_to_annotations(
            ["test_decimal"], TestMontrekTimeSeriesSatellite, TSSatelliteSubqueryBuilder
        )

        rows = QueryBuilder(
            annotator, {}, latest_ts=True, hub_scope_pk=hub.pk
        ).build_queryset(timezone.now())

        self.assertEqual(
            [(row.hub_id, row.value_date) for row in rows],
            [(hub.pk, datetime.date(2024, 1, 20))],
        )

    def _latest_ts_builder(self, hub_scope_pk) -> QueryBuilder:
        annotator = Annotator(TestMontrekHub)
        annotator.subquery_builder_to_annotations(
            ["test_decimal"], TestMontrekTimeSeriesSatellite, TSSatelliteSubqueryBuilder
        )
        return QueryBuilder(annotator, {}, latest_ts=True, hub_scope_pk=hub_scope_pk)

    def test_hub_scope_of_several_hubs_keeps_the_latest_row_of_each(self):
        hub_dates = {}
        for latest in (datetime.date(2024, 1, 20), datetime.date(2024, 1, 10)):
            sat = TestMontrekTimeSeriesSatelliteFactory.create(
                value_date=latest - datetime.timedelta(days=5)
            )
            hub = sat.hub_value_date.hub
            hvd = TestHubValueDateFactory.create(
                hub=hub, value_date_list=ValueDateListFactory.create(value_date=latest)
            )
            TestMontrekTimeSeriesSatelliteFactory.create(hub_value_date=hvd)
            hub_dates[hub.pk] = latest
        undated_hub = TestMontrekHubFactory.create()
        TestMontrekTimeSeriesSatelliteFactory.create(
            value_date=datetime.date(2024, 2, 1)
        )

        rows = self._latest_ts_builder([*hub_dates, undated_hub.pk]).build_queryset(
            timezone.now()
        )

        self.assertEqual(
            {row.hub_id: row.value_date for row in rows},
            {**hub_dates, undated_hub.pk: None},
        )

    def test_hub_scope_narrows_the_latest_lookup(self):
        sat = TestMontrekTimeSeriesSatelliteFactory.create(
            value_date=datetime.date(2024, 1, 15)
        )
        hub_id = sat.hub_value_date.hub_id

        sql = str(
            self._latest_ts_builder([hub_id]).build_queryset(timezone.now()).query
        )

        # Both the dated and the undated lookup are narrowed to the scope
        scoped_lookups = re.findall(
            rf'FROM "baseclasses_testing_testmontrekhub" (\w+) INNER JOIN [^)]*\) '
            rf'WHERE \(\1\."id" IN \({hub_id}\)',
            sql,
        )
        self.assertEqual(len(scoped_lookups), 2)

    def test_empty_hub_scope_returns_no_rows(self):
        TestMontrekTimeSeriesSatelliteFactory.create(
            value_date=datetime.date(2024, 1, 15)
        )

        rows = self._latest_ts_builder([]).build_queryset(timezone.now())

        self.assertEqual(list(rows), [])


class TestQueryBuilderLatestTsAtReferenceDate(TestCase):
    """latest_ts=True with data that was loaded at different times."""

    LOADED_FIRST = montrek_time(2024, 12, 1, 15, 49)
    REFERENCE = montrek_time(2024, 12, 1, 16, 38)
    LOADED_LATER = montrek_time(2024, 12, 1, 16, 39)
    EARLIER = datetime.date(2024, 12, 1)
    LATER = datetime.date(2024, 12, 22)

    def setUp(self):
        self.hub = TestMontrekHubFactory.create(state_date_start=self.LOADED_FIRST)

    def _load(
        self, value_date, loaded_at, test_decimal=1, hub=None, **satellite_fields
    ):
        hvd = TestHubValueDateFactory.create(
            hub=hub or self.hub,
            value_date_list=ValueDateListFactory.create(value_date=value_date),
        )
        TestMontrekTimeSeriesSatelliteFactory.create(
            hub_value_date=hvd,
            test_decimal=test_decimal,
            state_date_start=loaded_at,
            **satellite_fields,
        )

    def _rows(self, reference_date=REFERENCE, annotate_time_series=True):
        annotator = Annotator(TestMontrekHub)
        if annotate_time_series:
            annotator.subquery_builder_to_annotations(
                ["test_decimal"],
                TestMontrekTimeSeriesSatellite,
                TSSatelliteSubqueryBuilder,
            )
        fields = ["value_date"] + ["test_decimal"] * annotate_time_series
        queryset = QueryBuilder(annotator, {}, latest_ts=True).build_queryset(
            reference_date
        )
        return list(queryset.filter(hub=self.hub).values_list(*fields))

    def test_date_loaded_after_the_reference_date_is_not_the_latest(self):
        self._load(self.EARLIER, self.LOADED_FIRST, test_decimal=10)
        self._load(self.LATER, self.LOADED_LATER, test_decimal=22)

        self.assertEqual(self._rows(), [(self.EARLIER, 10)])
        self.assertEqual(self._rows(timezone.now()), [(self.LATER, 22)])

    def test_undated_row_without_any_date_with_data(self):
        # The hub factory creates the undated row
        self._load(self.LATER, self.LOADED_LATER)

        self.assertEqual(self._rows(), [(None, None)])

    def test_hub_without_date_with_data_or_undated_row_is_kept(self):
        self.hub.hub_value_date.all().delete()
        self._load(self.EARLIER, self.LOADED_LATER)
        self._load(self.LATER, self.LOADED_LATER)

        self.assertEqual(self._rows(), [(self.LATER, None)])

    def test_data_counts_without_the_satellite_being_annotated(self):
        self._load(self.EARLIER, self.LOADED_FIRST)
        self._load(self.LATER, self.LOADED_LATER)

        self.assertEqual(self._rows(annotate_time_series=False), [(self.EARLIER,)])

    def test_date_whose_data_was_closed_is_not_the_latest(self):
        self._load(self.EARLIER, self.LOADED_FIRST, test_decimal=10)
        self._load(self.LATER, self.LOADED_FIRST, state_date_end=self.LOADED_LATER)

        self.assertEqual(self._rows(timezone.now()), [(self.EARLIER, 10)])


class TestQueryBuilderLatestTsWithOtherHubLoaded(
    TestQueryBuilderLatestTsAtReferenceDate
):
    """The same with data of another hub loaded before the reference date, so
    that each hub is searched for data instead of none being searched."""

    def setUp(self):
        super().setUp()
        other_hub = TestMontrekHubFactory.create(state_date_start=self.LOADED_FIRST)
        self._load(self.EARLIER, self.LOADED_FIRST, hub=other_hub)
