import datetime

import pandas as pd
from django.test import TestCase

from montrek_example.repositories.hub_c_repository import (
    HubCRepository,
    HubCRepositoryViewModel,
)
from user.tests.factories.montrek_user_factories import MontrekUserFactory

IN_RANGE = datetime.date(2024, 1, 15)
AFTER_RANGE = datetime.date(2024, 3, 15)
SESSION_DATES = {"start_date": "2024-01-01", "end_date": "2024-01-31"}


class SessionDatesViewModelRepository(HubCRepositoryViewModel):
    """Shares the view model table of its parent."""

    latest_ts = True
    consider_session_dates = True


class TestUndatedRowOfDataFrameHubs(TestCase):
    def test_hub_with_static_and_time_series_data_gets_one(self):
        repository = HubCRepository({"user_id": MontrekUserFactory().pk})
        data_frame = pd.DataFrame(
            {
                "field_c1_str": ["New"],
                "value_date": [IN_RANGE],
                "field_tsc2_float": [1.0],
            }
        )

        hub = repository.create_by_data_frame(data_frame)[0]

        self.assertEqual(
            list(
                hub.hub_value_date.order_by("value_date_copy").values_list(
                    "value_date_copy", flat=True
                )
            ),
            [IN_RANGE, None],
        )


class TestViewModelWithSessionDates(TestCase):
    def setUp(self):
        self.user_id = MontrekUserFactory().pk
        # Written by a user whose date range holds only the first date
        repository = self._repository(SESSION_DATES)
        hub = repository.create_by_dict(
            {"value_date": IN_RANGE, "field_tsc2_float": 1.0}
        )
        repository.create_by_dict(
            {
                "hub_entity_id": hub.pk,
                "value_date": AFTER_RANGE,
                "field_tsc2_float": 2.0,
            }
        )

    def _repository(self, session_dates):
        return SessionDatesViewModelRepository(
            {"user_id": self.user_id, **session_dates}
        )

    def _rows(self, queryset):
        return list(queryset.values_list("value_date", "field_tsc2_float"))

    def test_view_model_holds_the_latest_row_of_all_dates(self):
        repository = self._repository(SESSION_DATES)
        repository.store_in_view_model()

        self.assertEqual(
            self._rows(repository.get_view_model_query()), [(AFTER_RANGE, 2.0)]
        )

    def test_reading_with_session_dates_returns_the_latest_row_in_the_range(self):
        rows = self._repository(SESSION_DATES).receive()

        self.assertEqual(self._rows(rows), [(IN_RANGE, 1.0)])

    def test_reading_without_session_dates_uses_the_view_model(self):
        rows = self._repository({}).receive()

        self.assertIs(rows.model, SessionDatesViewModelRepository.view_model)
