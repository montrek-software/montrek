import datetime
import logging
import warnings
from dataclasses import dataclass
from typing import Any, ClassVar, cast
from collections.abc import Callable, Collection, Iterable, Mapping

import pandas as pd
from baseclasses.dataclasses.montrek_message import MontrekMessage
from baseclasses.errors.montrek_user_error import (
    MontrekError,
    MontrekNoValidDataError,
)
from baseclasses.forms import LocalizedText
from baseclasses.models import (
    HubValueDate,
    MontrekHubABC,
    MontrekLinkABC,
    MontrekSatelliteABC,
    MontrekSatelliteBaseABC,
    MontrekTimeSeriesSatelliteABC,
)
from baseclasses.repositories.annotator import Annotator
from baseclasses.repositories.db.db_creator import DataDict, DbCreator
from baseclasses.repositories.db.db_data_frame import DbDataFrame
from baseclasses.repositories.db.db_staller import DbStaller
from baseclasses.repositories.db.db_writer import DbWriter
from baseclasses.repositories.db.hub_value_date_copy import HubValueDateCopy
from baseclasses.repositories.query_builder import QueryBuilder
from baseclasses.repositories.subquery_builder import (
    AnnotationContext,
    CrossSatelliteFilter,
    LinkedHubCountSubqueryBuilder,
    LinkedHubIdSubqueryBuilder,
    LinkedHubJsonField,
    LinkedHubPairedJsonSubqueryBuilder,
    LinkedSatelliteSubqueryBuilder,
    LinkedSatelliteSubqueryBuilderBase,
    ReverseLinkedSatelliteSubqueryBuilder,
    SatelliteSubqueryBuilder,
    SatelliteSubqueryBuilderABC,
    SubqueryBuilder,
    TSSatelliteSubqueryBuilder,
)
from baseclasses.repositories.view_model_repository import ViewModelRepository
from baseclasses.typing import SessionDataType
from baseclasses.utils import (
    DJANGO_TO_PANDAS,
    PANDAS_DATETIME_PREFIX,
    PANDAS_MIN,
    datetime_to_montrek_time,
    django_field_to_pandas_dtype,
)
from django.apps import apps
from django.core.exceptions import FieldDoesNotExist, FieldError, PermissionDenied
from django.db import models
from django.db.models import F, Q, QuerySet, Sum
from django.db.models.fields.related import ManyToManyRel
from django.utils import timezone
from django_pandas.io import read_frame

logger = logging.getLogger(__name__)

FROZEN_REFERENCE_DATE_WRITE_MESSAGE = (
    "Die Ansicht zeigt einen eingefrorenen Datenstand. "
    "In diesem Zustand können keine Daten gespeichert werden."
)
INVALID_REFERENCE_DATE_TEXT = LocalizedText(
    en="'{value}' is not a valid date for the data state (reference_date). "
    "Please use the format YYYY-MM-DD.",
    de="„{value}“ ist kein gültiges Datum für den Datenstand (reference_date). "
    "Bitte im Format JJJJ-MM-TT angeben.",
)
NO_VALID_DATA_TEXT = LocalizedText(
    en="No valid data at {date}",
    de="Keine gültigen Daten zum {date}",
)


@dataclass
class TSQueryContainer:
    queryset: QuerySet
    fields: list[str]
    satellite_class: type[MontrekTimeSeriesSatelliteABC]


