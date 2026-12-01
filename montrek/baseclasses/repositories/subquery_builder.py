import datetime
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol, cast
from collections.abc import Callable

from django.db.models.expressions import BaseExpression
from django.core.exceptions import FieldDoesNotExist
from django.db.models.constants import LOOKUP_SEP

from baseclasses.models import (
    HubValueDate,
    LinkTypeEnum,
    MontrekHubABC,
    MontrekLinkABC,
    MontrekManyToManyLinkABC,
    MontrekOneToManyLinkABC,
    MontrekSatelliteABC,
    MontrekSatelliteBaseABC,
    MontrekTimeSeriesSatelliteABC,
)
from django.db import models
from django.db.models import (
    BooleanField,
    Case,
    CharField,
    F,
    Exists,
    ExpressionWrapper,
    FilteredRelation,
    FloatField,
    Func,
    IntegerField,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
    Value,
    When,
    Window,
)
from django.db.models.functions import Cast, FirstValue, JSONObject, Lag, NullIf


@dataclass
class CrossSatelliteFilter:
    """Filter based on a satellite belonging to a different hub, reached from
    the linked hub via a second link.

    Example (HubA perspective, fetching SatB from HubB):
        HubA --LinkHubAHubB--> HubB --SatB (fetch field_b1)
                                   \\
                                    --LinkHubBHubC--> HubC --SatC (filter: field_c = "X")

    By default the filter is anchored at the fetched hub. With
    ``parent_link_level`` it is anchored at a hub along the parent link chain
    instead, correlated to the link row being traversed. Levels are counted
    from the fetched hub towards the outer hub:

        Fetched --link_class-- L0 --parent_link_classes[0]-- L1 --...-- Outer

    Example (HubB perspective, fetching SatC1 only via HubDs whose SatD1 matches):
        HubC (SatC1) --LinkHubCHubD-- HubD (L0, SatD1: field_d1_str="X")
        --LinkHubBHubD-- HubB (L1, outer hub)

    satellite_class:   the satellite on the cross-hub to filter on (e.g. SatC)
    link_class:        the link connecting the anchor hub to the cross-hub
                       (e.g. LinkHubBHubC); None if satellite_class sits on the
                       anchor hub itself
    filter_dict:       ORM filter kwargs applied to the cross satellite
                       (e.g. {"field_c": "X"})
    reversed_link:     True if the anchor hub sits on the hub_out side of
                       link_class (i.e. the cross hub is reached via hub_in)
    parent_link_level: None to anchor at the fetched hub, otherwise the level
                       of the anchor hub in the parent link chain (see above)
    """

    satellite_class: type[MontrekSatelliteBaseABC]
    link_class: type[MontrekLinkABC] | None = None
    filter_dict: dict[str, Any] = field(default_factory=dict)
    reversed_link: bool = False
    parent_link_level: int | None = None


@dataclass
class AnnotationContext:
    """Properties of the repository a subquery builder is registered on.

    ``latest_ts`` mirrors ``MontrekRepository.latest_ts``: True when the
    queryset holds a single (latest) value date per hub, False when it holds
    the full timeseries, one row per value date.
    """

    latest_ts: bool = False


