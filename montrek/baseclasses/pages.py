from baseclasses.dataclasses.view_classes import TabElement
from baseclasses.repositories.montrek_repository import MontrekRepository
from baseclasses.typing import HtmlManagerProtocol


class MontrekPage:
    page_title = "page_title not set!"
    show_date_range_selector = False
    overview_manager_class: type[HtmlManagerProtocol] | None = None

    def __init__(self, **kwargs):
        self._tabs = None
        self._overview = None
        self.kwargs = kwargs

    def get_tabs(self) -> list | tuple[TabElement, ...]:
        raise NotImplementedError("MontrekPage needs get_tabs method!")

    def get_overview(self) -> str:
        if self.overview_manager_class:
            manager = self.overview_manager_class(session_data=self.kwargs)
            return manager.to_html()
        return ""

    @property
    def tabs(self):
        if self._tabs is None:
            self._tabs = self.get_tabs()
        return self._tabs

    @property
    def overview(self):
        if self._overview is None:
            self._overview = self.get_overview()
        return self._overview

    def set_active_tab(self, active_tab: str):
        for tab in self.tabs:
            if tab.html_id == active_tab:
                tab.active = "active"
            else:
                tab.active = ""


class MontrekDetailsPage(MontrekPage):
    repository_class: type[MontrekRepository]
    title_field: str

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._raise_for_missing_pk(**kwargs)
        self._set_page_title(pk=kwargs["pk"])

    def _raise_for_missing_pk(self, **kwargs):
        if "pk" not in kwargs:
            raise ValueError(f"{self.__class__.__name__} needs pk specified in url!")

    def _set_page_title(self, pk):
        # The session data of the view, so that the title is read as the data
        # below it is. A copy, as a repository may write into its session data.
        repository = self.repository_class(dict(self.kwargs))
        self.obj = repository.receive_by_pk(pk)
        self.hub = self.obj.hub
        self.page_title = getattr(self.obj, self.title_field)


class NoPage(MontrekPage):
    def get_tabs(self):
        raise NotImplementedError("MontrekView needs a Page!")
