import pytest
import requests

from agesci_tool_bilancio_pyhelper import (
    ToolBilancioClient,
    ToolBilancioHttpError,
    ToolBilancioLoginError,
    ToolBilancioResponseError,
)
from agesci_tool_bilancio_pyhelper.main import API_BASE_URL, DEFAULT_TIMEOUT

from .conftest import CODICE_SOCIO, PASSWORD, login_payload


def test_login_errore_di_rete(api):
    api.post(f'{API_BASE_URL}/login', body=requests.exceptions.ConnectionError('irraggiungibile'))
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    with pytest.raises(ToolBilancioHttpError, match='Errore di rete'):
        client.login()


def test_login_timeout(api):
    api.post(f'{API_BASE_URL}/login', body=requests.exceptions.ReadTimeout())
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    with pytest.raises(ToolBilancioHttpError, match='ReadTimeout'):
        client.login()


@pytest.mark.parametrize('status', [400, 401, 403])
def test_login_credenziali_rifiutate(api, status):
    api.post(f'{API_BASE_URL}/login', status=status, body='Credenziali errate')
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    with pytest.raises(ToolBilancioLoginError):
        client.login()


def test_login_errore_server(api):
    api.post(f'{API_BASE_URL}/login', status=500, body='errore')
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    with pytest.raises(ToolBilancioHttpError, match='HTTP 500') as exc:
        client.login()
    assert not isinstance(exc.value, ToolBilancioLoginError)


def test_login_risposta_non_json(api):
    api.post(f'{API_BASE_URL}/login', body='<html>manutenzione</html>', content_type='text/html')
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    with pytest.raises(ToolBilancioResponseError):
        client.login()


def test_errori_non_contengono_la_password(api):
    api.post(f'{API_BASE_URL}/login', status=401, body='no')
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    with pytest.raises(ToolBilancioLoginError) as exc:
        client.login()
    assert PASSWORD not in str(exc.value)


def test_timeout_applicato_a_tutte_le_richieste(api_base):
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD, timeout=7)
    client.login_and_load()
    assert len(api_base.calls) == 5
    for call in api_base.calls:
        assert call.request.req_kwargs['timeout'] == 7


def test_timeout_predefinito(api):
    api.post(f'{API_BASE_URL}/login', json=login_payload())
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login()
    assert api.calls[0].request.req_kwargs['timeout'] == DEFAULT_TIMEOUT


def test_token_nelle_richieste_successive(api_base):
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login_and_load()
    assert 'Authorization' not in api_base.calls[0].request.headers
    for call in api_base.calls[1:]:
        assert call.request.headers['Authorization'] == f'Bearer {client.token}'


def test_errore_http_su_caricamento(api):
    api.post(f'{API_BASE_URL}/login', json=login_payload())
    api.get(f'{API_BASE_URL}/rendiconto/list', status=502, body='bad gateway')
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    with pytest.raises(ToolBilancioHttpError, match='HTTP 502'):
        client.login_and_load()


def test_tipi_conto_caricati_una_volta(api_base):
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login_and_load()
    client.select_anno_esercizio(5)
    percorsi = [c.request.url.removeprefix(API_BASE_URL) for c in api_base.calls]
    assert percorsi.count('/conto/tipi_conto') == 1
    assert client.tipi_conto[6] == 'Nuovo Tipo'
    assert {c.tipoconto_str for c in client.conti} == {'Banca', 'Cassa'}
