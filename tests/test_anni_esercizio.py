import datetime

import pytest

from agesci_tool_bilancio_pyhelper import (
    ToolBilancioClient,
    ToolBilancioNoAnnoError,
)
from agesci_tool_bilancio_pyhelper.main import API_BASE_URL

from .conftest import CODICE_SOCIO, PASSWORD, login_payload


def iso(giorni):
    '''Data ISO (senza fuso, come le restituisce il servizio) a `giorni` da oggi'''
    return (datetime.datetime.now() + datetime.timedelta(days=giorni)).strftime('%Y-%m-%dT%H:%M:%S')


def anno(value, inizio, fine, modifiche_fino):
    return {
        'value': value, 'label': str(value), 'order': value,
        'start': iso(inizio), 'end': iso(fine), 'lastDateForEdit': iso(modifiche_fino),
        'sstart': f'inizio {value}', 'send': f'fine {value}',
    }


IN_CORSO = anno(6, -60, 300, 400)
PRECEDENTE_MODIFICABILE = anno(5, -425, -61, 30)
CHIUSO = anno(4, -790, -426, -300)


def client_con_anni(api, anni):
    api.post(f'{API_BASE_URL}/login', json=login_payload())
    api.get(f'{API_BASE_URL}/rendiconto/list', json=anni)
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login()
    client.load_anni_esercizio()
    return client


def test_tutti_gli_anni_con_stato(api):
    client = client_con_anni(api, [IN_CORSO, PRECEDENTE_MODIFICABILE, CHIUSO])
    stato = {a.id: (a.in_corso, a.modificabile) for a in client.anni_esercizio}
    assert stato == {6: (True, True), 5: (False, True), 4: (False, False)}


def test_predefinito_anno_in_corso(api):
    client = client_con_anni(api, [IN_CORSO, PRECEDENTE_MODIFICABILE, CHIUSO])
    assert client.anno_esercizio_active.id == 6


def test_predefinito_senza_anno_in_corso(api):
    # Es. il nuovo anno non è ancora stato aperto sul servizio
    client = client_con_anni(api, [PRECEDENTE_MODIFICABILE, CHIUSO])
    assert client.anno_esercizio_active.id == 5


def test_nessun_anno_utilizzabile(api):
    client = client_con_anni(api, [CHIUSO])
    assert client.anno_esercizio_active is None
    with pytest.raises(ToolBilancioNoAnnoError):
        client.load_conti()


def test_login_and_load_senza_anno_non_carica_conti(api):
    api.post(f'{API_BASE_URL}/login', json=login_payload())
    api.get(f'{API_BASE_URL}/rendiconto/list', json=[CHIUSO])
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login_and_load()
    assert len(api.calls) == 2
    assert client.conti == []


def test_select_anno_ricarica_con_rendicontoid(api_base):
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login_and_load()
    n = len(api_base.calls)
    client.select_anno_esercizio(5)
    assert client.anno_esercizio_active.id == 5
    nuove = api_base.calls[n:]
    assert len(nuove) == 2
    assert all(b'"rendicontoid": 5' in c.request.body for c in nuove)


def test_select_anno_inesistente(api_base):
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login_and_load()
    with pytest.raises(ValueError):
        client.select_anno_esercizio(99)


def test_ricarica_anni_mantiene_selezione(api):
    client = client_con_anni(api, [IN_CORSO, PRECEDENTE_MODIFICABILE, CHIUSO])
    client.select_anno_esercizio(5, reload=False)
    client.load_anni_esercizio()
    assert client.anno_esercizio_active.id == 5


@pytest.mark.parametrize('risposta', [False, True])
def test_anno_bloccato(api_base, risposta):
    api_base.post(f'{API_BASE_URL}/rendiconto/checkifnoteditable', json=risposta)
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login_and_load()
    assert client.is_anno_bloccato() is risposta
    body = api_base.calls[-1].request.body
    assert b'"rendicontoid": 6' in body and b'"contoid": 0' in body


def test_anno_bloccato_risposta_inattesa(api_base):
    api_base.post(f'{API_BASE_URL}/rendiconto/checkifnoteditable', body='boh')
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login_and_load()
    with pytest.raises(Exception, match='JSON|inatteso'):
        client.is_anno_bloccato()
