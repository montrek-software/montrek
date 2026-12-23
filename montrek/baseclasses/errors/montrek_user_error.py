class MontrekError(Exception):
    """This error is caught and presented to the user."""

    # Whether the user is sent home instead of back to the referring page
    ignores_referer: bool = False


class MontrekNoValidDataError(MontrekError):
    """There is nothing to show at the reference date."""

    # The referring page may lead straight back to this error
    ignores_referer = True
