import datetime

from django.conf import settings
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from montrek_example import views as me_views
from montrek_example.pages import ExampleAPage
from montrek_example.repositories.hub_a_repository import HubARepository
from montrek_example.tests.factories import montrek_example_factories as me_factories
from testing.test_cases.view_test_cases import MontrekViewTestCase

# The title of the hub was changed on this date
CHANGED = timezone.make_aware(datetime.datetime(2020, 1, 1))
PINNED = {"reference_date": "2019-05-01"}


class RenamedHubMixin(TestCase):
    def build_factories(self):
        self.hub = me_factories.HubAFactory()
        me_factories.SatA1Factory(
            hub_entity=self.hub, field_a1_str="Old title", state_date_end=CHANGED
        )
        me_factories.SatA1Factory(
            hub_entity=self.hub, field_a1_str="New title", state_date_start=CHANGED
        )

    def url_kwargs(self) -> dict:
        return {"pk": self.hub.get_hub_value_date().pk}

    def assert_no_valid_data(self, response, date: str):
        self.assertRedirects(
            response, reverse(settings.HOME_URL), fetch_redirect_response=False
        )
        self.assertIn(
            f"No valid data at {date}",
            [str(message) for message in get_messages(response.wsgi_request)],
        )


class TestDetailViewPageTitle(RenamedHubMixin, MontrekViewTestCase):
    viewname = "montrek_example_a_details"
    view_class = me_views.MontrekExampleADetails

    def url_kwargs(self) -> dict:
        return {"pk": self.hub.pk}

    def test_current_title_without_reference_date(self):
        self.assertEqual(self.response.context["page_title"], "New title")

    def test_title_of_the_reference_date(self):
        response = self.client.get(self.url, PINNED)

        self.assertEqual(response.context["page_title"], "Old title")


class TestReportViewPageTitle(RenamedHubMixin, MontrekViewTestCase):
    viewname = "montrek_example_a_report"
    view_class = me_views.MontrekExampleAReport

    def test_title_of_the_reference_date(self):
        response = self.client.get(self.url, PINNED)

        self.assertEqual(response.context["page_title"], "Old title")

    def test_stored_table_filter_does_not_apply_to_the_title(self):
        session = self.client.session
        session["filter"] = {
            self.url: {
                "field_a1_str__exact": {"filter_value": "x", "filter_negate": False}
            }
        }
        session.save()

        response = self.client.get(self.url)

        self.assertEqual(response.context["page_title"], "New title")

    def test_hub_not_created_yet_redirects_home(self):
        self.hub.state_date_start = CHANGED
        self.hub.save()

        response = self.client.get(self.url, PINNED)

        self.assert_no_valid_data(response, "2019-05-01")

    def test_title_queries_do_not_grow_with_the_table(self):
        pk = self.hub.get_hub_value_date().pk
        # The hub value date, its hub, and the row with all annotations
        for number_of_hubs in (1, 5):
            me_factories.SatA1Factory.create_batch(number_of_hubs)
            HubARepository({}).store_in_view_model()
            for session_data in ({}, PINNED):
                with (
                    self.subTest(hubs=number_of_hubs, session_data=session_data),
                    self.assertNumQueries(3),
                ):
                    ExampleAPage(pk=pk, **session_data)


class TestHistoryViewPageTitle(RenamedHubMixin, MontrekViewTestCase):
    viewname = "montrek_example_a_history"
    view_class = me_views.MontrekExampleAHistory

    def test_reference_date_is_ignored(self):
        self.hub.state_date_start = timezone.make_aware(datetime.datetime(2018, 1, 1))
        self.hub.save()
        # Before the change of the title, and before the hub existed
        for query_params in (PINNED, {"reference_date": "2010-01-01"}):
            with self.subTest(query_params):
                response = self.client.get(self.url, query_params)

                self.assertEqual(response.context["page_title"], "New title")
                self.assertContains(response, "Old title")

    def test_deleted_hub_redirects_home(self):
        HubARepository({"user_id": self.user.pk}).delete(self.hub)

        response = self.client.get(self.url)

        self.assert_no_valid_data(response, timezone.localdate().isoformat())
