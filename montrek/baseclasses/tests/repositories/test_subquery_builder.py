import warnings

from baseclasses import models as bc_models
from baseclasses.testing import models as bc_test_models
from baseclasses.repositories.subquery_builder import (
    JsonAgg,
    LinkedSatelliteSubqueryBuilder,
    ReverseLinkedSatelliteSubqueryBuilder,
    StringAgg,
    SubqueryBuilder,
    get_json_agg_function,
    get_string_concat_function,
    is_plain_column_filter,
)
from baseclasses.tests.factories.baseclass_factories import (
    LinkTestMontrekTestLinkFactory,
    TestLinkSatelliteFactory,
)
from baseclasses.utils import montrek_time
from django.db.models import CharField, IntegerField, OuterRef, Q, Subquery, Value
from django.test import TestCase
from django.utils import timezone

warnings.filterwarnings(
    "ignore",
    message="Overriding setting DATABASES can lead to unexpected behavior.",
    category=UserWarning,
)


class MockLinkedSatelliteSubqueryBuilder(LinkedSatelliteSubqueryBuilder):
    field_type = CharField()

    def _is_multiple_allowed(self, hub_field_to: str) -> bool:
        return True


class TestLinkedSatelliteSubqueryBuilder(TestCase):
    def setUp(self):
        self.reference_date = montrek_time(2023, 6, 25)
        link_entry_1 = LinkTestMontrekTestLinkFactory()
        link_entry_2_1 = LinkTestMontrekTestLinkFactory(
            state_date_end=self.reference_date
        )
        link_entry_2_2 = LinkTestMontrekTestLinkFactory(
            hub_in=link_entry_2_1.hub_in, state_date_start=self.reference_date
        )
        self.sat_1 = TestLinkSatelliteFactory(
            hub_entity=link_entry_1.hub_out,
        )
        self.sat_2_1 = TestLinkSatelliteFactory(
            hub_entity=link_entry_2_1.hub_out,
        )
        self.sat_2_2 = TestLinkSatelliteFactory(
            hub_entity=link_entry_2_2.hub_out,
        )

    def test_build_not_impolemented(self):
        with self.assertRaises(NotImplementedError) as cm:
            SubqueryBuilder().build(reference_date=timezone.now())
        self.assertEqual(
            str(cm.exception),
            "SubqueryBuilder must be subclassed and the build method must be implemented!",
        )

    def test_get_subquery(self):
        builder = LinkedSatelliteSubqueryBuilder(
            satellite_class=bc_test_models.TestLinkSatellite,
            field="test_id",
            link_class=bc_test_models.LinkTestMontrekTestLink,
        )
        subquery = builder.build(self.reference_date)
        query = bc_test_models.TestHubValueDate.objects.annotate(
            **{"test_id": subquery}
        ).order_by("pk")
        self.assertEqual(len(query), 2)
        self.assertEqual(query[0].test_id, self.sat_1.test_id)
        self.assertEqual(query[1].test_id, self.sat_2_2.test_id)

        builder = LinkedSatelliteSubqueryBuilder(
            satellite_class=bc_test_models.TestLinkSatellite,
            field="test_id",
            link_class=bc_test_models.LinkTestMontrekTestLink,
        )
        subquery = builder.build(self.reference_date + timezone.timedelta(days=1))
        query = bc_test_models.TestHubValueDate.objects.annotate(
            **{"test_id": subquery}
        ).order_by("pk")
        self.assertEqual(len(query), 2)
        self.assertEqual(query[0].test_id, self.sat_1.test_id)
        self.assertEqual(query[1].test_id, self.sat_2_2.test_id)

        subquery = builder.build(self.reference_date + timezone.timedelta(days=-1))
        query = bc_test_models.TestHubValueDate.objects.annotate(
            **{"test_id": subquery}
        ).order_by("pk")
        self.assertEqual(len(query), 2)
        self.assertEqual(query[0].test_id, self.sat_1.test_id)
        # self.assertEqual(query[1].test_id, self.sat_2_1.test_id)
        #

    def test_build_alias_returns_satellite_pk(self):
        builder = LinkedSatelliteSubqueryBuilder(
            satellite_class=bc_test_models.TestLinkSatellite,
            field="test_id",
            link_class=bc_test_models.LinkTestMontrekTestLink,
        )
        alias_subquery = builder.build_alias(self.reference_date)
        query = (
            bc_test_models.TestHubValueDate.objects.alias(linked_sat_pk=alias_subquery)
            .annotate(
                test_id=Subquery(
                    bc_test_models.TestLinkSatellite.objects.filter(
                        pk=OuterRef("linked_sat_pk")
                    ).values("test_id")
                )
            )
            .order_by("pk")
        )
        self.assertEqual(len(query), 2)
        self.assertEqual(query[0].test_id, self.sat_1.test_id)
        self.assertEqual(query[1].test_id, self.sat_2_2.test_id)

    def test_build_alias_hub_field_to_attributes(self):
        self.assertEqual(LinkedSatelliteSubqueryBuilder._hub_field_to, "hub_out")
        self.assertEqual(LinkedSatelliteSubqueryBuilder._hub_field_from, "hub_in")
        self.assertEqual(ReverseLinkedSatelliteSubqueryBuilder._hub_field_to, "hub_in")
        self.assertEqual(
            ReverseLinkedSatelliteSubqueryBuilder._hub_field_from, "hub_out"
        )

    def test_no_agg_func(self):
        builder = MockLinkedSatelliteSubqueryBuilder(
            satellite_class=bc_test_models.TestLinkSatellite,
            field="test_id",
            link_class=bc_test_models.LinkTestMontrekTestLink,
        )
        builder.agg_func = None
        self.assertRaises(NotImplementedError, builder._annotate_agg_field, "", [])

    def test_raise_error_when_no_relation_to_link_table_is_set(self):
        class DummyLinkClass(bc_models.MontrekLinkABC):
            class Meta:
                managed = False
                abstract = True

        with self.assertRaisesMessage(
            TypeError, "DummyLinkClass must inherit from valid LinkClass!"
        ):
            LinkedSatelliteSubqueryBuilder(
                bc_test_models.TestLinkSatellite,
                "test_id",
                DummyLinkClass,
            )


