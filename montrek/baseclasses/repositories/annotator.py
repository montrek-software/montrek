import datetime
import inspect
from collections.abc import Iterable, Sized
from dataclasses import dataclass
from typing import Any, cast
from django.core.exceptions import AppRegistryNotReady
from django.db import models
from django.db.models import ExpressionWrapper, F, Field, QuerySet, Subquery
from django.db.models.expressions import BaseExpression
from baseclasses.repositories.subquery_builder import (
    LINK_AGG_FIELD_TYPE_MAP,
    LinkedSatelliteSubqueryBuilderBase,
    SatelliteSubqueryBuilderABC,
    SubqueryBuilder,
    TSSumFieldSubqueryBuilder,
    ValueDateSubqueryBuilder,
    HubEntityIdSubqueryBuilder,
    CreatedAtSubqueryBuilder,
    CreatedBySubqueryBuilder,
    CommentSubqueryBuilder,
)
from baseclasses.models import (
    MontrekLinkABC,
    MontrekHubABC,
    MontrekSatelliteBaseABC,
)


@dataclass
class SatelliteAlias:
    alias_name: str
    subquery_builder: SatelliteSubqueryBuilderABC


@dataclass
class FieldProjection:
    field: str
    outfield: str
    satellite_alias: SatelliteAlias


@dataclass
class LinkedSatelliteAlias:
    alias_name: str
    subquery_builder: LinkedSatelliteSubqueryBuilderBase


@dataclass
class LinkedFieldProjection:
    field: str
    outfield: str
    linked_satellite_alias: LinkedSatelliteAlias


