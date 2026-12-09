class ToolBilancioHttpError(Exception):
    pass


class ToolBilancioNoLoginError(Exception):
    pass


class ToolBilancioResponseError(Exception):
    pass


class ToolBilancioLoginError(ToolBilancioHttpError):
    '''Credenziali rifiutate dal servizio'''
    pass
