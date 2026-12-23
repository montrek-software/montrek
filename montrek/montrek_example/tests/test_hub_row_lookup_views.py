import datetime

from django.conf import settings
from django.contrib.messages import get_messages
from django.db.models import QuerySet
from django.test import TestCase, override_settings
from django.urls import path, reverse
from django.utils import timezone

from montrek_example import views as me_views
from montrek_example.managers.montrek_example_managers import HubCLastTSDetailsManager
from montrek_example.repositories.hub_c_repository import HubCRepositoryLastTS
from testing.test_cases.view_test_cases import TEST_USER_PASSWORD
from montrek_example.tests.factories import montrek_example_factories as me_factories
from montrek.urls import urlpatterns as montrek_urlpatterns
from user.tests.factories.montrek_user_factories import MontrekUserFactory


class RowPkDetails(me_views.MontrekExampleCLastTSDetails):
    is_hub_based = False


class ExcludingRepository(HubCRepositoryLastTS):
    def receive(self, apply_filter: bool = True) -> QuerySet:
        return super().receive(apply_filter).filter(field_c1_str="somebody else")


class ExcludingDetailsManager(HubCLastTSDetailsManager):
    repository_class = ExcludingRepository


class ExcludingDetails(me_views.MontrekExampleCLastTSDetails):
    manager_class = ExcludingDetailsManager


urlpatterns = [
    path("excluding/<int:pk>/details", ExcludingDetails.as_view(), name="excluding"),
    path("row/<int:pk>/details", RowPkDetails.as_view(), name="row_pk_details"),
    *montrek_urlpatterns,
]


@override_settings(ROOT_URLCONF=__name__)
class DetailViewRowLookupTestCase(TestCase):
    def setUp(self):
        self.client.force_login(MontrekUserFactory())
        self.hub = me_factories.HubCFactory()
        self.undated_row = self.hub.get_hub_value_date()
        me_factories.SatC1Factory(hub_entity=self.hub, field_c1_str="static")

    def _url(self, pk, viewname="montrek_example_c_last_ts_details"):
        return reverse(viewname, kwargs={"pk": pk})

    def _expire_hub(self):
        self.hub.state_date_end = timezone.now() - datetime.timedelta(days=1)
        self.hub.save()


class TestDetailViewFindsTheRow(DetailViewRowLookupTestCase):
    def test_older_row_pk_shows_the_hub(self):
        dated = me_factories.CHubValueDateFactory(hub=self.hub, value_date="2026-04-19")
        me_factories.SatTSC2Factory(hub_value_date=dated, field_tsc2_float=1.0)

        response = self.client.get(self._url(self.undated_row.pk, "row_pk_details"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["object"].pk, dated.pk)

    def test_lookup_queries_do_not_grow_with_the_time_series(self):
        # The hub, and its row with all annotations
        for value_date in ("2026-04-19", "2026-04-20", "2026-04-21"):
            dated = me_factories.CHubValueDateFactory(
                hub=self.hub, value_date=value_date
            )
            me_factories.SatTSC2Factory(hub_value_date=dated)

            with self.subTest(value_date), self.assertNumQueries(2):
                HubCLastTSDetailsManager.get_object_from_hub_pk({}, self.hub.pk)

    def test_unknown_pk_is_not_found(self):
        for viewname, pk in (
            ("montrek_example_c_last_ts_details", self.hub.pk + 10_000),
            ("row_pk_details", self.undated_row.pk + 10_000),
        ):
            for query in ("", "?gen_excel=true"):
                with self.subTest(viewname=viewname, query=query):
                    response = self.client.get(self._url(pk, viewname) + query)

                    self.assertEqual(response.status_code, 404)

    def test_valid_hub_excluded_by_the_repository_is_not_found(self):
        response = self.client.get(self._url(self.hub.pk, "excluding"))

        self.assertEqual(response.status_code, 404)
        self.assertEqual(list(get_messages(response.wsgi_request)), [])


class TestDetailViewWithoutValidData(DetailViewRowLookupTestCase):
    @override_settings(LANGUAGE_CODE="de-de")
    def test_german_toast_for_a_hub_not_created_yet(self):
        self.hub.state_date_start = timezone.now() - datetime.timedelta(days=1)
        self.hub.save()

        response = self.client.get(
            self._url(self.hub.pk) + "?reference_date=2019-05-01"
        )

        self.assertRedirects(
            response, reverse(settings.HOME_URL), fetch_redirect_response=False
        )
        self.assertEqual(
            [str(message) for message in get_messages(response.wsgi_request)],
            ["Keine gültigen Daten zum 2019-05-01"],
        )

    def test_toast_and_home_whatever_the_referer(self):
        self._expire_hub()
        today = timezone.localdate().isoformat()

        for viewname, pk in (
            ("montrek_example_c_last_ts_details", self.hub.pk),
            ("row_pk_details", self.undated_row.pk),
        ):
            with self.subTest(viewname):
                response = self.client.get(
                    self._url(pk, viewname), HTTP_REFERER="http://testserver/a/list"
                )

                self.assertRedirects(
                    response,
                    reverse(settings.HOME_URL),
                    fetch_redirect_response=False,
                )
                self.assertIn(
                    f"No valid data at {today}",
                    [str(message) for message in get_messages(response.wsgi_request)],
                )

    def test_rest_request_gets_a_json_404(self):
        self._expire_hub()
        user = MontrekUserFactory(password=TEST_USER_PASSWORD)
        token = self.client.post(
            reverse("token_obtain_pair"),
            {"email": user.email, "password": TEST_USER_PASSWORD},
        ).json()["access"]

        response = self.client.get(
            self._url(self.hub.pk) + "?gen_rest_api=true",
            headers={"Authorization": f"Bearer {token}"},
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.json(),
            {"detail": f"No valid data at {timezone.localdate().isoformat()}"},
        )
