from collections.abc import Callable
from typing import cast

from baseclasses.models import (
    HubValueDate,
    MontrekSatelliteABC,
    MontrekTimeSeriesSatelliteABC,
)
from baseclasses.repositories.db.hub_value_date_copy import HubValueDateCopy
from baseclasses.repositories.db.db_staller import (
    DbStaller,
    StalledDicts,
    StalledSatelliteDict,
)
from django.db import transaction


class DbWriter:
    def __init__(self, db_staller: DbStaller):
        self.db_staller = db_staller

    @transaction.atomic
    def write(self):
        self.write_hubs()
        self.write_updated_hubs()
        self.write_hub_value_dates()
        self.write_new_satellites()
        self.write_updated_satellites()
        self.write_links()
        self.write_updated_links()

    def write_hubs(self):
        new_hubs = self.db_staller.get_hubs()
        self._bulk_create(new_hubs)

    def write_updated_hubs(self):
        updated_hubs = self.db_staller.get_updated_hubs()
        self._bulk_update(updated_hubs)

    def write_new_satellites(self):
        new_satellites = self.db_staller.get_new_satellites()
        self._set_sat_hashes(new_satellites)
        self._bulk_create(new_satellites)

    def write_updated_satellites(self):
        updated_satellites = self.db_staller.get_updated_satellites()
        self._bulk_update(updated_satellites)

    def write_hub_value_dates(self):
        self._stall_undated_rows()
        new_hub_value_dates = self.db_staller.get_hub_value_dates()
        # bulk_create does not call HubValueDate.save(), which sets the copy
        for hub_value_dates in new_hub_value_dates.values():
            for hub_value_date in hub_value_dates:
                hub_value_date.value_date_copy = (
                    hub_value_date.value_date_list.value_date
                )
        self._bulk_create(new_hub_value_dates)

    def _stall_undated_rows(self):
        """Every hub has an undated row, which is its latest row if it has no
        data at a date. Hubs saved with a value date only get one here."""
        model = self.db_staller.hub_value_date_class
        new_rows = self.db_staller.get_hub_value_dates()[model]
        hubs = {row.hub.pk: row.hub for row in new_rows}
        hubs_with_one = {
            row.hub.pk for row in new_rows if row.value_date_list.value_date is None
        }
        new_hubs = {
            hub.pk for hubs in self.db_staller.get_hubs().values() for hub in hubs
        }
        existing_hubs = hubs.keys() - hubs_with_one - new_hubs
        if existing_hubs:
            hubs_with_one.update(
                model.objects.filter(
                    hub_id__in=existing_hubs, value_date_list__value_date__isnull=True
                ).values_list("hub_id", flat=True)
            )
        hubs_without = [hub for pk, hub in hubs.items() if pk not in hubs_with_one]
        if not hubs_without:
            return
        undated = HubValueDateCopy.undated_value_date()
        for hub in hubs_without:
            row = cast(Callable[..., HubValueDate], model)(
                hub=hub, value_date_list=undated
            )
            self.db_staller.stall_hub_value_date(row)

    def write_links(self):
        links = self.db_staller.get_links()
        self._bulk_create(links)

    def write_updated_links(self):
        updated_links = self.db_staller.get_updated_links()
        self._bulk_update(updated_links)

    def _bulk_create(self, new_objects: StalledDicts):
        for obj_type, objs in new_objects.items():
            unsaved_objects = [obj for obj in objs if obj.pk is None]
            obj_type.objects.bulk_create(unsaved_objects)

    def _bulk_update(self, new_objects: StalledDicts):
        for obj_type, objs in new_objects.items():
            obj_type.objects.bulk_update(
                objs,
                fields=(
                    "state_date_end",
                    "state_date_start",
                ),
            )

    def _set_sat_hashes(self, new_satellites: StalledSatelliteDict):
        for sat_class, sats in new_satellites.items():
            for sat in sats:
                if sat_class.is_timeseries:
                    ts_sat = cast(MontrekTimeSeriesSatelliteABC, sat)
                    ts_sat.hub_value_date_id = ts_sat.hub_value_date.id
                else:
                    static_sat = cast(MontrekSatelliteABC, sat)
                    static_sat.hub_entity_id = static_sat.hub_entity.id
                # Compute and store the hashes on the satellite before saving
                sat._get_hash_identifier()
                sat._get_hash_value()