class MontrekRepository:
    # Placeholder; subclasses assign their concrete hub. The cast is needed because
    # django-stubs treats abstract models as abstract classes.
    hub_class: type[MontrekHubABC] = cast(type[MontrekHubABC], MontrekHubABC)
    _link_fields_cache: ClassVar[
        dict[type[MontrekHubABC], list[tuple[type[MontrekLinkABC], list[str]]]]
    ]
    # default_order_fields: tuple[str, ...] = ("hub_id",)
    default_order_fields: tuple[str, ...] = ()
    latest_ts: bool = False
    view_model: None | type[models.Model] = None
    display_field_names: Mapping[str, str] = {}
    field_help_texts: Mapping[str, str] = {}
    consider_session_dates: bool = False

    update: bool = (
        True  # If this is true only the passed fields will be updated, otherwise empty fields will be set to None
    )

    def __init__(self, session_data: SessionDataType | None = None):
        self.annotator = Annotator(self.hub_class)
        self._ts_queryset_containers: list[TSQueryContainer] = []
        self.session_data = session_data if session_data is not None else {}
        self.messages: list[MontrekMessage] = []
        self.query_builder = QueryBuilder(
            self.annotator,
            self.session_data,
            self.latest_ts,
            self.session_start_date,
            self.session_end_date,
            messages=self.messages,
        )
        self._reference_date: datetime.datetime | None = None
        self.calculated_fields: list[str] = []
        self.linked_fields: list[str] = []
        self.set_annotations()
        self._order_fields: tuple[str, ...] | None = None
        self._db_staller: DbStaller | None = None
        self.view_model_repository = ViewModelRepository(self.view_model)

    def set_annotations(self):
        raise NotImplementedError(
            f"set_annotations is not implemented for {self.__class__.__name__}"
        )

    def set_hub_scope(self, hub_pk: int | Collection[int] | None) -> None:
        """Scope this instance's queryset to one hub, or to several, BEFORE
        annotations are built, so queryset-aware subquery builders only
        precompute data for these hubs instead of the entire table. With
        ``latest_ts`` the latest row is then only looked up among the rows of
        these hubs: filtering ``receive()`` on the hub ids afterwards gives the
        same rows, but still ranks the whole table. Callers may only use this
        when the hub pks are known to belong to this repository's own hub
        class — e.g. a detail view resolving its URL pk, a details page after
        get_hub_by_id, or ids read from a link to this hub."""
        self.query_builder.hub_scope_pk = hub_pk

    def save_db_staller(self, db_staller: DbStaller):
        self._db_staller = db_staller

    def get_db_staller(self) -> DbStaller | None:
        return self._db_staller

    def create_by_dict(self, data: DataDict) -> MontrekHubABC:
        self._debug_logging("Start create by dict")
        user_id = self._require_session_user_id()
        self._raise_for_frozen_reference_date()
        db_staller = DbStaller(self.annotator)
        db_creator = DbCreator(db_staller, user_id, strict_none_semantics=True)
        db_creator.create(data)
        db_writer = DbWriter(db_staller)
        db_writer.write()
        self.save_db_staller(db_staller)
        self.store_in_view_model(db_staller)
        self._debug_logging("End create by dict")
        if db_creator.hub is None:
            raise ValueError("DbCreator did not create or find a hub")
        return db_creator.hub

    def create_by_data_frame(self, data_frame: pd.DataFrame) -> list[MontrekHubABC]:
        self._debug_logging("raise for anonymous user")
        user_id = self._require_session_user_id()
        self._raise_for_frozen_reference_date()
        self._debug_logging("Get DbDataFrame")
        data_frame = self.skim_data_frame(data_frame)
        db_data_frame = DbDataFrame(self.annotator, user_id)
        self._debug_logging("Write to DB")
        db_data_frame.create(data_frame)
        self.messages += db_data_frame.messages
        self._debug_logging("Update view model")
        self.save_db_staller(db_data_frame.db_staller)
        self.store_in_view_model(db_data_frame.db_staller)
        self._debug_logging("Wrote data frame to DB")
        return db_data_frame.hubs

    def store_in_view_model(self, db_staller: DbStaller | None = None):
        if not self.view_model:
            return
        # The view model holds the present state for every later read; a
        # refresh from a pinned repository would write its past state there.
        self._raise_for_frozen_reference_date()

        # When storing in the view model, we want to include all data without applying filters,
        # so we explicitly set apply_filter=False.
        query = self.receive_raw(update_view_model=True, apply_filter=False)
        self.view_model_repository.store_in_view_model(
            db_staller, query, self.hub_class
        )

    @classmethod
    def generate_view_model(cls):
        if cls.view_model:
            return
        repo_instance = cls({})
        fields = repo_instance.annotator.get_annotated_field_map()
        view_model = ViewModelRepository.generate_view_model(
            module_name=cls.__module__,
            repository_name=cls.__name__,
            hub_class=cls.hub_class,
            fields=fields,
        )
        cls.view_model = view_model  # Save the model class on the class

    def receive(self, apply_filter: bool = True) -> QuerySet:
        return self.receive_raw(apply_filter, False).select_related("hub")

    def receive_by_pk(self, pk: int) -> HubValueDate:
        """The row with this hub value date pk or, if ``receive()`` does not
        return it, the row of its hub as ``receive_by_hub_pk`` chooses it. The
        table filter is not applied.

        Raises ``DoesNotExist`` for an unknown pk and for a hub the repository
        excludes, ``MontrekNoValidDataError`` for a hub that is not valid at
        the reference date."""
        hub = cast(MontrekHubABC, self.get_hub_value_date_object(pk).hub)
        rows = self.receive_for_hubs(hub.pk, apply_filter=False)
        return rows.filter(pk=pk).first() or self._current_row(hub, rows)

    def receive_by_hub_pk(self, hub_pk: int) -> HubValueDate:
        """The row of the hub on its newest date, within the session date
        range, with data at the reference date; without such a date its
        undated row. Raises as ``receive_by_pk`` does."""
        hub = self.hub_class.objects.get(pk=hub_pk)
        rows = self.receive_for_hubs(hub.pk, apply_filter=False)
        return self._current_row(hub, rows)

    def _current_row(self, hub: MontrekHubABC, rows: QuerySet) -> HubValueDate:
        latest = HubValueDateCopy.latest_rows(
            self.query_builder.hub_value_date,
            self.hub_class.objects.filter(pk=hub.pk),
            self.reference_date,
            self.query_builder.session_date_range(),
        )
        row = rows.filter(latest).order_by("-pk").first()
        if row is None and self._drops_undated_rows():
            latest_rows = self._receive_latest_rows(hub)
            row = latest_rows.filter(latest).order_by("-pk").first()
        if row is None:
            # The repository leaves out the latest row, e.g. one with static
            # fields only holds the undated row
            newest_first = F("value_date").desc(nulls_last=True)
            row = rows.order_by(newest_first, "-pk").first()
        if row is None:
            self._raise_if_hub_not_valid(hub)
            raise self.query_builder.hub_value_date.DoesNotExist(
                f"{self.__class__.__name__} returns no row for hub {hub.pk}"
            )
        return row

    def _drops_undated_rows(self) -> bool:
        """True if ``receive()`` returns the time series: it then leaves out
        the undated row of a hub with dates, even if none of them has data or
        is in the session date range."""
        return not self.latest_ts and bool(self.annotator.get_ts_satellite_classes())

    def _receive_latest_rows(self, hub: MontrekHubABC) -> QuerySet:
        """``receive_for_hubs()`` as if ``latest_ts`` was set. The reference
        date is pinned, as a view model lacks the undated row as well."""
        pinned_reference_date = self._reference_date
        self._reference_date = self.reference_date
        self.query_builder.latest_ts = True
        try:
            return self.receive_for_hubs(hub.pk, apply_filter=False)
        finally:
            self.query_builder.latest_ts = self.latest_ts
            self._reference_date = pinned_reference_date

    def _raise_if_hub_not_valid(self, hub: MontrekHubABC) -> None:
        reference_date = self._ensure_aware_datetime(self.reference_date)
        if hub.state_date_start <= reference_date < hub.state_date_end:
            return
        date = timezone.localtime(reference_date).date().isoformat()
        raise MontrekNoValidDataError(str(NO_VALID_DATA_TEXT).format(date=date))

    def receive_for_hubs(
        self, hub_pks: int | Collection[int], apply_filter: bool = True
    ) -> QuerySet:
        """``receive()`` for the given hubs of this repository's hub class,
        with the hub scope set while the queryset is built (see
        ``set_hub_scope``). Prefer it to filtering ``receive()`` on hub ids:
        the result is the same, but the latest time series rows and
        queryset-aware annotations are only computed for these hubs. The
        scope the instance had before is restored."""
        hub_pk_list = [hub_pks] if isinstance(hub_pks, int) else list(hub_pks)
        previous_scope = self.query_builder.hub_scope_pk
        self.set_hub_scope(hub_pk_list)
        try:
            queryset = self.receive(apply_filter)
        finally:
            self.set_hub_scope(previous_scope)
        # A view model is read as it is, without the scope.
        return queryset.filter(hub_id__in=hub_pk_list)

    def filter_by_linked_hub(
        self,
        queryset: QuerySet,
        link_class: type[MontrekLinkABC],
        hub: MontrekHubABC | int | Iterable[MontrekHubABC | int],
        *,
        reversed_link: bool = False,
        parent_link_classes: tuple[type[MontrekLinkABC], ...] = (),
        parent_link_reversed: tuple[bool, ...] | list[bool] | None = None,
    ) -> QuerySet:
        """Filter a queryset returned by receive() to rows linked to a specific hub.

        This is the ORM equivalent of filtering on a fund_id / hub_entity_id
        annotation that was built by LinkedSatelliteSubqueryBuilder.  Filtering
        on a Subquery annotation forces a correlated subquery per row (slow);
        this method narrows on the hub id column instead.

        The ids of the linked hubs are read first, by a query on the hub table
        alone, and the queryset is narrowed on ``hub_id IN (<ids>)``. Joining
        the link chain into the annotated queryset, or narrowing on a
        subquery, leaves the planner unable to estimate the state date
        conditions: it builds the annotations for the whole table before it
        applies the filter, so the cost grows with the history of the table
        instead of with the rows returned.

        The link_class, reversed_link and parent link conventions match those
        used in add_linked_satellites_field_annotations so the two always stay
        in sync:

            Target --link_class-- L0 --parent_link_classes[0]-- ... -- This hub

        Every link and every hub along the chain must be valid at the reference
        date. A row is returned once, however many valid chains link its hub to
        the target. The ids are read when this method is called, so the
        returned queryset does not see links created afterwards.

        Args:
            queryset:      A queryset produced by receive().
            link_class:    The link model connecting the target hub to the hub
                           next to it in the chain (this repository's hub if
                           there are no parent links, e.g. LinkOrderCustomer).
            hub:           The target hub instance, or its pk, to filter by, or
                           several of them to keep rows linked to any.
            reversed_link: True when the target hub is on hub_in of link_class
                           (mirrors the reversed_link flag used in
                           add_linked_satellites_field_annotations).
            parent_link_classes: The links between link_class and this
                           repository's hub, starting next to link_class
                           (e.g. HubA --LinkHubAHubC-- HubC --LinkHubCHubD--
                           HubD: link_class=LinkHubCHubD,
                           parent_link_classes=(LinkHubAHubC,)).
            parent_link_reversed: Per parent link, True when the hub closer to
                           this repository's hub is on hub_out. Defaults to
                           reversed_link for every parent link.
        """
        if parent_link_reversed is None:
            parent_link_reversed = [reversed_link for _ in parent_link_classes]
        if len(parent_link_reversed) != len(parent_link_classes):
            raise ValueError(
                "'parent_link_classes' and 'parent_link_reversed' must have same length"
            )
        chain = [
            *zip(
                reversed(parent_link_classes),
                reversed(parent_link_reversed),
                strict=True,
            ),
            (link_class, reversed_link),
        ]
        filters: dict[str, Any] = {}
        hub_path = ""
        for chain_link_class, is_reversed in chain:
            link_path = f"{hub_path}{chain_link_class.__name__.lower()}"
            hub_path = f"{link_path}__{'hub_in' if is_reversed else 'hub_out'}"
            for path in (link_path, hub_path):
                filters[f"{path}__state_date_start__lte"] = self.reference_date
                filters[f"{path}__state_date_end__gt"] = self.reference_date
            hub_path = f"{hub_path}__"
        if isinstance(hub, MontrekHubABC | int):
            filters[hub_path.removesuffix("__")] = hub
        else:
            filters[f"{hub_path}in"] = list(hub)
        hub_ids = set(
            self.hub_class.objects.filter(**filters).values_list("id", flat=True)
        )
        return queryset.filter(hub_id__in=hub_ids)

    @staticmethod
    def get_column_sums(queryset: QuerySet, fields: Iterable[str]) -> dict[str, Any]:
        """Sums of the fields over all rows of the queryset, in one query.

        Only fields the queryset holds as numeric columns or annotations are
        summed; the others are left out, for the caller to sum otherwise. A
        field without any value sums to None.
        """
        summable = [
            field
            for field in dict.fromkeys(fields)
            if isinstance(
                MontrekRepository._output_field(queryset, field),
                models.IntegerField | models.FloatField | models.DecimalField,
            )
        ]
        if not summable:
            return {}
        # Aliases of their own: an aggregate named like the annotation it sums
        # could take that annotation's place.
        aliases = {}
        for index, field in enumerate(summable):
            alias = f"_sum_{index}"
            while alias in queryset.query.annotations:
                alias = f"_{alias}"
            aliases[alias] = field
        sums = queryset.order_by().aggregate(
            **{alias: Sum(field) for alias, field in aliases.items()}
        )
        return {field: sums[alias] for alias, field in aliases.items()}

    @staticmethod
    def is_integer_column(queryset: QuerySet, field: str) -> bool:
        return isinstance(
            MontrekRepository._output_field(queryset, field), models.IntegerField
        )

    @staticmethod
    def _output_field(queryset: QuerySet, field: str) -> models.Field | None:
        annotation = queryset.query.annotations.get(field)
        if annotation is not None:
            try:
                return annotation.output_field
            except FieldError:
                return None
        try:
            return cast(models.Field, queryset.model._meta.get_field(field))
        except FieldDoesNotExist:
            return None

    def receive_raw(
        self, apply_filter: bool = True, update_view_model: bool = False
    ) -> QuerySet:
        self._debug_logging("Start receive")
        if (
            self.view_model
            and not update_view_model
            # The view model only ever holds the present state, so any pinned
            # reference date -- from session_data or through the setter -- has
            # to bypass it.
            and self.explicit_reference_date is None
            and not self._is_limited_to_session_dates()
        ):
            return self.get_view_model_query(apply_filter=apply_filter)
        # A query that bypassed the view model for a pinned reference date
        # holds a past state, so it must never be written back into the view
        # model: that would rewrite the whole table and hand the past state to
        # every later present-state read.
        # The view model is read by all users, whatever their date range
        query = self.query_builder.build_queryset(
            self.reference_date,
            self.order_fields(),
            apply_filter=apply_filter,
            apply_date_range=not update_view_model,
        )
        self._debug_logging("End receive")
        return query

    def _is_limited_to_session_dates(self) -> bool:
        """True if the session date range decides which rows are returned. The
        view model holds the rows of all dates, with ``latest_ts`` only the
        newest per hub, so the rows of a range cannot be read from it."""
        return (
            self.consider_session_dates
            and not {"start_date", "end_date"}.isdisjoint(self.session_data)
            and bool(self.annotator.get_ts_satellite_classes())
        )

    def get_view_model_query(self, apply_filter: bool = True) -> QuerySet:
        if self.view_model is None:
            raise ValueError(f"{self.__class__.__name__} has no view model")
        # The generated view model has no custom managers, so _default_manager
        # is its ``objects`` manager (which the stubs don't know about).
        query = self.view_model._default_manager.all()
        if apply_filter:
            query_builder = QueryBuilder(
                self.annotator,
                self.session_data,
                self.latest_ts,
                self.session_start_date,
                self.session_end_date,
                messages=self.messages,
            )
            query = query_builder._apply_order(query, self.order_fields())
            query = query_builder._apply_filter(query)
        return query

    def delete(self, obj: MontrekHubABC):
        self._raise_for_frozen_reference_date()
        closing_date = timezone.now()
        obj.state_date_end = closing_date
        obj.save()
        for satellite_class in self.annotator.get_satellite_classes():
            if satellite_class.is_timeseries:
                filter_kwargs = {"hub_value_date__hub": obj}
            else:
                filter_kwargs = {"hub_entity": obj}
            satellite_class.objects.filter(**filter_kwargs).update(
                state_date_end=closing_date
            )
        self.delete_from_view_model(obj)
        self._delete_links(obj, closing_date)

    def _get_link_fields_for_hub(
        self, hub_class: type[MontrekHubABC]
    ) -> list[tuple[type[MontrekLinkABC], list[str]]]:
        cls = type(self)
        cache = getattr(cls, "_link_fields_cache", None)
        if cache is None:
            cache = cls._link_fields_cache = {}
        if hub_class in cache:
            return cache[hub_class]
        link_fields: list[tuple[type[MontrekLinkABC], list[str]]] = []
        for model in apps.get_models():
            if not issubclass(model, MontrekLinkABC):
                continue
            fields = [
                field_name
                for field_name in ("hub_in", "hub_out")
                if model._meta.get_field(field_name).related_model == hub_class
            ]
            if fields:
                link_fields.append((model, fields))
        cache[hub_class] = link_fields
        return link_fields

    def delete_from_view_model(self, obj: MontrekHubABC):
        self.view_model_repository.delete_from_view_model(obj)

    def _delete_links(self, obj: MontrekHubABC, closing_date: datetime.datetime):
        for link_class, field_names in self._get_link_fields_for_hub(type(obj)):
            link_filter = Q()
            for field_name in field_names:
                link_filter |= Q(**{field_name: obj})
            link_class.objects.filter(
                link_filter, state_date_end__gt=closing_date
            ).update(state_date_end=closing_date)

    def order_fields(self) -> tuple[str, ...]:
        if self._order_fields:
            return self._order_fields
        return self.default_order_fields

    def set_order_fields(self, fields: tuple[str, ...]):
        self._order_fields = fields

    @property
    def annotations(self):
        return self.annotator.annotations

    @property
    def reference_date(self) -> datetime.datetime:
        explicit_reference_date = self.explicit_reference_date
        if explicit_reference_date is None:
            return timezone.now()
        return explicit_reference_date

    @reference_date.setter
    def reference_date(self, value):
        self._reference_date = value

    @property
    def explicit_reference_date(self) -> datetime.datetime | None:
        """The reference date a caller pinned, or None when this runs at now().

        Reading the pin separately from ``reference_date`` is what lets the
        write guard and the view model bypass tell "as of a past state" apart
        from "as of the present", which the ``timezone.now()`` fallback would
        otherwise hide.
        """
        if self._reference_date is not None:
            return self._reference_date
        reference_date = self.session_data.get("reference_date")
        if isinstance(reference_date, list):
            reference_date = reference_date[0] if reference_date else None
        if reference_date is None:
            return None
        if isinstance(reference_date, str) and not reference_date.strip():
            # An emptied date field in the URL: no pin, like no field at all.
            return None
        if isinstance(reference_date, str):
            reference_date = datetime_to_montrek_time(
                self._parse_reference_date(reference_date)
            )
        return reference_date

    @staticmethod
    def _parse_reference_date(value: str) -> datetime.datetime:
        # pandas timestamps only reach 2262, so a date typed in beyond that
        # would overflow; other formats than ISO are left to pandas.
        try:
            return datetime.datetime.fromisoformat(value)
        except ValueError:
            pass
        message = str(INVALID_REFERENCE_DATE_TEXT).format(value=value[:50])
        try:
            parsed = pd.to_datetime(value)
        except ValueError as error:
            # The value usually comes from the URL, so the user can correct it.
            raise MontrekError(message) from error
        if pd.isna(parsed):
            raise MontrekError(message)
        return parsed

    @property
    def session_end_date(self) -> datetime.datetime:
        if self.consider_session_dates:
            return self._get_session_date("end_date", datetime.datetime.max)
        return self._ensure_aware_datetime(datetime.datetime.max)

    @property
    def session_start_date(self) -> datetime.datetime:
        if self.consider_session_dates:
            return self._get_session_date("start_date", datetime.datetime.min)
        return self._ensure_aware_datetime(datetime.datetime.min)

    @property
    def session_user_id(self) -> int | None:
        return self.session_data.get("user_id")

    def _ensure_aware_datetime(self, value: datetime.datetime) -> datetime.datetime:
        if isinstance(value, datetime.date) and not isinstance(
            value, datetime.datetime
        ):
            value = datetime.datetime(value.year, value.month, value.day)
        if not isinstance(value, datetime.datetime):
            return value
        if timezone.is_naive(value):
            return datetime_to_montrek_time(value)
        return value

    def _get_session_date(
        self, date_type: str, default: datetime.datetime
    ) -> datetime.datetime:
        date_value = self.session_data.get(date_type, default)
        if isinstance(date_value, str):
            date_value = datetime.datetime.strptime(date_value, "%Y-%m-%d")
        return self._ensure_aware_datetime(date_value)

    def object_to_dict(self, obj: HubValueDate) -> dict[str, Any]:
        object_dict = {field: getattr(obj, field) for field in self.get_all_fields()}
        object_dict = {k: v for k, v in object_dict.items() if v is not None}
        return object_dict

    def std_satellite_fields(self):
        return self.annotator.satellite_fields()

    def _get_satellite_field_names(self, is_time_series: bool) -> list[str]:
        fields = []
        for satellite_class in self.annotator.annotated_satellite_classes:
            if satellite_class.is_timeseries == is_time_series:
                fields.extend(satellite_class.get_value_field_names())

        common_fields = ["hub_entity_id"]
        if is_time_series:
            common_fields.append("value_date")

        return list(set(fields)) + common_fields

    def get_static_satellite_field_names(self) -> list[str]:
        return self._get_satellite_field_names(is_time_series=False)

    def get_time_series_satellite_field_names(self) -> list[str]:
        return self._get_satellite_field_names(is_time_series=True)

    def get_identifier_fields(self) -> list[str]:
        fields: list[str] = []
        for satellite_class in self.annotator.annotated_satellite_classes:
            fields.extend(satellite_class.identifier_fields)
        return list(dict.fromkeys(fields))

    def get_all_fields(self) -> list[str]:
        return self.annotator.get_annotated_field_names() + self.calculated_fields

    def get_all_annotated_fields(self) -> list[str]:
        return self.annotator.get_annotated_field_names()

    def get_link_names(self) -> list[str]:
        forward = [f.name for f in self.hub_class._meta.many_to_many]
        reverse = [
            accessor_name
            for f in self.hub_class._meta.get_fields()
            if isinstance(f, ManyToManyRel)
            and (accessor_name := f.get_accessor_name()) is not None
        ]
        return forward + reverse

    def std_create_object(self, data: dict[str, Any]) -> MontrekHubABC:
        return self.create_by_dict(data)

    @staticmethod
    def _convert_lists_to_tuples(df: pd.DataFrame, columns: list[str]):
        for col in columns:
            df[col] = df[col].apply(lambda x: tuple(x) if isinstance(x, list) else x)
        return df

    @staticmethod
    def _convert_tuples_to_lists(df: pd.DataFrame, columns: list[str]):
        for col in columns:
            df[col] = df[col].apply(lambda x: list(x) if isinstance(x, tuple) else x)
        return df

    def create_objects_from_data_frame(
        self, data_frame: pd.DataFrame
    ) -> list[MontrekHubABC]:
        return self.create_by_data_frame(data_frame)

    def add_satellite_fields_annotations(
        self,
        satellite_class: type[MontrekSatelliteBaseABC],
        fields: list[str],
        *,
        rename_field_map: dict[str, str] | None = None,
        ts_agg_func: str | None = None,
        hub_satellite_filter: dict[str, Any] | None = None,
    ):
        """Annotate fields from a satellite onto the queryset.

        For timeseries satellites, each HubValueDate row is annotated with the
        satellite that belongs to that specific HVD (one-to-one, by date).

        ``hub_satellite_filter`` changes this behaviour: instead of looking up
        the satellite for the current HVD, the subquery searches across *all*
        HVDs for the hub and returns the latest satellite that matches the
        filter.  The filter accepts any ORM lookup, including:

        - A satellite field value: ``{"field": 0.1}``
        - A date constraint: ``{"hub_value_date__value_date_list__value_date": some_date}``
        - A relative date via OuterRef (e.g. previous period):
          ``{"hub_value_date__value_date_list__value_date__lt": OuterRef("value_date_list__value_date")}``

        Because hub_satellite_filter annotates the same hub-level value onto
        every HVD row, it only makes sense when ``latest_ts=True`` (one row per
        hub).  A UserWarning is raised if ``hub_satellite_filter`` is set while
        ``latest_ts=False``.

        The same satellite class may be annotated multiple times with different
        filters (e.g. current values without a filter and previous values with
        one); each distinct filter gets its own alias subquery so no work is
        duplicated.
        """
        if (
            satellite_class.is_timeseries
            and hub_satellite_filter
            and not self.latest_ts
        ):
            warnings.warn(
                f"hub_satellite_filter on TS satellite '{satellite_class.__name__}' in "
                f"'{type(self).__name__}' switches to hub-level correlation, which only "
                f"makes sense with latest_ts=True. With latest_ts=False every HVD row is "
                f"annotated with the same filtered value — set latest_ts=True on the repository.",
                UserWarning,
                stacklevel=2,
            )
        subquery_builder: type[SatelliteSubqueryBuilderABC]
        if satellite_class.is_timeseries:
            subquery_builder = TSSatelliteSubqueryBuilder
        else:
            subquery_builder = SatelliteSubqueryBuilder
        rename_field_map = {} if rename_field_map is None else rename_field_map
        rename_field_map = cast(dict[str, str], rename_field_map)
        self.annotator.subquery_builder_to_annotations(
            fields,
            satellite_class,
            subquery_builder,
            rename_field_map=rename_field_map,
            ts_agg_func=ts_agg_func,
            hub_satellite_filter=hub_satellite_filter,
        )

    def add_linked_satellites_field_annotations(
        self,
        satellite_class: type[MontrekSatelliteABC | MontrekTimeSeriesSatelliteABC],
        link_class: type[MontrekLinkABC],
        fields: list[str],
        *,
        reversed_link: bool = False,
        rename_field_map: dict[str, str] | None = None,
        parent_link_classes: tuple[type[MontrekLinkABC], ...] = (),
        parent_link_reversed: tuple[bool] | list[bool] | None = None,
        agg_func: str = "json_agg",
        link_satellite_filter: dict[str, Any] | Q | None = None,
        cross_satellite_filters: tuple[CrossSatelliteFilter, ...] = (),
        separator: str = ";",
        value_date_scope_path: str = "",
        link_hub_value_date_filter: dict[str, Any] | None = None,
    ):
        link_subquery_builder_class: type[LinkedSatelliteSubqueryBuilderBase]
        if reversed_link:
            link_subquery_builder_class = ReverseLinkedSatelliteSubqueryBuilder
        else:
            link_subquery_builder_class = LinkedSatelliteSubqueryBuilder
        if parent_link_reversed is None:
            parent_link_reversed = [reversed_link for _ in parent_link_classes]
        if len(parent_link_reversed) != len(parent_link_classes):
            raise ValueError(
                "'parent_link_classes' and 'parent_link_reversed' must have same length"
            )
        rename_field_map = {} if rename_field_map is None else rename_field_map
        rename_field_map = cast(dict[str, str], rename_field_map)

        self.annotator.subquery_builder_to_annotations(
            fields,
            satellite_class,
            link_subquery_builder_class,
            link_class=link_class,
            rename_field_map=rename_field_map,
            parent_link_classes=parent_link_classes,
            parent_link_reversed=parent_link_reversed,
            agg_func=agg_func,
            link_satellite_filter=link_satellite_filter,
            cross_satellite_filters=cross_satellite_filters,
            separator=separator,
            value_date_scope_path=value_date_scope_path,
            link_hub_value_date_filter=link_hub_value_date_filter,
        )
        self.linked_fields.extend(fields)

    def add_annotation(
        self,
        output_name: str,
        subquery_builder: SubqueryBuilder,
        field_type: models.Field | None = None,
    ):
        """Annotate ``output_name`` with a hand-built subquery builder.

        Use this for values that are computed rather than read from a single
        satellite field (e.g. a relative change against the previous value
        date); it registers the field type and ordering as well, so the value
        behaves like any other annotated field.  Builders that adapt to the
        repository's row semantics are told about them via
        ``SubqueryBuilder.bind_context``.
        """
        subquery_builder.bind_context(AnnotationContext(latest_ts=self.latest_ts))
        self.annotator.add_annotation(output_name, subquery_builder, field_type)

    def add_linked_hub_id(
        self,
        link_class: type[MontrekLinkABC],
        output_name: str,
        *,
        reversed_link: bool = False,
        parent_link_classes: tuple[type[MontrekLinkABC], ...] = (),
        parent_link_reversed: tuple[bool] | list[bool] | None = None,
    ):
        if link_class not in self.annotator.get_link_classes():
            self.annotator.annotated_link_classes.append(link_class)

        self.annotator.annotations[output_name] = LinkedHubIdSubqueryBuilder(
            link_class, reversed_link, parent_link_classes, parent_link_reversed
        )
        self.annotator.field_type_map[output_name] = models.IntegerField(
            null=True, blank=True
        )
        self.annotator._field_names_in_order.append(output_name)

    def add_linked_hub_count(
        self,
        link_class: type[MontrekLinkABC],
        output_name: str,
        *,
        reversed_link: bool = False,
        value_date_filter: dict[str, Any] | None = None,
        per_value_date: bool = False,
    ):
        """Annotate output_name with the number of hubs linked via link_class.

        See ``LinkedHubCountSubqueryBuilder`` for the value date options.
        """
        if link_class not in self.annotator.get_link_classes():
            self.annotator.annotated_link_classes.append(link_class)
        self.add_annotation(
            output_name,
            LinkedHubCountSubqueryBuilder(
                link_class,
                reversed_link,
                value_date_filter=value_date_filter,
                per_value_date=per_value_date,
            ),
        )

    def add_linked_hub_paired_json_annotation(
        self,
        satellite_class: type[MontrekSatelliteABC | MontrekTimeSeriesSatelliteABC],
        fields: str | list[str],
        link_class: type[MontrekLinkABC],
        extra_json_fields: tuple[LinkedHubJsonField, ...],
        output_name: str,
        *,
        reversed_link: bool = False,
        link_satellite_filter: dict[str, object] | Q | None = None,
    ):
        """Annotate output_name with a JSON array of paired objects, one per
        linked hub-value-date row, combining `fields` from `satellite_class`
        with the fields described in `extra_json_fields`.

        Use this instead of separate add_linked_satellites_field_annotations
        calls with agg_func="json_agg" when the resulting arrays must stay
        pointwise paired: independently aggregated arrays carry no guarantee
        that the database returns them in the same row order, so positional
        pairing (e.g. via zip()) on the consuming side is unreliable.
        """
        self.annotator.add_to_annotated_satellite_classes(satellite_class)
        if link_class not in self.annotator.get_link_classes():
            self.annotator.annotated_link_classes.append(link_class)

        self.annotator.annotations[output_name] = LinkedHubPairedJsonSubqueryBuilder(
            satellite_class,
            fields,
            link_class,
            extra_json_fields,
            reversed_link=reversed_link,
            link_satellite_filter=link_satellite_filter,
        )
        self.annotator.field_type_map[output_name] = models.CharField(
            null=True, blank=True
        )
        self.annotator._field_names_in_order.append(output_name)
        self.linked_fields.append(output_name)

    def get_history_queryset(self, pk: int, **kwargs) -> dict[str, QuerySet]:
        hub = self.get_hub_by_id(pk=pk)
        satellite_querys = {}
        for sat in self.annotator.get_satellite_classes():
            if sat.is_timeseries:
                sat_query = sat.objects.filter(hub_value_date__hub=hub).order_by(
                    "-value_date"
                )
            else:
                sat_query = sat.objects.filter(hub_entity=hub).order_by("-created_at")
            sat_query = sat_query.annotate(
                changed_by=F("created_by__email"),
            )
            satellite_querys[sat.__name__] = sat_query
        for link in self.annotator.get_link_classes():
            hub_in_class = link.hub_in.field.remote_field.model
            if hub_in_class is self.hub_class:
                link_query = link.objects.filter(hub_in=hub)
            hub_out_class = link.hub_out.field.remote_field.model
            if hub_out_class is self.hub_class:
                link_query = link.objects.filter(hub_out=hub)
            link_query = link_query.order_by("-created_at")
            satellite_querys[link.__name__] = link_query
        return satellite_querys

    def rename_field(self, field: str, new_name: str):
        self.annotator.rename_field(field, new_name)

    def get_hubs_by_field_values(
        self,
        values: list[Any],
        by_repository_field: str,
        *,
        raise_for_multiple_hubs: bool = True,
        raise_for_unmapped_values: bool = True,
    ) -> list[MontrekHubABC | None]:
        filter_kwargs = {f"{by_repository_field}__in": values}
        queryset = self.receive().filter(**filter_kwargs)
        value_to_hub_map = {}
        unmapped_values = set()
        multiple_hub_values = set()
        hub_class_name = self.hub_class.__name__
        for obj in queryset:
            value = getattr(obj, by_repository_field)
            if value in value_to_hub_map:
                multiple_hub_values.add(value)
                continue
            value_to_hub_map[value] = obj.hub
        if multiple_hub_values and raise_for_multiple_hubs:
            multiple_hubs_str = ", ".join(sorted(list(multiple_hub_values)[:10]))
            err_msg = f"Multiple {hub_class_name} objects found for {by_repository_field} values (truncated): {multiple_hubs_str}"
            raise MontrekError(err_msg)
        unmapped_values = set(values) - set(value_to_hub_map.keys())
        if raise_for_unmapped_values and unmapped_values:
            unmapped_values_str = ", ".join(sorted(list(unmapped_values)[:10]))
            err_msg = f"Cannot find {hub_class_name} objects for {by_repository_field} values (truncated): {unmapped_values_str}"
            raise MontrekError(err_msg)
        hubs = [value_to_hub_map.get(value) for value in values]
        return hubs

    def _get_hub_from_data(self, data: dict[str, Any]) -> MontrekHubABC:
        if (
            "hub_entity_id" in data
            and data["hub_entity_id"]
            and data["hub_entity_id"] != ""
        ):
            hub_entity = self.hub_class.objects.get(pk=data["hub_entity_id"])
        else:
            # Instantiate via a Callable: hub_class is typed as the abstract
            # MontrekHubABC, which mypy refuses to instantiate directly.
            hub_factory: Callable[..., MontrekHubABC] = self.hub_class
            hub_entity = hub_factory(
                created_by_id=self.session_user_id, state_date_start=timezone.now()
            )
        return hub_entity

    def _raise_for_anonymous_user(self):
        self._require_session_user_id()

    def _require_session_user_id(self) -> int:
        user_id = self.session_user_id
        if not user_id:
            raise PermissionDenied("User not authenticated!")
        return user_id

    def _raise_for_frozen_reference_date(self):
        """Refuse to change data while this repository reads an as-of state.

        Writes always land at ``timezone.now()`` -- ``DbStaller.creation_date``
        for a create, ``closing_date`` for a delete -- so a form rendered over a
        pinned reference date would change a present the caller cannot see: the
        edit disappears from the very page it was made on.

        Any pin refuses, not only one in the past.  Comparing against ``now()``
        cannot separate a freeze recorded a millisecond ago from a caller
        passing ``timezone.now()`` through session data, and every tolerance
        that tries is an arbitrary number.  The rule is the intent instead: a
        caller that pinned the system time axis is doing an as-of read, and a
        write from there is a bug in the caller.  A repository that must write
        while its callers pass a reference date drops the key on the way in --
        see ``DownloadRegistryRepository``, which records the act of
        downloading rather than the state being downloaded.
        """
        if self.explicit_reference_date is not None:
            raise MontrekError(FROZEN_REFERENCE_DATE_WRITE_MESSAGE)

    def get_hub_by_id(self, pk: int) -> MontrekHubABC:
        return self.hub_class.objects.get(hub_value_date__pk=pk)

    def get_hub_value_date_object(self, pk: int) -> HubValueDate:
        hub_value_date_class = cast(
            type[HubValueDate], self.hub_class.get_hub_value_date_model()
        )
        return hub_value_date_class.objects.get(pk=pk)

    def _debug_logging(self, msg: str):
        logger.debug("%s: %s", self.__class__.__name__, msg)

    ## Return DF

    def get_df_dtypes(
        self,
        no_category_columns: list[str] | None = None,
    ) -> dict[str, str]:
        """
        Build a mapping from annotated model field names to pandas dtype strings.

        The fields considered are obtained from ``self.annotator.get_annotated_field_map()``.
        For each field, the dtype is determined using the following precedence rules:

        1. If the field defines ``choices``, its dtype is set to ``"category"`` regardless
           of the underlying Django field type.
        2. Otherwise, the field is matched against the ``DJANGO_TO_PANDAS`` mapping by
           ``isinstance(field, django_type)``; the first match provides the dtype.
        3. If no matching Django type is found, the dtype defaults to ``"object"``.

        Returns:
            dict[str, str]: A mapping where keys are annotated field names and values
            are pandas dtype names suitable for use when constructing a DataFrame.
        """
        field_map = self.annotator.get_annotated_field_map()
        dtypes: dict[str, str] = {}
        no_category_columns = [] if no_category_columns is None else no_category_columns

        for field_name, field in field_map.items():
            if field_name in no_category_columns:
                dtypes[field_name] = DJANGO_TO_PANDAS.get(type(field), "object")
            else:
                dtypes[field_name] = django_field_to_pandas_dtype(field)

        return dtypes

    def get_df(
        self,
        apply_filter: bool = True,
        columns: list[str] | None = None,
        no_category_columns: list[str] | None = None,
    ) -> pd.DataFrame:
        query = self.receive(apply_filter)
        return self.get_df_from_queryset(
            query,
            columns=columns,
            no_category_columns=no_category_columns,
        )

    def get_df_from_queryset(
        self,
        query: QuerySet,
        columns: list[str] | None = None,
        no_category_columns: list[str] | None = None,
    ) -> pd.DataFrame:
        columns = (
            self.get_all_annotated_fields() + ["id", "value_date_list_id"]
            if columns is None
            else columns
        )
        dtypes = self.get_df_dtypes(no_category_columns)
        dtypes = {k: v for k, v in dtypes.items() if k in columns}
        query = query.values(*columns)
        df = read_frame(query)
        df = self._normalize_min_dates(df, dtypes)
        df = df.astype(dtypes)
        df = self._apply_category_dtype(df, no_category_columns=no_category_columns)
        return df

    def skim_data_frame(self, data_frame: pd.DataFrame) -> pd.DataFrame:
        columns = self.get_all_annotated_fields() + self.get_link_names()
        columns = [col for col in columns if col in data_frame.columns]
        return data_frame.loc[:, columns]

    def _apply_category_dtype(
        self,
        df: pd.DataFrame,
        threshold: float = 0.10,
        no_category_columns: list[str] | None = None,
    ) -> pd.DataFrame:
        df = df.copy()

        no_category_columns = [] if no_category_columns is None else no_category_columns

        for col in df.columns:
            series = df[col]
            series = cast(pd.Series, series)
            if col in no_category_columns:
                continue

            if not pd.api.types.is_string_dtype(series):
                continue

            if self._should_use_category(series, threshold):
                df[col] = series.astype("category")

        return df

    def _should_use_category(self, series: pd.Series, threshold: float) -> bool:
        n = len(series)
        if n == 0:
            return False
        if series.isna().all():
            return False
        k = series.nunique(dropna=True)

        if k <= 20:
            return True

        return n >= 100 and (k / n) < threshold

    def _normalize_min_dates(
        self, df: pd.DataFrame, dtypes: dict[str, str]
    ) -> pd.DataFrame:
        df = df.copy()
        datetime_cols = [
            col for col, ty in dtypes.items() if self._is_datetime_dtype(ty)
        ]
        for col in datetime_cols:
            s = df[col]

            mask = s.isin([datetime.date.min, datetime.datetime.min])
            if bool(mask.any()):
                logger.warning(
                    f"Detected DB min dates in '{col}'; mapped to pandas min sentinel ({PANDAS_MIN})"
                )
                df[col] = s.where(~mask, PANDAS_MIN)

        return df

    def _is_datetime_dtype(self, dtype: str) -> bool:
        return dtype.startswith(PANDAS_DATETIME_PREFIX)
