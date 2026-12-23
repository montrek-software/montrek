import datetime

from django.db.models import QuerySet

from baseclasses.errors.montrek_user_error import MontrekNoValidDataError
from baseclasses.tests.factories.baseclass_factories import (
    TestMontrekHubFactory,
    TestMontrekSatelliteFactory,
)
from baseclasses.tests.repositories.test_latest_row_date_range import (
    AFTER_RANGE,
    IN_RANGE,
    SESSION_DATA,
    LatestRepository,
    LatestRowTestCase,
    TimeSeriesRepository,
)
from baseclasses.repositories.montrek_repository import MontrekRepository
from baseclasses.testing.models import (
    TestHubValueDate,
    TestMontrekHub,
    TestMontrekSatellite,
)
from django.test import override_settings
from django.utils import timezone


class ExcludingRepository(TimeSeriesRepository):
    def receive(self, apply_filter: bool = True) -> QuerySet:
        return super().receive(apply_filter).filter(test_name="Somebody else")


class StaticRepository(MontrekRepository):
    hub_class = TestMontrekHub

    def set_annotations(self):
        self.add_satellite_fields_annotations(TestMontrekSatellite, ["test_name"])


def aware(year: int) -> datetime.datetime:
    return timezone.make_aware(datetime.datetime(year, 1, 1))


class HubRowLookupTestCase(LatestRowTestCase):
    @property
    def undated_row(self):
        return TestHubValueDate.objects.get(hub=self.hub, value_date_copy__isnull=True)

    def _hvd(self, value_date):
        return TestHubValueDate.objects.get(hub=self.hub, value_date_copy=value_date)

    @staticmethod
    def _values(row):
        return (row.test_name, row.value_date, row.test_decimal)


class TestReceiveByPk(HubRowLookupTestCase):
    def test_returns_the_requested_row_if_it_is_received(self):
        self._add_row(IN_RANGE, 1)
        self._add_row(AFTER_RANGE, 2)

        row = TimeSeriesRepository().receive_by_pk(self._hvd(IN_RANGE).pk)

        self.assertEqual(self._values(row), ("Name", IN_RANGE, 1))

    def test_superseded_row_resolves_to_the_newest_date(self):
        self._add_row(IN_RANGE, 1)
        self._add_row(AFTER_RANGE, 2)

        for repository_class in (LatestRepository, TimeSeriesRepository):
            with self.subTest(repository_class.__name__):
                row = repository_class().receive_by_pk(self.undated_row.pk)

                self.assertEqual(self._values(row), ("Name", AFTER_RANGE, 2))

    def test_newer_date_without_data_gives_way_to_older_date_with_data(self):
        self._add_row(IN_RANGE, 1)
        self._add_row(AFTER_RANGE)

        row = TimeSeriesRepository().receive_by_pk(self.undated_row.pk)

        self.assertEqual(self._values(row), ("Name", IN_RANGE, 1))

    def test_data_only_outside_the_date_range_leaves_time_series_fields_empty(self):
        self._add_row(AFTER_RANGE, 2)

        for repository_class in (LatestRepository, TimeSeriesRepository):
            with self.subTest(repository_class.__name__):
                repository = repository_class(dict(SESSION_DATA))

                row = repository.receive_by_pk(self._hvd(AFTER_RANGE).pk)

                self.assertEqual(self._values(row), ("Name", None, None))
                # The repository is left as it was
                self.assertEqual(
                    repository.query_builder.latest_ts, repository_class.latest_ts
                )

    def test_date_without_data_gives_way_to_the_undated_row(self):
        self._add_row(IN_RANGE)

        for repository_class in (LatestRepository, TimeSeriesRepository):
            for session_data in ({}, SESSION_DATA):
                with self.subTest(repository_class.__name__, dates=session_data):
                    repository = repository_class(dict(session_data))

                    row = repository.receive_by_pk(self.undated_row.pk)

                    self.assertEqual(self._values(row), ("Name", None, None))

    def test_undated_row_created_last_resolves_to_the_dated_row(self):
        self.undated_row.delete()
        self._add_row(IN_RANGE, 1)
        self._add_row(None)

        for repository_class in (LatestRepository, TimeSeriesRepository):
            with self.subTest(repository_class.__name__):
                row = repository_class().receive_by_pk(self.undated_row.pk)

                self.assertEqual(self._values(row), ("Name", IN_RANGE, 1))

    def test_unknown_pk_does_not_exist(self):
        with self.assertRaises(TestHubValueDate.DoesNotExist):
            TimeSeriesRepository().receive_by_pk(self.undated_row.pk + 10_000)

    def test_hub_excluded_by_its_repository_does_not_exist(self):
        with self.assertRaises(TestHubValueDate.DoesNotExist):
            ExcludingRepository().receive_by_pk(self.undated_row.pk)
        with self.assertRaises(TestHubValueDate.DoesNotExist):
            ExcludingRepository().receive_by_hub_pk(self.hub.pk)

    def test_table_filter_is_not_applied(self):
        session_data = {
            "request_path": "/list",
            "filter": {
                "/list": {
                    "test_name__exact": {
                        "filter_value": "Somebody else",
                        "filter_negate": False,
                    }
                }
            },
        }
        self.assertFalse(LatestRepository(session_data).receive().exists())

        row = LatestRepository(session_data).receive_by_pk(self.undated_row.pk)

        self.assertEqual(row.test_name, "Name")


