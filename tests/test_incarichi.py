import pytest

from agesci_tool_bilancio_pyhelper import (
    ToolBilancioClient,
    ToolBilancioNoIncaricoError,
)
from agesci_tool_bilancio_pyhelper.main import API_BASE_URL

from .conftest import CODICE_SOCIO, PASSWORD, incarico, login_payload


def login_con_incarichi(api, incarichi):
    payload = login_payload()
    payload['userInfo']['incarichiSocio'] = incarichi
    api.post(f'{API_BASE_URL}/login', json=payload)
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login()
    return client


def test_descrizione_e_sola_lettura(api):
    client = login_con_incarichi(api, [
        incarico(2, 3, 'GRUPPO PROVA 1'),
        incarico(1, 2, 'COM ZONA PROVA'),
        incarico(0, 13, 'COM ZONA PROVA'),
    ])
    capo, tesoriere_zona, consultazione = client.accessi_incarichi
    assert capo.descrizione == 'Capo gruppo - GRUPPO PROVA 1'
    assert tesoriere_zona.descrizione == 'Tesoriere di zona - COM ZONA PROVA'
    assert consultazione.descrizione == 'Consultazione dati - COM ZONA PROVA'
    assert not capo.sola_lettura
    assert not tesoriere_zona.sola_lettura
    assert consultazione.sola_lettura


def test_predefinito_primo_incarico(api):
    client = login_con_incarichi(api, [
        incarico(2, 3, 'GRUPPO PROVA 1'),
        incarico(0, 13, 'COM ZONA PROVA'),
    ])
    assert client.accesso_incarico_active is client.accessi_incarichi[0]


def test_predefinito_salta_sola_lettura(api):
    client = login_con_incarichi(api, [
        incarico(0, 13, 'COM ZONA PROVA'),
        incarico(1, 2, 'COM ZONA PROVA'),
    ])
    assert client.accesso_incarico_active is client.accessi_incarichi[1]


def test_predefinito_solo_sola_lettura(api):
    client = login_con_incarichi(api, [incarico(0, 13, 'COM ZONA PROVA')])
    assert client.accesso_incarico_active is client.accessi_incarichi[0]


def test_nessun_incarico(api):
    client = login_con_incarichi(api, [])
    assert client.accessi_incarichi == []
    assert client.accesso_incarico_active is None
    with pytest.raises(ToolBilancioNoIncaricoError):
        client.load_conti()


def test_gruppozona_nome_dal_campo_nome(api):
    client = login_con_incarichi(api, [incarico(2, 3, 'GRUPPO PROVA 1')])
    assert client.accesso_incarico_active.to_payload()['gruppozona_nome'] == 'GRUPPO PROVA 1'


def test_payload_senza_dati_personali(api):
    client = login_con_incarichi(api, [incarico(2, 3, 'GRUPPO PROVA 1')])
    payload = client.accesso_incarico_active.to_payload()
    assert 'privato@example.org' not in str(payload)
    assert '00000000000' not in str(payload)


def test_select_incarico_ricarica_conti(api_base):
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login_and_load()
    chiamate_prima = len(api_base.calls)

    client.select_incarico(1)

    assert client.accesso_incarico_active is client.accessi_incarichi[1]
    nuove = api_base.calls[chiamate_prima:]
    assert [c.request.url.removeprefix(API_BASE_URL) for c in nuove] == [
        '/conto/listbyparams', '/vocecassa/categorie']
    assert b'"accessoTipo": 2' in nuove[0].request.body
    assert client.conti


def test_select_incarico_senza_ricarica(api_base):
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login_and_load()
    client.select_incarico(client.accessi_incarichi[1], reload=False)
    assert client.conti == [] and client.categorie == []


def test_select_incarico_inesistente(api_base):
    client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    client.login_and_load()
    with pytest.raises(ValueError):
        client.select_incarico(5)
