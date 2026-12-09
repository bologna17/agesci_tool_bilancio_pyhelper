import datetime
import json

import pytest

from agesci_tool_bilancio_pyhelper import (
    DettagliVoce,
    ToolBilancioClient,
    ToolBilancioResponseError,
    ToolBilancioRifiutoError,
    VoceBilancio,
    create_localized_datetime,
)
from agesci_tool_bilancio_pyhelper.main import API_BASE_URL

from .conftest import CODICE_SOCIO, PASSWORD, voce

SAVE = f'{API_BASE_URL}/vocecassa/save'


@pytest.fixture
def client(api_base):
    c = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    c.login_and_load()
    return c


def nuova_voce(client):
    return VoceBilancio(
        descrizione='TEST MCP',
        conto=client.conti[0],
        categoria=client.categorie[0],
        data_operazione=create_localized_datetime(2026, 12, 5),
        dati_uscita=DettagliVoce(importo=0.01, idtipo=323),
    )


def test_inserimento_ok(client, api_base):
    api_base.post(SAVE, json=voce(555, '2026-12-05', uscita=0.01, descrizione='TEST MCP'))
    inserita = client.post_voce(nuova_voce(client))
    assert inserita.id == 555
    assert inserita.importo == -0.01


@pytest.mark.parametrize('risposta', [
    {'body': 'Non è possibile inserire operazioni in un rendiconto chiuso', 'content_type': 'text/plain'},
    {'json': 'Data operazione fuori dal periodo del rendiconto'},
])
def test_inserimento_rifiutato_con_messaggio(client, api_base, risposta):
    api_base.post(SAVE, **risposta)
    with pytest.raises(ToolBilancioRifiutoError, match='rifiutato dal servizio: .*(chiuso|periodo)'):
        client.post_voce(nuova_voce(client))


def test_inserimento_risposta_vuota(client, api_base):
    api_base.post(SAVE, body='')
    with pytest.raises(ToolBilancioRifiutoError, match='nessun messaggio'):
        client.post_voce(nuova_voce(client))


def test_inserimento_risposta_inattesa(client, api_base):
    api_base.post(SAVE, json=[1, 2])
    with pytest.raises(ToolBilancioResponseError):
        client.post_voce(nuova_voce(client))


def test_inserimento_senza_conto(client):
    v = nuova_voce(client)
    v.conto = None
    with pytest.raises(ValueError):
        client.post_voce(v)


def test_payload_inserimento(client, api_base):
    api_base.post(SAVE, json=voce(555, '2026-12-05', uscita=0.01))
    client.post_voce(nuova_voce(client))
    body = json.loads(api_base.calls[-1].request.body)
    assert body['req']['contoid'] == client.conti[0].id
    assert body['req']['rendicontoid'] == client.anno_esercizio_active.id
    assert body['vocecassa']['u_importo'] == 0.01
    assert body['vocecassa']['u_idtipo'] == 323
    assert body['vocecassa']['e_importo'] is None
    assert 'id' not in body['vocecassa']
    assert body['vocecassa']['data_operazione'].startswith(str(datetime.date(2026, 12, 5)))
