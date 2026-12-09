import datetime

import pytest

from agesci_tool_bilancio_pyhelper import ToolBilancioClient
from agesci_tool_bilancio_pyhelper.main import API_BASE_URL

from .conftest import CODICE_SOCIO, PASSWORD, anni_payload, login_payload, make_token


def test_password_al_login_non_conservata(api):
    api.post(f'{API_BASE_URL}/login', json=login_payload())
    client = ToolBilancioClient(CODICE_SOCIO)
    client.login(PASSWORD)
    assert client.is_authenticated()
    assert client.password is None
    assert PASSWORD not in str(vars(client))
    assert b'"password": "password-finta"' in api.calls[0].request.body


def test_login_senza_password(api):
    client = ToolBilancioClient(CODICE_SOCIO)
    with pytest.raises(ValueError):
        client.login()
    assert len(api.calls) == 0


def test_compatibilita_password_nel_costruttore(api_base):
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login_and_load()
    assert client.is_authenticated() and client.conti


def test_from_token_senza_chiamate(api):
    payload = login_payload()
    client = ToolBilancioClient.from_token(payload['accessToken'], payload['userInfo'])
    assert len(api.calls) == 0
    assert client.is_authenticated()
    assert client.usercode == CODICE_SOCIO
    assert client.password is None
    assert len(client.accessi_incarichi) == 3
    assert client.accesso_incarico_active is client.accessi_incarichi[0]


def test_from_token_poi_load(api):
    payload = login_payload()
    api.get(f'{API_BASE_URL}/rendiconto/list', json=anni_payload())
    api.get(f'{API_BASE_URL}/conto/tipi_conto', json=[])
    api.post(f'{API_BASE_URL}/conto/listbyparams', json=[])
    api.post(f'{API_BASE_URL}/vocecassa/categorie', json=[])
    client = ToolBilancioClient.from_token(payload['accessToken'], payload['userInfo'])
    client.load()
    assert [c.request.url.removeprefix(API_BASE_URL) for c in api.calls] == [
        '/rendiconto/list', '/conto/tipi_conto', '/conto/listbyparams', '/vocecassa/categorie']
    assert all(c.request.headers['Authorization'] == f'Bearer {payload["accessToken"]}' for c in api.calls)


def test_from_token_scaduto(api):
    payload = login_payload(make_token(exp_in=datetime.timedelta(minutes=-1)))
    client = ToolBilancioClient.from_token(payload['accessToken'], payload['userInfo'])
    assert not client.is_authenticated()


def test_sessione_riutilizzabile(api):
    '''Token e user_info di un client bastano a ricrearne un altro equivalente'''
    api.post(f'{API_BASE_URL}/login', json=login_payload())
    originale = ToolBilancioClient(CODICE_SOCIO)
    originale.login(PASSWORD)
    copia = ToolBilancioClient.from_token(originale.token, originale.user_info)
    assert copia.token_expires_at == originale.token_expires_at
    assert copia.accessi_incarichi == originale.accessi_incarichi
