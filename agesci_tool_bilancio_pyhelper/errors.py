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


class ToolBilancioNoAnnoError(Exception):
    '''Nessun anno di esercizio selezionato (es. nessuno in corso)'''
    pass


class ToolBilancioRifiutoError(ToolBilancioResponseError):
    '''Operazione rifiutata dal servizio, con il messaggio che l'app web mostrerebbe all'utente'''
    pass
