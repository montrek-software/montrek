import datetime
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from functools import reduce
from operator import or_
from typing import cast

from django.apps import apps
from django.db import connection, models
from django.db.models import (
    Case,
    Exists,
    F,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    When,
)
from django.db.backends.postgresql.psycopg_any import sql
from django.db.models.functions import Coalesce

from baseclasses.models import (
    HubValueDate,
    MontrekTimeSeriesSatelliteABC,
    ValueDateList,
)


@dataclass(frozen=True)
class HubValueDateCopyFinding:
    model: type[HubValueDate]
    has_column: bool
    # Rows whose copy differs from their value date row
    stale_copies: int = 0

    @property
    def is_consistent(self) -> bool:
        return self.has_column and not self.stale_copies


class HubValueDateCopy:
    """``HubValueDate.value_date_copy``, and the undated row every hub has, of
    all hub value date models."""

    BATCH_SIZE = 5000

    def __init__(self, app_labels: Iterable[str] = ()):
        app_labels = set(app_labels)
        # Unmanaged models have no table that migrations would add the copy to
        self.models: list[type[HubValueDate]] = [
            model
            for model in apps.get_models()
            if issubclass(model, HubValueDate)
            and model._meta.managed
            and (not app_labels or model._meta.app_label in app_labels)
        ]

    @classmethod
    def latest_rows(
        cls,
        hub_value_date_model: type[HubValueDate],
        hubs: QuerySet,
        reference_date: datetime.datetime,
        date_range: tuple[datetime.date, datetime.date] | None = None,
    ) -> Q:
        """The latest rows of each of the hubs: its rows on its newest date
        with data at the reference date, that is with a version of any of its
        time series satellites. Without such a date its undated rows, and
        without those its rows on its newest date, so that no hub drops out.
        Without time series satellites every date counts. With a date range
        only the dates inside it count.

        Two id sets, as one condition covering dated and undated rows keeps
        Postgres from looking the rows up per hub in the index on
        ``(hub, value_date_copy)``."""
        hub_field = cast(models.ForeignKey, hub_value_date_model._meta.get_field("hub"))
        rows = hub_field.related_query_name()
        rows_of_hub = hub_value_date_model.objects.filter(hub_id=OuterRef("pk"))
        dated_rows = rows_of_hub.filter(value_date_copy__isnull=False)
        if date_range is not None:
            dated_rows = dated_rows.filter(value_date_copy__range=date_range)
        undated_rows = rows_of_hub.filter(value_date_copy__isnull=True)
        newest_first = dated_rows.order_by("-value_date_copy").values("value_date_copy")
        newest_date = Subquery(newest_first[:1])
        date_with_data: Subquery | Case = newest_date
        latest_date: Subquery | Coalesce = newest_date
        satellites = cls._time_series_satellites(hub_value_date_model)
        if satellites:
            # Searching a hub for data walks all of its dates if it has none.
            # Skip that if nothing at all was loaded by the reference date
            loaded = cls._any_of(
                Exists(satellite.filter(state_date_start__lte=reference_date))
                for satellite, _ in satellites
            )
            has_data = cls._any_of(
                Exists(
                    satellite.filter(
                        **{field_name: OuterRef("pk")},
                        state_date_start__lte=reference_date,
                        state_date_end__gt=reference_date,
                    )
                )
                for satellite, field_name in satellites
            )
            date_with_data = Case(
                When(loaded, then=Subquery(newest_first.filter(has_data)[:1]))
            )
            latest_date = Coalesce(
                date_with_data,
                Case(When(~Exists(undated_rows), then=newest_date)),
            )
        on_latest_date = hubs.filter(
            **{f"{rows}__value_date_copy": latest_date}
        ).values(f"{rows}__id")
        # Asking for the newest date with data, rather than whether a row with
        # data exists, makes Postgres walk (hub, value_date_copy) from the end
        undated = (
            hubs.alias(date_with_data=date_with_data)
            .filter(date_with_data__isnull=True)
            .filter(
                **{f"{rows}__isnull": False, f"{rows}__value_date_copy__isnull": True}
            )
            .values(f"{rows}__id")
        )
        return Q(id__in=on_latest_date) | Q(id__in=undated)

    @staticmethod
    def _time_series_satellites(
        hub_value_date_model: type[HubValueDate],
    ) -> list[tuple[QuerySet, str]]:
        """Per time series satellite of the model, all its versions and the
        name of its field pointing to the value date row."""
        relations = [
            (cast(type[models.Model], relation.related_model), relation.field.name)
            for relation in hub_value_date_model._meta.related_objects
        ]
        return [
            (satellite._default_manager.all(), field_name)
            for satellite, field_name in relations
            if issubclass(satellite, MontrekTimeSeriesSatelliteABC)
        ]

    @staticmethod
    def _any_of(conditions: Iterable[Exists]) -> Q:
        return reduce(or_, map(Q, conditions))

    @staticmethod
    def has_column(model: type[HubValueDate]) -> bool:
        """False as long as the migration adding the copy has not run, or the
        table does not exist (yet), as for models created by tests."""
        table = model._meta.db_table
        with connection.cursor() as cursor:
            if table not in connection.introspection.table_names(cursor):
                return False
            columns = connection.introspection.get_table_description(cursor, table)
        return any(column.name == "value_date_copy" for column in columns)

    def fill(self) -> dict[type[HubValueDate], int]:
        """Copy the date into the dated rows without a copy, as rows written
        before the copy existed have none. Returns the rows filled per model;
        models whose table has no column yet are left out."""
        value_date = ValueDateList.objects.filter(
            pk=OuterRef("value_date_list_id")
        ).values("value_date")[:1]
        filled = {}
        for model in self.models:
            if not self.has_column(model):
                continue
            filled[model] = model.objects.filter(
                value_date_copy__isnull=True,
                value_date_list__value_date__isnull=False,
            ).update(value_date_copy=Subquery(value_date))
        return filled

    def fill_undated_rows(self) -> dict[type[HubValueDate], int]:
        """Add the undated row to hubs that only have dated rows, without which
        they drop out of latest rows whose date range holds none of their dates.
        Returns the rows added per model."""
        added = {}
        for model in self.models:
            if not self.has_column(model):
                continue
            added[model] = 0
            for hub_ids in self._hubs_without_undated_row(model):
                undated = self.undated_value_date()
                factory = cast(Callable[..., HubValueDate], model)
                model.objects.bulk_create(
                    [factory(hub_id=pk, value_date_list=undated) for pk in hub_ids]
                )
                added[model] += len(hub_ids)
        return added

    def _hubs_without_undated_row(
        self, model: type[HubValueDate]
    ) -> Iterator[list[int]]:
        """The ids of the hubs with dated rows only, in batches, as a first
        backfill may cover all hubs of a large table."""
        with_undated_row = model.objects.filter(
            hub_id=OuterRef("hub_id"), value_date_list__value_date__isnull=True
        )
        hub_ids = (
            model.objects.filter(~Exists(with_undated_row))
            .order_by("hub_id")
            .values_list("hub_id", flat=True)
            .distinct()
        )
        batch = list(hub_ids[: self.BATCH_SIZE])
        while batch:
            yield batch
            batch = list(hub_ids.filter(hub_id__gt=batch[-1])[: self.BATCH_SIZE])

    @staticmethod
    def undated_value_date() -> ValueDateList:
        """The row without a date, which undated hub value dates point to."""
        # Unique does not cover NULL, so there may be several
        existing = ValueDateList.objects.filter(value_date=None).first()
        return existing or ValueDateList.objects.create()

    def analyze(self) -> list[type[HubValueDate]]:
        """Gather the statistics of the tables with rows but none on the copy.

        Adding the column changes no row, so autovacuum does not analyze the
        table, and Postgres guesses the share of undated rows, which queries
        filtering on the copy rely on. Returns the models analyzed."""
        analyzed = []
        for model in self.models:
            if not self.has_column(model) or self._has_copy_statistics(model):
                continue
            if not model.objects.exists():
                continue
            # ANALYZE takes no parameters; the driver quotes the identifier
            statement = sql.SQL("ANALYZE {}").format(
                sql.Identifier(model._meta.db_table)
            )
            with connection.cursor() as cursor:
                cursor.execute(statement)
            analyzed.append(model)
        return analyzed

    @staticmethod
    def _has_copy_statistics(model: type[HubValueDate]) -> bool:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT 1 FROM pg_stats WHERE schemaname = current_schema() "
                "AND tablename = %s AND attname = 'value_date_copy'",
                [model._meta.db_table],
            )
            return cursor.fetchone() is not None

    def check(self) -> list[HubValueDateCopyFinding]:
        return [self._check_model(model) for model in self.models]

    def _check_model(self, model: type[HubValueDate]) -> HubValueDateCopyFinding:
        # Without stale copies, the latest rows by copy are those by value
        # date row.
        if not self.has_column(model):
            return HubValueDateCopyFinding(model=model, has_column=False)
        date = "value_date_list__value_date"
        stale_copies = model.objects.filter(
            Q(value_date_copy__isnull=True, **{f"{date}__isnull": False})
            | Q(value_date_copy__isnull=False, **{f"{date}__isnull": True})
            | (
                Q(value_date_copy__isnull=False, **{f"{date}__isnull": False})
                & ~Q(value_date_copy=F(date))
            )
        ).count()
        return HubValueDateCopyFinding(
            model=model,
            has_column=True,
            stale_copies=stale_copies,
        )
