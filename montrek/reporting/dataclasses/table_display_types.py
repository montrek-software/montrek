from baseclasses.dataclasses.montrek_type import MontrekType, MontrekTypeEnum


class TableDisplay(MontrekTypeEnum):
    """How a table manager renders its table as HTML."""

    MONTREK = MontrekType("Montrek")
    DATATABLE = MontrekType("DataTable")
