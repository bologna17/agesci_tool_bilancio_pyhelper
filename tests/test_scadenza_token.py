import datetime
import time

import pytest

from agesci_tool_bilancio_pyhelper import ToolBilancioClient
from agesci_tool_bilancio_pyhelper.main import API_BASE_URL

from .conftest import CODICE_SOCIO, PASSWORD, login_payload, make_token


@pytest.fixture
def fuso_roma(monkeypatch):
    '''Simula un PC con l'ora italiana (UTC+1/+2), dove il vecchio confronto sbagliava.'''
    monkeypatch.setenv('TZ', 'Europe/Rome')
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def login_con_scadenza(api, delta):
    api.post(f'{API_BASE_URL}/login', json=login_payload(make_token(exp_in=delta)))
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login()
    return client


def test_scadenza_in_utc(api, fuso_roma):
    client = login_con_scadenza(api, datetime.timedelta(days=7))
    assert client.token_expires_at.tzinfo is not None
    attesa = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=7)
    assert abs((client.token_expires_at - attesa).total_seconds()) < 5


def test_token_scaduto_da_poco_non_valido(api, fuso_roma):
    # Scaduto da 30 minuti: con il confronto ora locale/UTC risultava ancora valido
    client = login_con_scadenza(api, datetime.timedelta(minutes=-30))
    assert not client.is_authenticated()


def test_token_valido(api, fuso_roma):
    client = login_con_scadenza(api, datetime.timedelta(minutes=30))
    assert client.is_authenticated()