class SubqueryBuilder:
    field_type: models.Field

    def build(
        self,
        reference_date: datetime.datetime,
        queryset: QuerySet | None = None,
    ) -> BaseExpression | F:
        raise NotImplementedError(
            f"{self.__class__.__name__} must be subclassed and the build method must be implemented!"
        )

    def bind_context(self, context: AnnotationContext) -> None:
        """Hook called when the builder is registered on a repository via
        ``MontrekRepository.add_annotation``.

        Builders whose SQL depends on how many rows the queryset holds per hub
        override this; by default it is a no-op.
        """

    def build_subquery(
        self,
        alias_name: str,
        field: str,
    ) -> Subquery | ExpressionWrapper | F:
        """
        Build a reusable subquery or expression that can be referenced from an
        outer queryset by alias.

        This method complements :meth:`build`. While ``build`` typically
        constructs the primary subquery for a given ``reference_date`` (for
        example, to be used directly in annotations or filters), ``build_subquery``
        is intended to construct a subquery or expression that depends on an
        alias defined in the outer query (for example, an annotated primary key
        or foreign key).

        Args:
            alias_name: The name of the field or annotation on the outer query
                that will be used via ``OuterRef`` inside the subquery.
            field: The name of the field on the target model whose value should
                be returned by the subquery or expression.

        Returns:
            A Django ``Subquery`` or ``ExpressionWrapper`` suitable for use in
            queryset annotations or filters.
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} does not support build_subquery"
        )


def state_valid_q(relation_name: str, reference_date: datetime.datetime) -> Q:
    """Q on a joined relation keeping only rows valid at ``reference_date``."""
    return Q(
        **{
            f"{relation_name}__state_date_start__lte": reference_date,
            f"{relation_name}__state_date_end__gt": reference_date,
        }
    )


def prefix_q(q: Q, prefix: str) -> Q:
    """Copy of ``q`` with every lookup moved below the relation ``prefix``."""
    prefixed = Q()
    prefixed.connector = q.connector
    prefixed.negated = q.negated
    prefixed.children = [
        (
            prefix_q(child, prefix)
            if isinstance(child, Q)
            else _prefix_lookup(cast(tuple[str, Any], child), prefix)
        )
        for child in q.children
    ]
    return prefixed


def _prefix_lookup(lookup: tuple[str, Any], prefix: str) -> tuple[str, Any]:
    return (f"{prefix}__{lookup[0]}", lookup[1])


def contains_expression(value: Any) -> bool:
    """Whether ``value`` is or holds an ORM expression, such as an OuterRef in
    the list of an ``__in`` lookup."""
    if hasattr(value, "resolve_expression"):
        return True
    if isinstance(value, dict):
        return any(contains_expression(item) for item in value.values())
    if isinstance(value, list | tuple | set | frozenset):
        return any(contains_expression(item) for item in value)
    return False


def is_plain_column_filter(model: type[models.Model], q: Q) -> bool:
    """Whether ``q`` only compares the model's own non-relation columns with
    literal values.

    Only such a filter fits into a FilteredRelation condition, which can
    neither follow further relations nor resolve OuterRef.
    """
    for child in q.children:
        if isinstance(child, Q):
            if not is_plain_column_filter(model, child):
                return False
            continue
        lookup, value = cast(tuple[str, Any], child)
        if contains_expression(value):
            return False
        try:
            field = model._meta.get_field(lookup.split(LOOKUP_SEP)[0])
        except FieldDoesNotExist:
            return False
        if field.is_relation:
            return False
    return True


class SatelliteSubqueryBuilderABC(SubqueryBuilder):
    lookup_field: str = ""
    outer_ref: str = ""

    def __init__(
        self,
        satellite_class: type[MontrekSatelliteBaseABC],
        hub_satellite_filter: dict[str, Any] | None = None,
    ):
        hub_satellite_filter = (
            {} if hub_satellite_filter is None else hub_satellite_filter
        )
        self.satellite_class = satellite_class
        self.hub_satellite_filter = hub_satellite_filter

    def subquery_filter(
        self,
        reference_date: datetime.datetime,
        lookup_field: str | None = None,
        outer_ref: str | None = None,
    ) -> dict[str, object]:
        lookup_field = self.lookup_field if lookup_field is None else lookup_field
        outer_ref = self.outer_ref if outer_ref is None else outer_ref
        subquery_filter = {
            lookup_field: OuterRef(outer_ref),
            "state_date_start__lte": reference_date,
            "state_date_end__gt": reference_date,
        }
        subquery_filter.update(self.hub_satellite_filter)
        return subquery_filter

    def satellite_query(self, reference_date: datetime.datetime) -> QuerySet:
        return self.satellite_class.objects.filter(
            **self.subquery_filter(reference_date)
        ).values("pk")

    def satellite_subquery(self, reference_date: datetime.datetime) -> Subquery:
        return Subquery(self.satellite_query(reference_date))

    def join_relation_name(self) -> str | None:
        """Relation from the outer HubValueDate row to the satellite, if the
        current satellite version can be joined instead of looked up.

        Joining puts every field of the satellite on one LEFT OUTER JOIN; the
        lookup instead stores the satellite pk in an alias, which Postgres
        cannot reference, so it is inlined again into every field's subquery.
        ``None`` keeps the lookup.
        """
        return None

    def build_alias(
        self, reference_date: datetime.datetime
    ) -> Subquery | FilteredRelation:
        relation_name = self.join_relation_name()
        if relation_name is None:
            return self.satellite_subquery(reference_date)
        return FilteredRelation(
            relation_name, condition=state_valid_q(relation_name, reference_date)
        )

    def build_aliases(
        self, alias_name: str, reference_date: datetime.datetime
    ) -> dict[str, Subquery | FilteredRelation]:
        """Aliases to put on the queryset, in order; the one named
        ``alias_name`` is what :meth:`build_subquery` reads fields from."""
        return {alias_name: self.build_alias(reference_date)}

    def build_subquery(
        self,
        alias_name: str,
        field: str,
    ) -> Subquery | F:
        if self.join_relation_name() is not None:
            return F(f"{alias_name}__{field}")
        sat_query = self.satellite_class.objects.filter(Q(pk=OuterRef(alias_name)))
        return Subquery(sat_query.values(field))

    def _reverse_relation_name(self) -> str:
        hub_field = cast(
            models.ForeignKey, self.satellite_class._meta.get_field(self.lookup_field)
        )
        return hub_field.related_query_name()


class SatelliteSubqueryBuilder(SatelliteSubqueryBuilderABC):
    lookup_field: str = "hub_entity"
    outer_ref: str = "hub_id"

    def join_relation_name(self) -> str | None:
        if self.hub_satellite_filter:
            return None
        return f"hub__{self._reverse_relation_name()}"


class TSSatelliteSubqueryBuilder(SatelliteSubqueryBuilderABC):
    lookup_field: str = "hub_value_date"
    outer_ref: str = "pk"

    def join_relation_name(self) -> str | None:
        # With a filter the latest matching value date of the hub is looked
        # up, which is no plain join on the row's own HubValueDate.
        if self.hub_satellite_filter:
            return None
        return self._reverse_relation_name()

    def build_alias(
        self, reference_date: datetime.datetime
    ) -> Subquery | FilteredRelation:
        if not self.hub_satellite_filter:
            return super().build_alias(reference_date)
        return Subquery(
            self.satellite_class.objects.filter(
                hub_value_date__hub_id=OuterRef("hub_id"),
                state_date_start__lte=reference_date,
                state_date_end__gt=reference_date,
                **self.hub_satellite_filter,
            )
            .order_by("-hub_value_date__value_date_list__value_date")
            .values("pk")[:1]
        )


class TSSumFieldSubqueryBuilder(SubqueryBuilder):
    def __init__(self, satellite_class, field: str):
        self.satellite_class = satellite_class
        self.field = field

    def build(self, reference_date):
        qs = (
            self.satellite_class.objects.filter(
                hub_value_date__hub_id=OuterRef("hub_id"),
                state_date_start__lte=reference_date,
                state_date_end__gt=reference_date,
            )
            .values("hub_value_date__hub_id")
            .annotate(total=Sum(self.field))
            .values("total")
        )
        return Subquery(qs)


class PreviousTSValueSubqueryBuilder(SubqueryBuilder):
    """Value of a timeseries satellite field at the value date preceding the
    outer row's own value date.

    How the predecessor is found depends on how many rows the repository holds
    per hub, which :meth:`bind_context` picks up from the repository:

    * ``latest_ts=True`` — the queryset holds one row per hub, so there is no
      preceding row to look at and the predecessor is read from the satellite
      history with a correlated subquery: the greatest value date strictly
      smaller than the row's own one.
    * ``latest_ts=False`` — the queryset holds the timeseries itself, and the
      predecessor is the preceding *row of that queryset*, computed with a LAG
      window function.  Window functions are evaluated after the WHERE clause,
      so the value follows whatever the caller filtered the queryset down to
      (e.g. ``receive().filter(~Q(value_date=...))`` skips the excluded date
      instead of reaching behind the filter).

    Either way gaps are skipped rather than yielding NULL; only rows without
    any predecessor (a hub's first value date) yield NULL.

    ``satellite_filter`` narrows which satellite records qualify, both for the
    current and for the previous value date (e.g. ``{"nav__gt": 0}``).
    """

    # Set from the repository via bind_context(); the correlated-subquery
    # variant is the default because it is valid for any row semantics.
    use_window: bool = False

    def __init__(
        self,
        satellite_class: type[MontrekTimeSeriesSatelliteABC],
        field: str,
        satellite_filter: dict[str, Any] | Q | None = None,
    ):
        if not satellite_class.is_timeseries:
            raise TypeError(
                f"{type(self).__name__} requires a timeseries satellite_class; "
                f"got {satellite_class.__name__}"
            )
        if satellite_filter is None:
            satellite_filter = Q()
        elif not isinstance(satellite_filter, Q):
            satellite_filter = Q(**satellite_filter)
        self.satellite_class = satellite_class
        self.field = field
        self.satellite_filter = satellite_filter
        # Type of the satellite field itself, used as output_field of the inner
        # subqueries; field_type is the type of what build() finally annotates.
        value_field = cast(models.Field, satellite_class._meta.get_field(field))
        self.value_field_type: models.Field = value_field.clone()  # type: ignore[attr-defined]  # Field.clone is missing in django-stubs
        self.field_type = self.value_field_type.clone()  # type: ignore[attr-defined]  # Field.clone is missing in django-stubs

    def bind_context(self, context: AnnotationContext) -> None:
        self.use_window = not context.latest_ts

    def current_filter(self) -> Q:
        """Satellite belonging to the outer row's own HubValueDate."""
        return Q(hub_value_date=OuterRef("pk"))

    def previous_filter(self) -> Q:
        """Satellites of the same hub at earlier value dates; combined with the
        descending ordering in :meth:`value_subquery` this picks the latest of
        them."""
        return Q(
            hub_value_date__hub_id=OuterRef("hub_id"),
            hub_value_date__value_date_list__value_date__lt=OuterRef(
                "value_date_list__value_date"
            ),
        )

    def hub_filter(self) -> Q:
        """All satellites of the same hub; combined with the ascending ordering
        in :meth:`value_subquery` this picks the earliest of them."""
        return Q(hub_value_date__hub_id=OuterRef("hub_id"))

    def value_subquery(
        self,
        reference_date: datetime.datetime,
        value_date_filter: Q,
        *,
        latest: bool = True,
    ) -> Subquery:
        order_field = "hub_value_date__value_date_list__value_date"
        return Subquery(
            self.satellite_class.objects.filter(
                value_date_filter,
                self.satellite_filter,
                state_date_start__lte=reference_date,
                state_date_end__gt=reference_date,
            )
            .order_by(f"-{order_field}" if latest else order_field)
            .values(self.field)[:1],
            output_field=self.value_field_type,
        )

    def window(self, function: type[Func], reference_date: datetime.datetime) -> Window:
        """Apply a window function to the row's own value, over the rows of the
        queryset: per hub, ordered by value date."""
        return Window(
            expression=function(
                self.value_subquery(reference_date, self.current_filter())
            ),
            partition_by=[F("hub_id")],
            order_by=F("value_date_list__value_date").asc(),
        )

    def previous_value(self, reference_date: datetime.datetime) -> Subquery | Window:
        if not self.use_window:
            return self.value_subquery(reference_date, self.previous_filter())
        return self.window(Lag, reference_date)

    def first_value(self, reference_date: datetime.datetime) -> Subquery | Window:
        """Value at the start of the series: the hub's earliest value date, or —
        in window mode — the first row the queryset holds for that hub.

        Unlike :meth:`previous_value` this never yields NULL for a row that has
        a value of its own: the start row's own value is its start value.
        """
        if not self.use_window:
            return self.value_subquery(reference_date, self.hub_filter(), latest=False)
        # The default window frame of an ordered window is UNBOUNDED PRECEDING
        # to CURRENT ROW, so FIRST_VALUE is the first row of the partition.
        return self.window(FirstValue, reference_date)

    def build(
        self,
        reference_date: datetime.datetime,
        queryset: QuerySet | None = None,
    ) -> BaseExpression:
        return self.previous_value(reference_date)


class TSRelativeChangeSubqueryBuilder(PreviousTSValueSubqueryBuilder):
    """Relative change of a timeseries satellite field against an earlier value
    of the same series: ``(current - base) / base``.

    ``is_cumulated`` selects the base value:

    * ``False`` (default) — the preceding value date, giving the change from
      one entry to the next.  NULL for a series' first entry.
    * ``True`` — the value at the start of the series, giving the change
      accumulated since then.  ``0.0`` for the start entry itself.

    Both are determined as described on
    :class:`PreviousTSValueSubqueryBuilder`, i.e. over the queryset's rows in
    window mode and over the satellite history otherwise.

    Chaining the stepwise changes yields the cumulated one:
    ``∏(1 + rᵢ) = ∏(vᵢ / vᵢ₋₁) = v_t / v₀``, so the cumulated change needs no
    accumulation and is computed directly against the start value.  This holds
    for a pure value series; it does not account for cash flows in or out of
    the measured quantity.

    Yields NULL where no base value exists or where it is zero, so no division
    by zero can occur.
    """

    is_cumulated: bool = False

    def __init__(self, *args, is_cumulated: bool | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        if is_cumulated is not None:
            self.is_cumulated = is_cumulated
        self.field_type = FloatField(null=True, blank=True)

    def base_value(self, reference_date: datetime.datetime) -> Subquery | Window:
        if self.is_cumulated:
            return self.first_value(reference_date)
        return self.previous_value(reference_date)

    def build(
        self,
        reference_date: datetime.datetime,
        queryset: QuerySet | None = None,
    ) -> ExpressionWrapper:
        current = self.value_subquery(reference_date, self.current_filter())
        base = self.base_value(reference_date)
        return ExpressionWrapper(
            (current - base)
            / NullIf(base, Value(0, output_field=self.value_field_type)),
            output_field=self.field_type,
        )


class ValueDateSubqueryBuilder(SubqueryBuilder):
    field_type = models.DateField()

    def build(
        self,
        reference_date: datetime.datetime,
        queryset: QuerySet | None = None,
    ) -> F:
        # A plain column on the forward join to ValueDateList instead of a
        # correlated subquery, so filtering and ordering on value_date stay
        # cheap and the join is shared with the value date filters.
        return F("value_date_list__value_date")


class HubDirectFieldSubqueryBuilder(SubqueryBuilder):
    field: str = ""

    def __init__(self, hub_class: type[MontrekHubABC]):
        self.hub_class = hub_class

    def build(
        self,
        reference_date: datetime.datetime,
        queryset: QuerySet | None = None,
    ) -> F:
        # Reuses the hub join the base queryset already needs for its state
        # date filter; every hub field is a plain column instead of a subquery.
        return F(f"hub__{self.field}")


class HubEntityIdSubqueryBuilder(HubDirectFieldSubqueryBuilder):
    field = "id"
    field_type = models.IntegerField()


class CreatedAtSubqueryBuilder(HubDirectFieldSubqueryBuilder):
    field = "created_at"
    field_type = models.DateTimeField()


class CreatedBySubqueryBuilder(HubDirectFieldSubqueryBuilder):
    field = "created_by__email"
    field_type = models.EmailField()


class CommentSubqueryBuilder(HubDirectFieldSubqueryBuilder):
    field = "comment"
    field_type = models.CharField()


class HasLinkAttrs(Protocol):
    link_class: type[MontrekLinkABC]
    parent_link_classes: tuple[type[MontrekLinkABC], ...]
    parent_link_reversed: tuple[bool, ...] | list[bool]


class MultipleLinksCheckMixin(HasLinkAttrs):
    def _is_multiple_allowed(self, hub_field_to: str) -> bool:
        _is_many_to_many = issubclass(self.link_class, MontrekManyToManyLinkABC)
        _is_many_to_many_parent = any(
            issubclass(parent_link_class, MontrekManyToManyLinkABC)
            for parent_link_class in self.parent_link_classes
        )
        for i, parent_link_class in enumerate(self.parent_link_classes):
            parent_reversed = self.parent_link_reversed[i]
            if (
                issubclass(parent_link_class, MontrekOneToManyLinkABC)
                and parent_reversed
            ):
                _is_many_to_many_parent = True
                break

        _is_many_to_one = issubclass(self.link_class, MontrekOneToManyLinkABC) and (
            hub_field_to == "hub_in"
        )
        return _is_many_to_many or _is_many_to_one or _is_many_to_many_parent

    def _get_parent_db_name_und_link_string(
        self, hub_field: str
    ) -> tuple[str, list[str]]:
        hub_paths, parent_link_strings = self._get_parent_chain_paths(hub_field)
        return hub_paths[-1], parent_link_strings

    def _get_parent_chain_paths(self, hub_field: str) -> tuple[list[str], list[str]]:
        """Return the lookup paths of each hub along the parent link chain
        (index = parent link level) and of each parent link in between."""
        hub_paths = [hub_field]
        parent_link_strings = []
        for i, link_class in enumerate(self.parent_link_classes):
            is_reversed = self.parent_link_reversed[i]
            parent_hub_field = "hub_out" if is_reversed else "hub_in"
            link_path = f"{hub_paths[-1]}__{link_class.__name__.lower()}"
            parent_link_strings.append(link_path)
            hub_paths.append(f"{link_path}__{parent_hub_field}")
        return hub_paths, parent_link_strings

    def _get_parent_link_filters(
        self, reference_date: datetime.datetime, parent_link_strings: list[str]
    ) -> dict[str, datetime.datetime]:
        parent_link_filters = {}
        for parent_link_string in parent_link_strings:
            parent_link_filters[parent_link_string + "__state_date_end__gt"] = (
                reference_date
            )
            parent_link_filters[parent_link_string + "__state_date_start__lte"] = (
                reference_date
            )
        return parent_link_filters


class AggregationMixin:
    field: str
    satellite_class: type[MontrekSatelliteBaseABC]

    def _annotate_sum(self, query: QuerySet) -> QuerySet:
        return query.annotate(
            **{
                self.field + "agg": Func(self.field + "sub", function="Sum"),
            }
        ).values(self.field + "agg")

    def _annotate_string_concat(self, query: QuerySet, separator: str) -> QuerySet:
        func = get_string_concat_function(separator)
        field_type = CharField
        return query.annotate(
            **{
                self.field
                + "agg": Cast(
                    func(Cast(self.field + "sub", field_type())),
                    field_type(),
                )
            }
        ).values(self.field + "agg")

    def _annotate_json_agg(self, query: QuerySet) -> QuerySet:
        func = get_json_agg_function()
        return (
            query.filter(**{self.field + "sub__isnull": False})
            .annotate(
                **{
                    self.field
                    + "agg": Cast(
                        func(self.field + "sub"),
                        CharField(),
                    )
                }
            )
            .values(self.field + "agg")
        )

    def _annotate_latest(self, query: QuerySet) -> QuerySet:
        if self.satellite_class.is_timeseries:
            return query.order_by("-hub_value_date__value_date_list__value_date")[:1]
        return query.order_by(f"{self.field}sub")[:1]

    def _annotate_mean(self, query: QuerySet) -> QuerySet:
        return query.annotate(
            **{
                self.field
                + "agg": Func(
                    self.field + "sub", function="Avg", output_field=FloatField()
                ),
            }
        ).values(self.field + "agg")

    def _annotate_max(self, query: QuerySet) -> QuerySet:
        return self._annotate_extremum(query, "Max")

    def _annotate_min(self, query: QuerySet) -> QuerySet:
        return self._annotate_extremum(query, "Min")

    def _annotate_extremum(self, query: QuerySet, function: str) -> QuerySet:
        # Keeps the satellite field's type, so MAX of a date is a date.
        return query.annotate(
            **{self.field + "agg": Func(self.field + "sub", function=function)}
        ).values(self.field + "agg")

    def _annotate_count(self, query: QuerySet) -> QuerySet:
        return query.annotate(
            **{
                self.field
                + "agg": Func(
                    self.field + "sub", function="Count", output_field=IntegerField()
                ),
            }
        ).values(self.field + "agg")

    def _annotate_all(self, query: QuerySet) -> QuerySet:
        # Map each value to 1 (truthy) or 0 (falsy), then take MIN across all rows.
        # MIN = 1 iff every value was truthy → True; any falsy value → MIN = 0 → False.
        # Only explicit False/0 is treated as falsy. NULL (no matching satellite, e.g.
        # excluded by a CrossSatelliteFilter) is skipped, consistent with how SQL
        # aggregates handle NULL (they ignore NULL values).
        # A separate Q is used instead of __in=[False, 0] to avoid type-coercion errors
        # when the field is e.g. IntegerField (which rejects "").
        falsy_condition = Q(**{f"{self.field}sub": False})
        min_field = f"{self.field}_all_min"
        return (
            query.annotate(
                **{
                    min_field: Func(
                        Case(
                            When(
                                **{f"{self.field}sub__isnull": True},
                                then=Value(None, output_field=IntegerField()),
                            ),
                            When(falsy_condition, then=Value(0)),
                            default=Value(1),
                            output_field=IntegerField(),
                        ),
                        function="Min",
                    )
                }
            )
            .annotate(
                **{
                    self.field
                    + "agg": Case(
                        When(
                            **{f"{min_field}__isnull": True},
                            then=Value(None, output_field=BooleanField()),
                        ),
                        When(**{min_field: 0}, then=Value(False)),
                        default=Value(True),
                        output_field=BooleanField(),
                    )
                }
            )
            .values(self.field + "agg")
        )


class LinkedHubIdSubqueryBuilder(
    SubqueryBuilder, MultipleLinksCheckMixin, AggregationMixin
):
    """Annotates the hub_out_id (or hub_in_id for reversed links) directly from
    the link table, without requiring a satellite record on the linked hub.

    Supports parent_link_classes to traverse intermediate links before reaching
    the target link, mirroring the mechanism in LinkedSatelliteSubqueryBuilderBase.
    Many-to-many scenarios return a JSON array string; one-to-one returns a scalar.
    """

    field_type = models.IntegerField(null=True, blank=True)

    def __init__(
        self,
        link_class: type[MontrekLinkABC],
        reversed_link: bool = False,
        parent_link_classes: tuple[type[MontrekLinkABC], ...] = (),
        parent_link_reversed: tuple[bool, ...] | list[bool] | None = None,
    ):
        self.link_class = link_class
        self.reversed_link = reversed_link
        self.parent_link_classes = parent_link_classes
        if parent_link_reversed is None:
            parent_link_reversed = [reversed_link for _ in parent_link_classes]
        self.parent_link_reversed = parent_link_reversed
        self.field = "hub_out" if self.reversed_link else "hub_in"
        self.to_field = "hub_in" if self.reversed_link else "hub_out"

    def build(
        self,
        reference_date: datetime.datetime,
        queryset: QuerySet | None = None,
    ) -> Subquery:
        value_field = "hub_in_id" if self.reversed_link else "hub_out_id"
        hub_db_field_name, parent_link_strings = (
            self._get_parent_db_name_und_link_string(self.field)
        )
        parent_link_filters = self._get_parent_link_filters(
            reference_date, parent_link_strings
        )
        qs = self.link_class.objects.filter(
            Q(
                **{
                    hub_db_field_name: OuterRef("hub"),
                    "state_date_start__lte": reference_date,
                    "state_date_end__gt": reference_date,
                }
            )
            & Q(
                **{
                    f"{hub_db_field_name}__state_date_start__lte": reference_date,
                    f"{hub_db_field_name}__state_date_end__gt": reference_date,
                }
            )
            & Q(**parent_link_filters)
        )
        if not self._is_multiple_allowed(self.to_field):
            return Subquery(qs.values(value_field)[:1])

        func = get_json_agg_function()
        agg_qs = (
            qs.filter(**{f"{value_field}__isnull": False})
            .values(hub_db_field_name)
            .annotate(_hub_id_agg=Cast(func(value_field), CharField()))
            .values("_hub_id_agg")[:1]
        )
        return Subquery(agg_qs)


class LinkedHubCountSubqueryBuilder(SubqueryBuilder):
    """Annotates how many hubs are linked to the outer row's hub via link_class.

    Counts from the link table, so a linked hub is counted whether or not it
    has any satellite - unlike add_linked_satellites_field_annotations with
    agg_func="count", which only sees the hubs that carry the counted
    satellite. reversed_link follows LinkedHubIdSubqueryBuilder: False counts
    the hub_out side, True counts the hub_in side.

    By default every validly linked hub is counted. To count only the linked
    hubs that have a hub value date at a certain value date, pass either
    ``value_date_filter`` (lookups relative to the linked hub's HubValueDate,
    e.g. ``{"value_date_list__value_date": some_date}``) or
    ``per_value_date=True`` (the value date of the outer row).
    """

    field_type = models.IntegerField(null=True, blank=True)

    def __init__(
        self,
        link_class: type[MontrekLinkABC],
        reversed_link: bool = False,
        *,
        value_date_filter: dict[str, Any] | None = None,
        per_value_date: bool = False,
    ):
        if value_date_filter and per_value_date:
            raise ValueError(
                "'value_date_filter' and 'per_value_date' are mutually exclusive"
            )
        self.link_class = link_class
        self.outer_field = "hub_out" if reversed_link else "hub_in"
        self.counted_field = "hub_in" if reversed_link else "hub_out"
        self.value_date_filter = value_date_filter
        self.per_value_date = per_value_date

    def build(
        self,
        reference_date: datetime.datetime,
        queryset: QuerySet | None = None,
    ) -> Subquery:
        filters: dict[str, Any] = {
            self.outer_field: OuterRef("hub"),
            "state_date_start__lte": reference_date,
            "state_date_end__gt": reference_date,
            f"{self.counted_field}__state_date_start__lte": reference_date,
            f"{self.counted_field}__state_date_end__gt": reference_date,
        }
        hub_value_date_path = f"{self.counted_field}__hub_value_date"
        if self.value_date_filter:
            for lookup, value in self.value_date_filter.items():
                filters[f"{hub_value_date_path}__{lookup}"] = value
        elif self.per_value_date:
            filters[f"{hub_value_date_path}__value_date_list"] = OuterRef(
                "value_date_list"
            )
        # DISTINCT: joining the hub value dates must not count a hub twice.
        count_qs = (
            self.link_class.objects.filter(**filters)
            .annotate(
                _linked_hub_count=Func(
                    F(f"{self.counted_field}_id"),
                    function="COUNT",
                    template="%(function)s(DISTINCT %(expressions)s)",
                    output_field=IntegerField(),
                )
            )
            .values("_linked_hub_count")
        )
        return Subquery(count_qs, output_field=IntegerField())


class LinkedSatelliteSubqueryBuilderBase(
    SatelliteSubqueryBuilderABC, MultipleLinksCheckMixin, AggregationMixin
):
    # Subclasses declare which hub side is the *destination* (satellite owner)
    # and which side anchors the outer-query reference.  Used by the alias
    # optimisation to determine the correct hub fields without re-instantiating
    # a builder just for an isinstance check.
    _hub_field_to: str = ""
    _hub_field_from: str = ""

    def __init__(
        self,
        satellite_class: type[MontrekSatelliteBaseABC],
        field: str,
        link_class: type[MontrekLinkABC],
        *,
        agg_func: str = "string_concat",
        parent_link_classes: tuple[type[MontrekLinkABC], ...] = (),
        parent_link_reversed: tuple[bool, ...] | list[bool] = (),
        link_satellite_filter: dict[str, object] | Q | None = None,
        cross_satellite_filters: tuple[CrossSatelliteFilter, ...] = (),
        separator: str = ";",
        value_date_scope_path: str = "",
        link_hub_value_date_filter: dict[str, object] | None = None,
    ):
        super().__init__(satellite_class)
        self.field = field
        # Accept either plain filter kwargs or a Q object (needed for
        # negations/OR conditions); normalise to Q for uniform handling.
        if link_satellite_filter is None:
            link_satellite_filter = Q()
        elif not isinstance(link_satellite_filter, Q):
            link_satellite_filter = Q(**link_satellite_filter)
        link_hub_value_date_filter = (
            {} if link_hub_value_date_filter is None else link_hub_value_date_filter
        )

        if link_class.link_type == LinkTypeEnum.NONE:
            raise TypeError(f"{link_class.__name__} must inherit from valid LinkClass!")
        self.link_class = link_class
        self.link_db_name = link_class.__name__.lower()
        self.agg_func = LinkAggFunctionEnum(agg_func)
        self.separator = separator

        self.parent_link_classes = parent_link_classes
        self.parent_link_reversed = parent_link_reversed
        self.link_satellite_filter = link_satellite_filter
        self.cross_satellite_filters = cross_satellite_filters
        self._check_cross_satellite_filters()
        self.value_date_scope_path = value_date_scope_path
        self.link_hub_value_date_filter = link_hub_value_date_filter

    def _check_cross_satellite_filters(self) -> None:
        for csf in self.cross_satellite_filters:
            if csf.parent_link_level is None:
                continue
            if self.satellite_class.is_timeseries:
                # The timeseries link traversal starts from the linked hub's
                # HubValueDate and does not walk the parent link chain.
                raise NotImplementedError(
                    "CrossSatelliteFilter.parent_link_level is not supported for "
                    f"timeseries satellite {self.satellite_class.__name__}"
                )
            if not 0 <= csf.parent_link_level <= len(self.parent_link_classes):
                raise ValueError(
                    f"CrossSatelliteFilter.parent_link_level must be between 0 and "
                    f"{len(self.parent_link_classes)}, got {csf.parent_link_level}"
                )

    def get_link_query(
        self, hub_field: str, reference_date: datetime.datetime, outer_ref: str = "hub"
    ) -> QuerySet:
        hub_paths, parent_link_strings = self._get_parent_chain_paths(hub_field)
        hub_db_field_name = hub_paths[-1]
        parent_link_filters = self._get_parent_link_filters(
            reference_date, parent_link_strings
        )
        # Must come after the parent link filters within the same filter() call
        # so the OuterRef paths reuse their joins and stay correlated to the
        # traversed link row.
        parent_chain_cross_filter = Q(
            *(
                self._build_cross_satellite_exists(
                    csf, hub_paths[csf.parent_link_level], reference_date
                )
                for csf in self.cross_satellite_filters
                if csf.parent_link_level is not None
            )
        )
        # Plain hub-level links carry no value_date of their own, so without this
        # the link traversal matches every linked hub ever connected (across all
        # value dates). value_date_scope_path points (relative to link_class) at
        # a HubValueDate-derived relation whose value_date_list must match the
        # outer row's, restricting the traversal to hubs active on that date.
        value_date_scope = Q()
        if self.value_date_scope_path:
            value_date_scope = Q(
                **{
                    f"{self.value_date_scope_path}__value_date_list": OuterRef(
                        "value_date_list"
                    )
                }
            )
        return self.link_class.objects.filter(
            Q(
                **self.subquery_filter(
                    reference_date,
                    lookup_field=hub_db_field_name,
                    outer_ref=outer_ref,
                )
            )
            & Q(
                **{
                    f"{hub_db_field_name}__state_date_start__lte": reference_date,
                    f"{hub_db_field_name}__state_date_end__gt": reference_date,
                }
            )
            & Q(**parent_link_filters)
            & parent_chain_cross_filter
            & value_date_scope
        )

    def get_link_hub_value_date_query(
        self, hub_field: str, reference_date: datetime.datetime
    ) -> QuerySet:
        ts_satellite_class = cast(
            type[MontrekTimeSeriesSatelliteABC], self.satellite_class
        )
        hub_value_date_class = cast(
            type[HubValueDate], ts_satellite_class.hub_value_date.field.related_model
        )

        # By default the linked HVD must share the outer row's value_date_list,
        # i.e. the linked satellite is read at the same value date as the outer
        # row. link_hub_value_date_filter overrides this with an explicit
        # filter (e.g. a fixed/previous value date), decoupling the linked
        # satellite's value date from the outer row's.
        if self.link_hub_value_date_filter:
            value_date_list_filter = Q(**self.link_hub_value_date_filter)
        else:
            value_date_list_filter = Q(value_date_list=OuterRef("value_date_list"))

        return hub_value_date_class.objects.filter(
            Q(**{f"hub__{self.link_db_name}__state_date_end__gt": reference_date})
            & Q(**{f"hub__{self.link_db_name}__state_date_start__lte": reference_date})
            & value_date_list_filter
            & Q(**{f"hub__{self.link_db_name}__{hub_field}": OuterRef("hub")})
            & Q(
                **{
                    "hub__state_date_start__lte": reference_date,
                    "hub__state_date_end__gt": reference_date,
                }
            ),
        )

    def _build_cross_satellite_filter(self, reference_date: datetime.datetime) -> Q:
        """Build the filter for the fetched satellite from all cross satellite
        filters anchored at the fetched hub. Filters anchored along the parent
        link chain are applied in :meth:`get_link_query` instead."""
        hub_path = (
            "hub_value_date__hub"
            if self.satellite_class.is_timeseries
            else "hub_entity"
        )
        return Q(
            *(
                self._build_cross_satellite_exists(csf, hub_path, reference_date)
                for csf in self.cross_satellite_filters
                if csf.parent_link_level is None
            )
        )

    @staticmethod
    def _build_cross_satellite_exists(
        csf: CrossSatelliteFilter,
        anchor_hub_path: str,
        reference_date: datetime.datetime,
    ) -> Exists:
        """Return an EXISTS clause checking that the hub at ``anchor_hub_path``
        of the outer query has a valid cross satellite matching
        ``csf.filter_dict``, either directly or via a valid ``csf.link_class``.

        EXISTS (instead of joins) keeps one row per outer row, even if several
        cross hubs match."""
        # TS satellites are not directly reachable from the hub; HubForeignKey
        # sets related_name="hub_value_date" on all hub-value-date models, so
        # the path is hub → hub_value_date → satellite.
        sat_hub_field = (
            "hub_value_date__hub"
            if getattr(csf.satellite_class, "is_timeseries", False)
            else "hub_entity"
        )
        validity = {
            "state_date_start__lte": reference_date,
            "state_date_end__gt": reference_date,
        }
        if csf.link_class is None:
            return Exists(
                csf.satellite_class.objects.filter(
                    **{sat_hub_field: OuterRef(anchor_hub_path)},
                    **validity,
                    **csf.filter_dict,
                )
            )

        anchor_field = "hub_out" if csf.reversed_link else "hub_in"
        cross_field = "hub_in" if csf.reversed_link else "hub_out"
        cross_sat_qs = csf.satellite_class.objects.filter(
            **{sat_hub_field: OuterRef(cross_field)},
            **validity,
            **csf.filter_dict,
        )
        return Exists(
            csf.link_class.objects.filter(
                Exists(cross_sat_qs),
                **{anchor_field: OuterRef(anchor_hub_path)},
                **validity,
                **{f"{cross_field}__{key}": value for key, value in validity.items()},
            )
        )

    def _link_hubs_and_get_subquery(
        self,
        hub_field_to: str,
        hub_field_from: str,
        reference_date: datetime.datetime,
    ) -> Subquery:
        sat_query = self.satellite_class.objects.filter(
            self.link_satellite_filter,
            self._build_cross_satellite_filter(reference_date),
            **self.subquery_filter(
                reference_date,
                lookup_field="hub_entity",
                outer_ref=hub_field_to,
            ),
        ).values(self.field)
        query = (
            self.get_link_query(hub_field_from, reference_date)
            .annotate(**{self.field + "sub": Subquery(sat_query)})
            .values(self.field + "sub")
        )
        query = self._annotate_agg_field(hub_field_to, query)
        return Subquery(query)

    def _link_hubs_and_get_ts_subquery(
        self, hub_field_to: str, hub_field_from: str, reference_date: datetime.datetime
    ) -> Subquery:
        query = (
            self.get_link_hub_value_date_query(hub_field_from, reference_date)
            .annotate(
                **self._annotate_ts_satellite_dict(
                    hub_field_to, reference_date, "pk", "hub_value_date"
                )
            )
            .values(self.field + "sub")
        )
        query = self._annotate_agg_field(hub_field_to, query)
        return Subquery(query)

    def _link_hubs_and_get_ts_sum_subquery(
        self, hub_field_to: str, hub_field_from: str, reference_date: datetime.datetime
    ) -> Subquery:
        query = self.get_link_query(hub_field_from, reference_date)
        query, value_date_filter = self._apply_ts_satellite_value_date_filter(
            query, "hub_value_date"
        )
        query = query.annotate(
            **self._annotate_ts_satellite_dict(
                hub_field_to,
                reference_date,
                hub_field_to,
                "hub_value_date__hub",
                value_date_filter=value_date_filter,
            )
        ).values(self.field + "sub")
        query = self._annotate_sum(query)
        return Subquery(query)

    def _apply_ts_satellite_value_date_filter(
        self, query: QuerySet, lookup_prefix: str
    ) -> tuple[QuerySet, dict]:
        """Build a filter restricting a linked TS satellite to a single,
        explicit value date, anchored at ``lookup_prefix__value_date_list``.

        Without ``link_hub_value_date_filter``, summing/latest-picking a
        linked TS satellite across hubs aggregates across all value dates
        ever recorded for each linked hub (existing behaviour, left
        unchanged). When ``link_hub_value_date_filter`` is given, it pins the
        aggregation to one explicit value date instead, decoupling it from
        both the outer row's value date and the linked satellite's full
        history.
        """
        if not self.link_hub_value_date_filter:
            return query, {}

        value_date_filter = {
            f"{lookup_prefix}__{key}": value
            for key, value in self.link_hub_value_date_filter.items()
        }
        return query, value_date_filter

    def _annotate_ts_satellite_dict(
        self,
        hub_field_to: str,
        reference_date: datetime.datetime,
        outer_ref_field: str,
        lookup_field: str,
        value_date_filter: dict[str, object] | None = None,
    ) -> dict:
        sat_qs = self.satellite_class.objects.filter(
            Q(
                **self.subquery_filter(
                    reference_date,
                    lookup_field=lookup_field,
                    outer_ref=outer_ref_field,
                )
            ),
            self.link_satellite_filter,
            self._build_cross_satellite_filter(reference_date),
            Q(**(value_date_filter or {})),
        )
        if self.agg_func == LinkAggFunctionEnum.JSON_AGG:
            # For json_agg the outer _annotate_agg_field already builds the JSON
            # array across linked hubs.  Applying JSON_AGG here on the inner
            # satellite records would produce a double-wrapped result like
            # [["value"]] instead of ["value"].  Use a scalar subquery instead.
            inner_qs = sat_qs.values(self.field)[:1]
        else:
            inner_qs = self._annotate_agg_field(
                hub_field_to,
                sat_qs.annotate(**{self.field + "sub": F(self.field)}).values(
                    self.field
                ),
            )
        inner_subquery: Subquery | NullIf = Subquery(inner_qs)
        # COUNT returns 0 (not NULL) for empty sets, unlike other aggregates.
        # The outer COUNT in _link_hubs_and_get_ts_subquery relies on NULL to
        # skip HVDs with no matching satellites, so convert 0 → NULL here.
        if self.agg_func == LinkAggFunctionEnum.COUNT:
            inner_subquery = NullIf(inner_subquery, Value(0))
        return {self.field + "sub": inner_subquery}

    def _annotate_agg_field(self, hub_field_to: str, query: QuerySet) -> QuerySet:
        if not self._is_multiple_allowed(hub_field_to):
            return query
        annotators = {
            LinkAggFunctionEnum.SUM: lambda q: self._annotate_sum(q),
            LinkAggFunctionEnum.SUM_VALUE_DATE: lambda q: self._annotate_sum(q),
            LinkAggFunctionEnum.STRING_CONCAT: lambda q: self._annotate_string_concat(
                q, self.separator
            ),
            LinkAggFunctionEnum.JSON_AGG: lambda q: self._annotate_json_agg(q),
            LinkAggFunctionEnum.LATEST: lambda q: self._annotate_latest(q),
            LinkAggFunctionEnum.MEAN: lambda q: self._annotate_mean(q),
            LinkAggFunctionEnum.MAX: lambda q: self._annotate_max(q),
            LinkAggFunctionEnum.MIN: lambda q: self._annotate_min(q),
            LinkAggFunctionEnum.COUNT: lambda q: self._annotate_count(q),
            LinkAggFunctionEnum.ALL: lambda q: self._annotate_all(q),
        }
        if self.agg_func not in annotators:
            raise NotImplementedError(
                f"Aggregation function {self.agg_func} is not implemented!"
            )
        return annotators[self.agg_func](query)

    def _build_scalar_alias(
        self,
        hub_field_to: str,
        hub_field_from: str,
        reference_date: datetime.datetime,
    ) -> Subquery:
        """Return a scalar subquery that resolves to the linked satellite's pk.

        Mirrors :meth:`_link_hubs_and_get_subquery` but returns ``pk`` instead
        of a field value so the result can be stored as a queryset alias and
        reused by multiple cheap single-column field projections.

        Only valid for scalar (non-multiple), non-timeseries links.
        """
        sat_pk_qs = self.satellite_class.objects.filter(
            self.link_satellite_filter,
            self._build_cross_satellite_filter(reference_date),
            **self.subquery_filter(
                reference_date,
                lookup_field="hub_entity",
                outer_ref=hub_field_to,
            ),
        ).values("pk")[:1]
        return Subquery(
            self.get_link_query(hub_field_from, reference_date)
            .annotate(_lsat_pk=Subquery(sat_pk_qs))
            .values("_lsat_pk")[:1]
        )

    def _build_ts_scalar_alias(
        self,
        hub_field_from: str,
        reference_date: datetime.datetime,
    ) -> Subquery:
        """Return a scalar subquery that resolves to the linked TS satellite's pk.

        Mirrors :meth:`_build_scalar_alias` for timeseries satellites.  Instead
        of navigating the link table directly, it starts from the linked hub's
        ``HubValueDate`` at the **same value date** as the outer row (via
        :meth:`get_link_hub_value_date_query`), then finds the TS satellite on
        that ``HubValueDate`` with valid state dates and returns its pk.

        Only valid for scalar (non-multiple), timeseries links.
        """
        sat_pk_qs = self.satellite_class.objects.filter(
            self.link_satellite_filter,
            self._build_cross_satellite_filter(reference_date),
            **self.subquery_filter(
                reference_date,
                lookup_field="hub_value_date",
                outer_ref="pk",
            ),
        ).values("pk")[:1]
        return Subquery(
            self.get_link_hub_value_date_query(hub_field_from, reference_date)
            .annotate(_lsat_pk=Subquery(sat_pk_qs))
            .values("_lsat_pk")[:1]
        )

    def _get_subquery(
        self, hub_a: str, hub_b: str, reference_date: datetime.datetime
    ) -> Subquery:
        if self.satellite_class.is_timeseries:
            if self.agg_func in [LinkAggFunctionEnum.SUM, LinkAggFunctionEnum.LATEST]:
                return self._link_hubs_and_get_ts_sum_subquery(
                    hub_a, hub_b, reference_date
                )
            return self._link_hubs_and_get_ts_subquery(hub_a, hub_b, reference_date)
        return self._link_hubs_and_get_subquery(hub_a, hub_b, reference_date)

    def supports_join(self) -> bool:
        """Whether the scalar linked satellite can be joined instead of being
        looked up per field; mirrors :meth:`_build_scalar_alias` and
        :meth:`_build_ts_scalar_alias`, which stay in use otherwise."""
        if self.cross_satellite_filters or self.value_date_scope_path:
            return False
        if not is_plain_column_filter(self.satellite_class, self.link_satellite_filter):
            return False
        if not self.satellite_class.is_timeseries:
            return True
        # The timeseries lookup does not follow parent links.
        if self.parent_link_classes:
            return False
        hub_value_date_class = self._hub_value_date_class()
        return is_plain_column_filter(
            hub_value_date_class, Q(**self.link_hub_value_date_filter)
        )

    def build_aliases(
        self, alias_name: str, reference_date: datetime.datetime
    ) -> dict[str, Subquery | FilteredRelation]:
        if not self.supports_join():
            return super().build_aliases(alias_name, reference_date)
        return self._join_aliases(alias_name, reference_date)

    def build_subquery(self, alias_name: str, field: str) -> Subquery | F:
        if self.supports_join():
            return F(f"{alias_name}__{field}")
        return super().build_subquery(alias_name, field)

    def _join_aliases(
        self, alias_name: str, reference_date: datetime.datetime
    ) -> dict[str, Subquery | FilteredRelation]:
        """One LEFT OUTER JOIN per hop from the outer HubValueDate row to the
        linked satellite, each restricted to rows valid at reference_date:
        parent links (from the outer hub inwards), the link, and the satellite.
        A timeseries satellite additionally goes through the linked hub and its
        HubValueDate at the outer row's value date.
        """
        aliases: dict[str, Subquery | FilteredRelation] = {}
        path = "hub"
        for index in reversed(range(len(self.parent_link_classes))):
            parent_link_class = self.parent_link_classes[index]
            outer_side = "hub_out" if self.parent_link_reversed[index] else "hub_in"
            inner_side = "hub_in" if outer_side == "hub_out" else "hub_out"
            relation = (
                f"{path}__{self._related_query_name(parent_link_class, outer_side)}"
            )
            parent_alias = f"{alias_name}_parent{index}"
            aliases[parent_alias] = FilteredRelation(
                relation, condition=state_valid_q(relation, reference_date)
            )
            path = f"{parent_alias}__{inner_side}"

        relation = (
            f"{path}__{self._related_query_name(self.link_class, self._hub_field_from)}"
        )
        link_alias = f"{alias_name}_link"
        aliases[link_alias] = FilteredRelation(
            relation, condition=state_valid_q(relation, reference_date)
        )
        path = f"{link_alias}__{self._hub_field_to}"

        if self.satellite_class.is_timeseries:
            hub_alias = f"{alias_name}_hub"
            aliases[hub_alias] = FilteredRelation(
                path, condition=state_valid_q(path, reference_date)
            )
            hub_value_date_class = self._hub_value_date_class()
            relation = (
                f"{hub_alias}__{self._related_query_name(hub_value_date_class, 'hub')}"
            )
            if self.link_hub_value_date_filter:
                value_date_condition = prefix_q(
                    Q(**self.link_hub_value_date_filter), relation
                )
            else:
                value_date_condition = Q(
                    **{f"{relation}__value_date_list": F("value_date_list")}
                )
            hub_value_date_alias = f"{alias_name}_hvd"
            aliases[hub_value_date_alias] = FilteredRelation(
                relation, condition=value_date_condition
            )
            path = hub_value_date_alias
            satellite_field = "hub_value_date"
        else:
            satellite_field = "hub_entity"

        relation = (
            f"{path}__{self._related_query_name(self.satellite_class, satellite_field)}"
        )
        aliases[alias_name] = FilteredRelation(
            relation,
            condition=state_valid_q(relation, reference_date)
            & prefix_q(self.link_satellite_filter, relation),
        )
        return aliases

    def _hub_value_date_class(self) -> type[models.Model]:
        return self._related_model(self.satellite_class, "hub_value_date")

    @staticmethod
    def _related_model(
        model: type[models.Model], field_name: str
    ) -> type[models.Model]:
        """Model that ``model.field_name`` points to."""
        return cast(type[models.Model], model._meta.get_field(field_name).related_model)

    @staticmethod
    def _related_query_name(model: type[models.Model], field_name: str) -> str:
        """Name of the reverse relation of ``model.field_name``."""
        return cast(
            models.ForeignKey, model._meta.get_field(field_name)
        ).related_query_name()


class LinkedSatelliteSubqueryBuilder(LinkedSatelliteSubqueryBuilderBase):
    _hub_field_to: str = "hub_out"
    _hub_field_from: str = "hub_in"

    def build(
        self,
        reference_date: datetime.datetime,
        queryset: QuerySet | None = None,
    ) -> Subquery:
        return self._get_subquery("hub_out", "hub_in", reference_date)

    def build_alias(self, reference_date: datetime.datetime) -> Subquery:
        if self.satellite_class.is_timeseries:
            return self._build_ts_scalar_alias("hub_in", reference_date)
        return self._build_scalar_alias("hub_out", "hub_in", reference_date)


class ReverseLinkedSatelliteSubqueryBuilder(LinkedSatelliteSubqueryBuilderBase):
    _hub_field_to: str = "hub_in"
    _hub_field_from: str = "hub_out"

    def build(
        self,
        reference_date: datetime.datetime,
        queryset: QuerySet | None = None,
    ) -> Subquery:
        return self._get_subquery("hub_in", "hub_out", reference_date)

    def build_alias(self, reference_date: datetime.datetime) -> Subquery:
        if self.satellite_class.is_timeseries:
            return self._build_ts_scalar_alias("hub_out", reference_date)
        return self._build_scalar_alias("hub_in", "hub_out", reference_date)


@dataclass
class LinkedHubJsonField:
    """Describes one extra field paired into a combined JSON object alongside
    the primary TS satellite field of a LinkedHubPairedJsonSubqueryBuilder.

    link_class connects the extra satellite's hub to the primary satellite's
    hub (the one identified by the outer HubValueDate row's `hub`). Mirrors
    LinkedHubIdSubqueryBuilder: reversed_link=False means the extra satellite
    sits on link_class.hub_out (so the primary hub is reached via hub_in),
    reversed_link=True means it sits on hub_in (primary hub via hub_out).
    """

    output_key: str
    satellite_class: type[MontrekSatelliteABC]
    field: str
    link_class: type[MontrekLinkABC]
    reversed_link: bool = False

    def hub_lookup_path(self) -> str:
        link_db_name = self.link_class.__name__.lower()
        anchor_hub_field = "hub_out" if self.reversed_link else "hub_in"
        return f"{link_db_name}__{anchor_hub_field}"


class LinkedHubPairedJsonSubqueryBuilder(LinkedSatelliteSubqueryBuilderBase):
    """Builds a JSON array of paired objects, one per linked HubValueDate row,
    combining primary TS satellite fields with fields fetched from other
    linked hubs (extra_json_fields).

    Independently JSON_AGG-ing each field and re-pairing them positionally
    (e.g. via zip()) is unreliable: nothing guarantees the database returns
    both aggregates in the same row order. This builder instead constructs
    the {field: ..., extra_key: ...} object at the SQL row level, so pairing
    is guaranteed by construction.
    """

    def __init__(
        self,
        satellite_class: type,
        fields: str | list[str],
        link_class: type[MontrekLinkABC],
        extra_json_fields: tuple[LinkedHubJsonField, ...],
        *,
        reversed_link: bool = False,
        **kwargs,
    ):
        if not getattr(satellite_class, "is_timeseries", False):
            raise TypeError(
                f"{type(self).__name__} requires a timeseries satellite_class; got {satellite_class.__name__} --> Please contact Christoph and we will fix this"
            )
        self.fields = [fields] if isinstance(fields, str) else list(fields)
        if not self.fields:
            raise ValueError(f"{type(self).__name__} requires at least one field name")
        super().__init__(satellite_class, self.fields[0], link_class, **kwargs)
        self.extra_json_fields = extra_json_fields
        self._hub_field_to = "hub_in" if reversed_link else "hub_out"
        self._hub_field_from = "hub_out" if reversed_link else "hub_in"

    def _build_primary_field_subquery(
        self, field: str, reference_date: datetime.datetime
    ) -> Subquery:
        return Subquery(
            self.satellite_class.objects.filter(
                Q(
                    **self.subquery_filter(
                        reference_date,
                        lookup_field="hub_value_date",
                        outer_ref="pk",
                    )
                ),
                self.link_satellite_filter,
                self._build_cross_satellite_filter(reference_date),
            ).values(field)[:1]
        )

    def _build_extra_field_subquery(
        self, json_field: LinkedHubJsonField, reference_date: datetime.datetime
    ) -> Subquery:
        if json_field.link_class.link_type == LinkTypeEnum.NONE:
            raise TypeError(
                f"{json_field.link_class.__name__} must inherit from valid LinkClass!"
            )
        return Subquery(
            json_field.satellite_class.objects.filter(
                **{f"hub_entity__{json_field.hub_lookup_path()}": OuterRef("hub")},
                hub_entity__state_date_start__lte=reference_date,
                hub_entity__state_date_end__gt=reference_date,
                state_date_start__lte=reference_date,
                state_date_end__gt=reference_date,
            ).values(json_field.field)[:1]
        )

    def build(
        self, reference_date: datetime.datetime, queryset: QuerySet | None = None
    ) -> Subquery:
        _ = queryset
        rows = self.get_link_hub_value_date_query(
            self._hub_field_from, reference_date
        ).annotate(
            **{
                f_name: self._build_primary_field_subquery(f_name, reference_date)
                for f_name in self.fields
            },
            **{
                json_field.output_key: self._build_extra_field_subquery(
                    json_field, reference_date
                )
                for json_field in self.extra_json_fields
            },
        )

        non_null = Q()
        for json_field in self.extra_json_fields:
            non_null &= Q(**{f"{json_field.output_key}__isnull": False})

        json_object_kwargs = {f_name: F(f_name) for f_name in self.fields}
        json_object_kwargs.update(
            {jf.output_key: F(jf.output_key) for jf in self.extra_json_fields}
        )

        agg_func = get_json_agg_function()
        query = (
            rows.filter(non_null)
            .annotate(_paired_json=JSONObject(**json_object_kwargs))
            .values("_paired_json")
            .annotate(
                # Ordered by the linked hub, so the array has the same order
                # for the same data, whatever plan the database picks.
                _paired_json_agg=Cast(
                    agg_func("_paired_json", order_by=("hub", "pk")), CharField()
                )
            )
            .values("_paired_json_agg")
        )
        return Subquery(query)


class StringAgg(Func):
    function = "STRING_AGG"

    def __init__(self, *expressions, separator, **extra):
        self.template = f"{self.function}(%(expressions)s, '{separator}')"
        super().__init__(*expressions, template=self.template, **extra)


def get_string_concat_function(separator: str) -> Callable[..., Any]:
    return lambda *args, **kwargs: StringAgg(*args, separator=separator, **kwargs)


class JsonAgg(Func):
    """JSON_AGG, optionally with an ORDER BY inside the aggregate.

    Without order_by the element order is whatever the query plan produces,
    so the same data can give differently ordered arrays.
    """

    function = "JSON_AGG"
    template = "%(function)s(%(expressions)s)"
    ordered_template = "%(function)s(%(expressions)s ORDER BY %(ordering)s)"

    def __init__(self, *expressions: Any, order_by: tuple = (), **extra: Any):
        # The ordering expressions are kept as trailing source expressions so
        # that Django resolves them against the query like the aggregated one.
        self.order_by_count = len(order_by)
        super().__init__(*expressions, *order_by, **extra)

    def get_source_fields(self):
        # The sort keys only order the elements; the output type comes from
        # the aggregated expressions alone.
        source_fields = super().get_source_fields()
        if not self.order_by_count:
            return source_fields
        return source_fields[: -self.order_by_count]

    def as_sql(self, compiler, connection, **extra_context):
        if not self.order_by_count:
            return super().as_sql(compiler, connection, **extra_context)
        source_expressions = self.get_source_expressions()
        expressions = source_expressions[: -self.order_by_count]
        ordering = source_expressions[-self.order_by_count :]
        sql_parts: dict[str, list[str]] = {"expressions": [], "ordering": []}
        params: list[Any] = []
        for key, exprs in (("expressions", expressions), ("ordering", ordering)):
            for expr in exprs:
                expr_sql, expr_params = compiler.compile(expr)
                sql_parts[key].append(expr_sql)
                params.extend(expr_params)
        sql = self.ordered_template % {
            "function": self.function,
            "expressions": ", ".join(sql_parts["expressions"]),
            "ordering": ", ".join(sql_parts["ordering"]),
        }
        return sql, params


def get_json_agg_function() -> type[Func]:
    return JsonAgg


class LinkAggFunctionEnum(Enum):
    SUM = "sum"
    SUM_VALUE_DATE = "sum_value_date"
    STRING_CONCAT = "string_concat"
    JSON_AGG = "json_agg"
    LATEST = "latest"
    MEAN = "mean"
    MAX = "max"
    MIN = "min"
    COUNT = "count"
    ALL = "all"


LINK_AGG_FIELD_TYPE_MAP = {
    LinkAggFunctionEnum.SUM.value: None,
    LinkAggFunctionEnum.SUM_VALUE_DATE.value: None,
    LinkAggFunctionEnum.STRING_CONCAT.value: models.CharField,
    LinkAggFunctionEnum.JSON_AGG.value: models.CharField,
    LinkAggFunctionEnum.LATEST.value: None,
    LinkAggFunctionEnum.MEAN.value: models.FloatField,
    LinkAggFunctionEnum.MAX.value: None,
    LinkAggFunctionEnum.MIN.value: None,
    LinkAggFunctionEnum.COUNT.value: models.IntegerField,
    LinkAggFunctionEnum.ALL.value: models.BooleanField,
}