class TestReceiveByHubPk(HubRowLookupTestCase):
    def test_returns_the_row_on_the_newest_date_of_a_time_series(self):
        self._add_row(IN_RANGE, 1)
        self._add_row(AFTER_RANGE, 2)

        row = TimeSeriesRepository().receive_by_hub_pk(self.hub.pk)

        self.assertEqual(self._values(row), ("Name", AFTER_RANGE, 2))

    def test_highest_pk_wins_among_rows_on_the_same_date(self):
        self._add_row(IN_RANGE, 1)
        self._add_row(IN_RANGE, 2)

        for repository_class in (LatestRepository, TimeSeriesRepository):
            with self.subTest(repository_class.__name__):
                row = repository_class().receive_by_hub_pk(self.hub.pk)

                self.assertEqual(self._values(row), ("Name", IN_RANGE, 2))

    def test_static_repository_returns_the_undated_row(self):
        self._add_row(IN_RANGE, 1)

        row = StaticRepository().receive_by_hub_pk(self.hub.pk)

        self.assertEqual((row.pk, row.test_name), (self.undated_row.pk, "Name"))

    def test_unknown_hub_does_not_exist(self):
        with self.assertRaises(self.hub.DoesNotExist):
            TimeSeriesRepository().receive_by_hub_pk(self.hub.pk + 10_000)


class TestHubNotValidAtReferenceDate(HubRowLookupTestCase):
    def setUp(self):
        self.hub = TestMontrekHubFactory(
            state_date_start=aware(2020), state_date_end=aware(2022)
        )
        TestMontrekSatelliteFactory(hub_entity=self.hub, test_name="Name")

    def _assert_no_valid_data(self, session_data, message):
        for lookup, pk in (
            ("receive_by_hub_pk", self.hub.pk),
            ("receive_by_pk", self.undated_row.pk),
        ):
            with self.subTest(lookup):
                repository = LatestRepository(dict(session_data))
                with self.assertRaisesMessage(MontrekNoValidDataError, message):
                    getattr(repository, lookup)(pk)

    def test_hub_not_created_yet(self):
        self._assert_no_valid_data(
            {"reference_date": "2019-05-01"}, "No valid data at 2019-05-01"
        )

    def test_deleted_hub_without_pinned_reference_date(self):
        self._assert_no_valid_data(
            {}, f"No valid data at {timezone.localdate().isoformat()}"
        )

    @override_settings(LANGUAGE_CODE="de-de")
    def test_german_message(self):
        self._assert_no_valid_data(
            {"reference_date": "2019-05-01"}, "Keine gültigen Daten zum 2019-05-01"
        )