class TestSideFunctions(TestCase):
    def test_get_string_concat_function(self):
        act = get_string_concat_function(separator=",")()
        exp = StringAgg(separator=",")
        self.assertEqual(act, exp)
        self.assertEqual(act.template, "STRING_AGG(%(expressions)s, ',')")

    def test_get_json_agg_function(self):
        act = get_json_agg_function()()
        self.assertIsInstance(act, JsonAgg)

    def test_json_agg_without_order_by(self):
        act = JsonAgg("field")
        self.assertEqual(act.order_by_count, 0)
        self.assertEqual(len(act.get_source_expressions()), 1)

    def test_json_agg_keeps_order_by_as_trailing_expressions(self):
        act = JsonAgg("field", order_by=("hub", "pk"))
        self.assertEqual(act.order_by_count, 2)
        self.assertEqual(
            [expr.name for expr in act.get_source_expressions()],
            ["field", "hub", "pk"],
        )

    def test_json_agg_output_field_ignores_order_by(self):
        act = JsonAgg(
            Value("x", output_field=CharField()),
            order_by=(Value(1, output_field=IntegerField()),),
        )
        self.assertIsInstance(act.output_field, CharField)


class TestIsPlainColumnFilter(TestCase):
    def test_literal_column_filter_is_plain(self):
        self.assertTrue(
            is_plain_column_filter(
                bc_test_models.TestLinkSatellite, Q(test_id__in=[1, 2]) & ~Q(test_id=3)
            )
        )

    def test_relation_lookup_is_not_plain(self):
        self.assertFalse(
            is_plain_column_filter(
                bc_test_models.TestLinkSatellite, Q(hub_entity__state_date_end__gt=1)
            )
        )

    def test_expression_nested_in_lookup_value_is_not_plain(self):
        self.assertFalse(
            is_plain_column_filter(
                bc_test_models.TestLinkSatellite, Q(test_id__in=[1, OuterRef("hub_id")])
            )
        )
