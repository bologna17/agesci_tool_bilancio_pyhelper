class ToolBilancioHttpError(Exception):
    pass


class ToolBilancioNoLoginError(Exception):
    pass


class ToolBilancioResponseError(Exception):
    pass


class ToolBilancioLoginError(ToolBilancioHttpError):
    '''Credenziali rifiutate dal servizio'''
    pass


class ToolBilancioNoIncaricoError(Exception):
    '''Nessun incarico selezionato (o l'utente non ne ha)'''
    pass
