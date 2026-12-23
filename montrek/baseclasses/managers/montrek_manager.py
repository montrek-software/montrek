from django.http.response import HttpResponseBase
from baseclasses.models import HubValueDate
from baseclasses.repositories.db.db_creator import DataDict
from baseclasses.repositories.montrek_repository import MontrekRepository
from typing import Any
from collections.abc import Mapping
from baseclasses.dataclasses.montrek_message import MontrekMessage


class MontrekManager:
    repository_class = MontrekRepository
    _repository = None

    def __init__(self, session_data: dict[str, Any] | None = None):
        if session_data is None:
            session_data = {}
        self.session_data = session_data
        self.messages: list[MontrekMessage] = []

    def add_message(self, message: MontrekMessage) -> None:
        """Adds the message unless it is already there: managers may share their
        messages, e.g. with their export manager, and report the same problem
        more than once."""
        if message not in self.messages:
            self.messages.append(message)

    @property
    def repository(self):
        if self._repository is None:
            self._repository = self.repository_class(self.session_data)
        return self._repository

    def create_object(self, data: DataDict) -> Any:
        return self.repository.create_by_dict(data)

    def delete_object(self, pk: int):
        object_query = self.get_object_from_pk(pk)
        self.repository.delete(object_query.hub)
        return object_query

    def get_object_from_pk(self, pk: int):
        return self.repository.receive_by_pk(pk)

    @classmethod
    def get_object_from_hub_pk(
        cls, session_data: dict[str, Any], hub_pk: int
    ) -> HubValueDate:
        """The row of a hub for a caller that has no manager yet, as one built
        for that row needs it to exist."""
        return cls.repository_class(dict(session_data)).receive_by_hub_pk(hub_pk)

    def get_object_from_pk_as_dict(self, pk: int) -> dict:
        object_query = self.get_object_from_pk(pk)
        return self.repository.object_to_dict(object_query)

    def get_std_queryset_field_choices(self) -> list[tuple]:
        field_names = self.get_all_fields()
        # De-duplicate field names while preserving order to avoid duplicate choices.
        unique_field_names = list(dict.fromkeys(field_names))
        field_descriptions = []
        display_field_names = self.get_display_field_names()
        for field_name in unique_field_names:
            display_name = display_field_names.get(field_name)
            if not display_name:
                display_name = field_name.replace("_", " ").title()
            field_descriptions.append(display_name)
        return sorted(
            zip(unique_field_names, field_descriptions, strict=True),
            key=lambda x: x[1].casefold(),
        )

    def get_all_fields(self) -> list[str]:
        return self.repository.get_all_fields()

    def get_display_field_names(self) -> Mapping[str, str]:
        return self.repository.display_field_names

    def get_field_help_texts(self) -> Mapping[str, str]:
        # Read from the class: managers whose table is not backed by the
        # repository should not have to build one just for its help texts.
        return self.repository_class.field_help_texts

    def collect_messages(self):
        if self._repository:
            self.messages += self.repository.messages

    def download(self) -> HttpResponseBase:
        raise NotImplementedError(
            f"Implement download method for {self.__class__.__name__}"
        )

    def get_filename(self) -> str:
        raise NotImplementedError(
            f"Implement get_filename method for {self.__class__.__name__}"
        )


class MontrekManagerNotImplemented(MontrekManager):
    def __init__(self, session_data: dict[str, Any] | None = None):
        raise NotImplementedError(
            "Assign valid MontrekManager class to views manager_class attribute"
        )


class MontrekTableManagerBase(MontrekManager):
    """Base of the managers a ``MontrekListView`` renders as its table.

    The table managers themselves live in the reporting app, which builds on
    this one; the views only need to recognise them.
    """

    # Without the filter form, the filter stored for the table's path is not
    # applied either: the user could neither see nor remove it.
    show_filter_form: bool = True
    # Whether the rendered table pages itself, without the montrek paging controls
    shows_datatable: bool = False


class MontrekDetailsManagerBase(MontrekManager):
    """Base of the managers a ``MontrekDetailView`` renders, see
    ``MontrekTableManagerBase``."""

    # The row the details are shown of
    object_query: Any = None