class Annotator:
    def __init__(self, hub_class: type[MontrekHubABC]):
        self.hub_class = hub_class
        self.satellite_aliases: list[SatelliteAlias] = []
        self.field_projections: list[FieldProjection] = []
        self.field_type_map: dict[str, models.Field] = self.get_raw_field_type_map()

        self.raw_annotations: dict[str, SubqueryBuilder] = self.get_raw_annotations()
        self.annotations: dict[str, SubqueryBuilder] = self.raw_annotations.copy()
        self.ts_annotations: dict[str, Subquery] = {}
        self.annotated_satellite_classes: list[type[MontrekSatelliteBaseABC]] = []
        self.annotated_linked_satellite_classes: list[type[MontrekSatelliteBaseABC]] = (
            []
        )
        self.annotated_link_classes: list[type[MontrekLinkABC]] = []
        self.linked_satellite_aliases: list[LinkedSatelliteAlias] = []
        self.linked_field_projections: list[LinkedFieldProjection] = []
        # Tracks all field names (outfields) in registration order so that
        # get_annotated_field_names preserves insertion order across annotations,
        # field_projections, and linked_field_projections.
        self._field_names_in_order: list[str] = list(self.raw_annotations.keys())

    def get_raw_annotations(self) -> dict[str, SubqueryBuilder]:
        return {
            "value_date": ValueDateSubqueryBuilder(),
            "hub_entity_id": HubEntityIdSubqueryBuilder(self.hub_class),
            "created_at": CreatedAtSubqueryBuilder(self.hub_class),
            "created_by": CreatedBySubqueryBuilder(self.hub_class),
            "comment": CommentSubqueryBuilder(self.hub_class),
        }

    def get_raw_field_type_map(self) -> dict[str, models.Field]:
        return {
            "value_date": models.DateField(),
            "hub_entity_id": models.IntegerField(),
            "created_at": models.DateTimeField(),
            "created_by": models.EmailField(),
            "comment": models.CharField(),
        }

    def subquery_builder_to_annotations(
        self,
        fields: list[str],
        satellite_class: type[MontrekSatelliteBaseABC],
        subquery_builder: type[SubqueryBuilder],
        *,
        rename_field_map: dict[str, str] | None = None,
        **kwargs,
    ):
        rename_field_map = rename_field_map or {}

        if "link_class" in kwargs:
            self._handle_linked_satellite(
                fields,
                satellite_class,
                cast(type[LinkedSatelliteSubqueryBuilderBase], subquery_builder),
                rename_field_map,
                **kwargs,
            )
            return

        ts_agg_func = kwargs.get("ts_agg_func")
        hub_satellite_filter = kwargs.get("hub_satellite_filter")
        if satellite_class.is_timeseries and ts_agg_func == "sum":
            self._handle_ts_sum_satellite(fields, satellite_class, rename_field_map)
            return

        self._handle_scalar_satellite(
            fields,
            satellite_class,
            cast(type[SatelliteSubqueryBuilderABC], subquery_builder),
            rename_field_map,
            hub_satellite_filter,
        )

    def add_annotation(
        self,
        output_name: str,
        subquery_builder: SubqueryBuilder,
        field_type: models.Field | None = None,
    ) -> None:
        """Register a hand-built subquery builder as an output field.

        Keeps annotations, field types and field order in sync so a computed
        value is treated like any satellite-derived field (data frames, view
        models, field listings) instead of only existing on the queryset.
        The field type falls back to the builder's own ``field_type``.
        """
        self.annotations[output_name] = subquery_builder
        field_type = field_type or getattr(subquery_builder, "field_type", None)
        if field_type is not None:
            self.field_type_map[output_name] = field_type
        if output_name not in self._field_names_in_order:
            self._field_names_in_order.append(output_name)

    def field_projections_to_subqueries(
        self,
    ) -> dict[str, Subquery | ExpressionWrapper | F]:
        subquery_map: dict[str, Subquery | ExpressionWrapper | F] = {}
        for field_projection in self.field_projections:
            alias_name = field_projection.satellite_alias.alias_name
            subquery_builder = field_projection.satellite_alias.subquery_builder
            field = field_projection.field
            outfield = field_projection.outfield
            subquery_map[outfield] = subquery_builder.build_subquery(alias_name, field)
        return subquery_map

    def linked_field_projections_to_subqueries(
        self,
    ) -> dict[str, Subquery | F]:
        subquery_map: dict[str, Subquery | F] = {}
        for lfp in self.linked_field_projections:
            alias_name = lfp.linked_satellite_alias.alias_name
            builder = lfp.linked_satellite_alias.subquery_builder
            subquery_map[lfp.outfield] = builder.build_subquery(alias_name, lfp.field)
        return subquery_map

    def build(
        self,
        reference_date: datetime.datetime,
        queryset: QuerySet | None = None,
    ) -> dict[str, BaseExpression | F]:
        return {
            field: (
                subquery_builder.build(reference_date, queryset=queryset)
                if "queryset" in inspect.signature(subquery_builder.build).parameters
                else subquery_builder.build(reference_date)
            )
            for field, subquery_builder in self.annotations.items()
        }

    def set_field_type(
        self, field: str, outfield: str, satellite_class: type[MontrekSatelliteBaseABC]
    ) -> None:
        field_parts = field.split("__")
        field_type = cast(Field, satellite_class._meta.get_field(field_parts[0]))
        if isinstance(field_type, models.ForeignKey):
            field_type = models.IntegerField(null=True, blank=True)
        self.field_type_map[outfield] = field_type.clone()  # type: ignore[attr-defined]  # Field.clone is missing in django-stubs

    def satellite_fields(self) -> list[Field]:
        fields = []
        for satellite_class in self.annotated_satellite_classes:
            fields.extend(satellite_class.get_value_fields())
        return fields

    def satellite_fields_names(self) -> list[object | str]:
        return [field.name for field in self.satellite_fields()]

    def get_annotated_field_names(self) -> list[str]:
        return list(self._field_names_in_order)

    def get_satellite_classes(self) -> list[type[MontrekSatelliteBaseABC]]:
        return self.annotated_satellite_classes

    def get_ts_satellite_classes(self) -> list[type[MontrekSatelliteBaseABC]]:
        return self._get_ts_satellite_classes(self.annotated_satellite_classes)

    def get_linked_satellite_classes(self) -> list[type[MontrekSatelliteBaseABC]]:
        return self.annotated_linked_satellite_classes

    def get_ts_linked_satellite_classes(self) -> list[type[MontrekSatelliteBaseABC]]:
        return self._get_ts_satellite_classes(self.annotated_linked_satellite_classes)

    def get_link_classes(self) -> list[type[MontrekLinkABC]]:
        return self.annotated_link_classes

    def add_to_annotated_satellite_classes(
        self, satellite_class: type[MontrekSatelliteBaseABC]
    ):
        try:
            related_hub_class = satellite_class.get_related_hub_class()
            if related_hub_class == self.hub_class:
                self._add_class(self.annotated_satellite_classes, satellite_class)
            else:
                self._add_class(
                    self.annotated_linked_satellite_classes, satellite_class
                )
        except AppRegistryNotReady:
            return

    def get_annotated_field_map(self) -> dict[str, models.Field]:
        return self.field_type_map

    def rename_field(self, old_field: str, new_field: str):
        if old_field in self.annotations:
            self.annotations[new_field] = self.annotations.pop(old_field)
        for field_projection in self.field_projections:
            if field_projection.outfield == old_field:
                field_projection.outfield = new_field
        for linked_field_projection in self.linked_field_projections:
            if linked_field_projection.outfield == old_field:
                linked_field_projection.outfield = new_field
        if old_field in self.field_type_map:
            self.field_type_map[new_field] = self.field_type_map.pop(old_field)
        for i, name in enumerate(self._field_names_in_order):
            if name == old_field:
                self._field_names_in_order[i] = new_field
                break

    def remove_annotations(self, field_names: Iterable[str]) -> None:
        """Drop previously registered output fields by name.

        Lets a subclass repository reuse a parent's ``set_annotations()`` and
        prune fields it never renders. A field read through a correlated
        subquery takes that subquery out of the final SELECT; a field read
        from a joined satellite saves nothing on its own, but once all fields
        of that satellite are removed, its join is no longer referenced and
        disappears. Satellite aliases whose projections are all removed stay
        registered; unreferenced ``queryset.alias()`` entries never reach the
        compiled SQL, though they are still constructed in Python.
        """
        names = {field_names} if isinstance(field_names, str) else set(field_names)
        for name in names:
            self.annotations.pop(name, None)
            self.field_type_map.pop(name, None)
        self.field_projections = [
            fp for fp in self.field_projections if fp.outfield not in names
        ]
        self.linked_field_projections = [
            lfp for lfp in self.linked_field_projections if lfp.outfield not in names
        ]
        self._field_names_in_order = [
            name for name in self._field_names_in_order if name not in names
        ]

    def has_only_static_sats(self) -> bool:
        return not (
            self.get_ts_satellite_classes() or self.get_ts_linked_satellite_classes()
        )

    def _handle_linked_satellite(
        self,
        fields: list[str],
        satellite_class: type[MontrekSatelliteBaseABC],
        subquery_builder: type[LinkedSatelliteSubqueryBuilderBase],
        rename_field_map: dict[str, str],
        **kwargs,
    ):
        link_class = kwargs["link_class"]

        self.annotated_link_classes.append(link_class)
        self.add_to_annotated_satellite_classes(satellite_class)

        # Use a probe instance to determine whether this link is scalar (one
        # satellite per hub row).  Scalar links — both static and timeseries —
        # can share a single satellite-pk alias so each additional field costs
        # only a cheap pk-lookup instead of a full link traversal.  For
        # timeseries satellites the alias is built via _build_ts_scalar_alias,
        # which matches the linked hub's HubValueDate at the same value date.
        probe_builder = subquery_builder(satellite_class, fields[0], **kwargs)
        is_scalar = not probe_builder._is_multiple_allowed(probe_builder._hub_field_to)
        agg_func = kwargs["agg_func"]

        if is_scalar:
            linked_alias = self._get_or_create_linked_satellite_alias(
                satellite_class, subquery_builder, probe_builder
            )
            for field in fields:
                outfield = rename_field_map.get(field, field)
                self.linked_field_projections.append(
                    LinkedFieldProjection(
                        field=field,
                        outfield=outfield,
                        linked_satellite_alias=linked_alias,
                    )
                )
                self.set_field_type(field, outfield, satellite_class)
                self._field_names_in_order.append(outfield)
        else:
            for field in fields:
                outfield = rename_field_map.get(field, field)
                self.annotations[outfield] = subquery_builder(
                    satellite_class, field, **kwargs
                )
                self.set_field_type(field, outfield, satellite_class)
                self._field_names_in_order.append(outfield)

                field_type = LINK_AGG_FIELD_TYPE_MAP[agg_func]

                if field_type is not None:
                    self.field_type_map[outfield] = field_type(null=True, blank=True)

    def _get_or_create_linked_satellite_alias(
        self,
        satellite_class: type[MontrekSatelliteBaseABC],
        subquery_builder_class: type[LinkedSatelliteSubqueryBuilderBase],
        probe_builder: LinkedSatelliteSubqueryBuilderBase,
    ) -> LinkedSatelliteAlias:
        """Return an existing alias if the same (satellite, link, config)
        combination has already been registered; otherwise create a new one.

        This ensures that multiple fields from the same scalar linked satellite
        share a single alias subquery rather than each building an independent
        full link traversal.
        """
        for alias in self.linked_satellite_aliases:
            b = alias.subquery_builder
            if (
                type(b) is subquery_builder_class
                and b.satellite_class is satellite_class
                and b.link_class is probe_builder.link_class
                and b.parent_link_classes == probe_builder.parent_link_classes
                and list(b.parent_link_reversed)
                == list(probe_builder.parent_link_reversed)
                and b.link_satellite_filter == probe_builder.link_satellite_filter
                and b.cross_satellite_filters == probe_builder.cross_satellite_filters
                and b.value_date_scope_path == probe_builder.value_date_scope_path
                and b.link_hub_value_date_filter
                == probe_builder.link_hub_value_date_filter
            ):
                return alias

        new_alias = LinkedSatelliteAlias(
            alias_name=self._alias_name("lsat", self.linked_satellite_aliases),
            subquery_builder=probe_builder,
        )
        self.linked_satellite_aliases.append(new_alias)
        return new_alias

    @staticmethod
    def _alias_name(prefix: str, existing: Sized) -> str:
        """Short, unique name for a satellite alias.

        Joined satellites use it as SQL table alias (plus suffixes for the
        hops of a link chain), so it must stay well below Postgres' 63
        character identifier limit, where longer names would be truncated
        into each other. It must not contain "__" either: fields are read
        as F("<alias>__<field>"), which Django splits on "__".
        Aliases are never dropped, so the position keeps the name unique.
        """
        return f"{prefix}_{len(existing)}"

    def _handle_ts_sum_satellite(
        self,
        fields: list[str],
        satellite_class: type[MontrekSatelliteBaseABC],
        rename_field_map: dict[str, str],
    ):
        self.add_to_annotated_satellite_classes(satellite_class)

        for field in fields:
            outfield = rename_field_map.get(field, field)

            self.annotations[outfield] = TSSumFieldSubqueryBuilder(
                satellite_class, field
            )
            self.set_field_type(field, outfield, satellite_class)
            self._field_names_in_order.append(outfield)

    def _handle_scalar_satellite(
        self,
        fields: list[str],
        satellite_class: type[MontrekSatelliteBaseABC],
        subquery_builder: type[SatelliteSubqueryBuilderABC],
        rename_field_map: dict[str, str],
        hub_satellite_filter: dict[str, Any] | None,
    ):
        satellite_alias = self._get_or_create_satellite_alias(
            satellite_class, subquery_builder, hub_satellite_filter
        )
        self.add_to_annotated_satellite_classes(satellite_class)

        for field in fields:
            outfield = rename_field_map.get(field, field)
            self.field_projections.append(
                FieldProjection(
                    satellite_alias=satellite_alias, field=field, outfield=outfield
                )
            )
            self.set_field_type(field, outfield, satellite_class)
            self._field_names_in_order.append(outfield)

    def _get_or_create_satellite_alias(
        self,
        satellite_class: type[MontrekSatelliteBaseABC],
        subquery_builder: type[SatelliteSubqueryBuilderABC],
        hub_satellite_filter: dict[str, Any] | None,
    ) -> SatelliteAlias:
        hub_satellite_filter = hub_satellite_filter or {}
        for existing in self.satellite_aliases:
            b = existing.subquery_builder
            if (
                type(b) is subquery_builder
                and b.satellite_class is satellite_class
                and b.hub_satellite_filter == hub_satellite_filter
            ):
                return existing

        new_alias = SatelliteAlias(
            alias_name=self._alias_name("sat", self.satellite_aliases),
            subquery_builder=subquery_builder(
                satellite_class=satellite_class,
                hub_satellite_filter=hub_satellite_filter,
            ),
        )
        self.satellite_aliases.append(new_alias)
        return new_alias

    def _add_class(
        self,
        class_list: list[type[MontrekSatelliteBaseABC]],
        sat_class: type[MontrekSatelliteBaseABC],
    ):
        if sat_class not in class_list:
            class_list.append(sat_class)

    def _get_ts_satellite_classes(
        self, satellite_classes: list[type[MontrekSatelliteBaseABC]]
    ) -> list[type[MontrekSatelliteBaseABC]]:
        return [
            satellite_class
            for satellite_class in satellite_classes
            if satellite_class.is_timeseries
        ]
