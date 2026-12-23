import datetime
from unittest.mock import patch

from django.test import TestCase

from baseclasses.repositories.db.hub_value_date_copy import HubValueDateCopy
from baseclasses.repositories.montrek_repository import MontrekRepository
from baseclasses.signals import fill_hub_value_date_copies
from baseclasses.testing.models import (
    TestHubValueDate,
    TestMontrekHub,
    TestMontrekSatellite,
    TestMontrekTimeSeriesSatellite,
)
from baseclasses.tests.factories.baseclass_factories import (
    TestHubValueDateFactory,
    TestMontrekHubFactory,
    TestMontrekSatelliteFactory,
    TestMontrekTimeSeriesSatelliteFactory,
)
from baseclasses.tests.factories.montrek_factory_schemas import ValueDateListFactory
from user.tests.factories.montrek_user_factories import MontrekUserFactory

IN_RANGE = datetime.date(2024, 1, 15)
AFTER_RANGE = datetime.date(2024, 3, 15)
SESSION_DATA = {"start_date": "2024-01-01", "end_date": "2024-01-31"}


class LatestRepository(MontrekRepository):
    hub_class = TestMontrekHub
    latest_ts = True
    consider_session_dates = True

    def set_annotations(self):
        self.add_satellite_fields_annotations(TestMontrekSatellite, ["test_name"])
        self.add_satellite_fields_annotations(
            TestMontrekTimeSeriesSatellite, ["test_decimal"]
        )


class TimeSeriesRepository(LatestRepository):
    latest_ts = False


class LatestRowTestCase(TestCase):
    def setUp(self):
        self.hub = TestMontrekSatelliteFactory.create(test_name="Name").hub_entity

    def _add_row(self, value_date, test_decimal=None):
        hvd = TestHubValueDateFactory.create(
            hub=self.hub,
            value_date_list=ValueDateListFactory.create(value_date=value_date),
        )
        if test_decimal is not None:
            TestMontrekTimeSeriesSatelliteFactory.create(
                hub_value_date=hvd, test_decimal=test_decimal
            )

    def _rows(self, repository_class=LatestRepository):
        queryset = repository_class(dict(SESSION_DATA)).receive()
        return list(queryset.values_list("test_name", "value_date", "test_decimal"))


class TestLatestRowInSessionDateRange(LatestRowTestCase):
    def test_hub_with_data_only_outside_the_range_is_kept_without_values(self):
        self._add_row(AFTER_RANGE, 2)

        self.assertEqual(self._rows(), [("Name", None, None)])

    def test_newest_date_with_data_in_the_range_is_the_latest(self):
        self._add_row(IN_RANGE, 1)
        self._add_row(AFTER_RANGE, 2)

        self.assertEqual(self._rows(), [("Name", IN_RANGE, 1)])

    def test_newer_date_without_data_gives_way_to_older_date_with_data(self):
        self._add_row(IN_RANGE, 1)
        self._add_row(IN_RANGE + datetime.timedelta(days=1))

        self.assertEqual(self._rows(), [("Name", IN_RANGE, 1)])

    def test_time_series_without_data_in_the_range_is_empty(self):
        self._add_row(AFTER_RANGE, 2)

        rows = TimeSeriesRepository(dict(SESSION_DATA)).receive()

        self.assertEqual([row for row in rows if row.value_date], [])


class TestNewHubGetsAnUndatedRow(TestCase):
    def setUp(self):
        self.session_data = {**SESSION_DATA, "user_id": MontrekUserFactory().pk}

    def _undated_rows(self, hub):
        return TestHubValueDate.objects.filter(
            hub=hub, value_date_list__value_date__isnull=True
        ).count()

    def test_hub_created_with_a_value_date(self):
        repository = LatestRepository(self.session_data)

        hub = repository.create_by_dict(
            {
                "test_name": "New",
                "test_date": AFTER_RANGE,
                "value_date": AFTER_RANGE,
                "test_decimal": 2,
            }
        )

        self.assertEqual(self._undated_rows(hub), 1)
        self.assertEqual(
            [(row.test_name, row.test_decimal) for row in repository.receive()],
            [("New", None)],
        )

    def test_hub_without_any_row_getting_its_first_date(self):
        hub = TestMontrekSatelliteFactory.create(test_name="Old").hub_entity
        hub.hub_value_date.all().delete()
        repository = LatestRepository(self.session_data)

        for test_decimal in (2, 3):
            repository.create_by_dict(
                {
                    "hub_entity_id": hub.pk,
                    "value_date": AFTER_RANGE + datetime.timedelta(days=test_decimal),
                    "test_decimal": test_decimal,
                }
            )

        self.assertEqual(self._undated_rows(hub), 1)
        self.assertEqual(
            [(row.test_name, row.test_decimal) for row in repository.receive()],
            [("Old", None)],
        )


class TestBackfillOfUndatedRows(LatestRowTestCase):
    def _undated_rows(self):
        return TestHubValueDate.objects.filter(
            hub=self.hub, value_date_list__value_date__isnull=True
        ).count()

    def _migrate(self):
        fill_hub_value_date_copies(verbosity=0)

    def test_hub_with_dated_rows_only_gets_one_undated_row(self):
        TestHubValueDate.objects.filter(hub=self.hub).delete()
        self._add_row(AFTER_RANGE, 2)

        self._migrate()
        self._migrate()

        self.assertEqual(self._undated_rows(), 1)
        self.assertEqual(self._rows(), [("Name", None, None)])

    def test_all_hubs_are_filled_across_batches(self):
        hubs = [self.hub, TestMontrekHubFactory(), TestMontrekHubFactory()]
        TestHubValueDate.objects.all().delete()
        for hub in hubs:
            self.hub = hub
            self._add_row(AFTER_RANGE)
            self._add_row(IN_RANGE)

        with patch.object(HubValueDateCopy, "BATCH_SIZE", 2):
            self._migrate()

        undated = TestHubValueDate.objects.filter(value_date_copy__isnull=True)
        self.assertEqual(
            sorted(undated.values_list("hub_id", flat=True)),
            sorted(hub.pk for hub in hubs),
        )

    def test_hub_without_any_row_is_left_alone(self):
        TestHubValueDate.objects.filter(hub=self.hub).delete()

        self._migrate()

        self.assertEqual(TestHubValueDate.objects.filter(hub=self.hub).count(), 0)


class TestViewModelWriteIgnoresSessionDates(LatestRowTestCase):
    def test_rows_for_the_view_model_keep_values_outside_the_range(self):
        self._add_row(AFTER_RANGE, 2)

        queryset = LatestRepository(dict(SESSION_DATA)).receive_raw(
            apply_filter=False, update_view_model=True
        )

        self.assertEqual(
            list(queryset.values_list("value_date", "test_decimal")),
            [(AFTER_RANGE, 2)],
        )
