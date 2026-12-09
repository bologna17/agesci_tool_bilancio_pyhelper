import datetime
import json

import pytest

from agesci_tool_bilancio_pyhelper import (
    ContoCassa,
    DettagliVoce,
    ToolBilancioClient,
    ToolBilancioResponseError,
    ToolBilancioRifiutoError,
    VoceBilancio,
    create_localized_datetime,
)
from agesci_tool_bilancio_pyhelper.main import API_BASE_URL

from .conftest import CODICE_SOCIO, PASSWORD, conto, tipi_entrata_payload, tipi_uscita_payload, voce

SAVE = f'{API_BASE_URL}/vocecassa/save'
OGGI = datetime.date.today()


@pytest.fixture
def client(api_base):
    api_base.get(f'{API_BASE_URL}/vocecassa/tipi_entrata', json=tipi_entrata_payload())
    api_base.get(f'{API_BASE_URL}/vocecassa/tipi_uscita', json=tipi_uscita_payload())
    api_base.post(f'{API_BASE_URL}/rendiconto/checkifnoteditable', json=False)
    c = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    c.login_and_load()
    return c


def nuova_voce(client, **kwargs):
    # Incarico predefinito: capo gruppo, quindi tipo 300 (voce scout di gruppo)
    dati = dict(
        descrizione='TEST MCP',
        conto=client.conti[0],
        data_operazione=create_localized_datetime(OGGI.year, OGGI.month, OGGI.day),
        dati_uscita=DettagliVoce(importo=0.01, idtipo=300),
    )
    dati.update(kwargs)
    return VoceBilancio(**dati)


def salvate(api):
    return [c for c in api.calls if c.request.url == SAVE]


def test_inserimento_ok(client, api_base):
    api_base.post(SAVE, json=voce(555, str(OGGI), uscita=0.01, descrizione='TEST MCP'))
    inserita = client.post_voce(nuova_voce(client))
    assert inserita.id == 555
    assert inserita.importo == -0.01


def test_payload_inserimento(client, api_base):
    api_base.post(SAVE, json=voce(555, str(OGGI), uscita=0.01))
    client.post_voce(nuova_voce(client))
    body = json.loads(salvate(api_base)[0].request.body)
    assert body['req']['contoid'] == client.conti[0].id
    assert body['req']['rendicontoid'] == client.anno_esercizio_active.id
    v = body['vocecassa']
    assert v['u_importo'] == 0.01 and v['u_idtipo'] == 300 and v['e_importo'] is None
    assert v['u_descrizionetipo'] == 'A.2 Oneri bancari - gruppo'
    assert v['idcategoria'] is None
    assert 'id' not in v
    assert v['data_operazione'].startswith(str(OGGI))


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


# --- Validazione: nessuna di queste deve arrivare a /vocecassa/save

@pytest.mark.parametrize('modifiche, messaggio', [
    ({'conto': None}, 'conto'),
    ({'dati_uscita': None}, "entrata oppure un'uscita"),
    ({'dati_uscita': DettagliVoce(importo=0, idtipo=300)}, "entrata oppure un'uscita"),
    ({'dati_entrata': DettagliVoce(importo=5, idtipo=242)}, "entrata oppure un'uscita"),
    ({'dati_uscita': DettagliVoce(importo=1, idtipo=323)}, 'tipo 323'),  # tipo di zona, incarico di gruppo
    ({'dati_uscita': DettagliVoce(importo=1, idtipo=242)}, 'tipo 242'),  # tipo di entrata usato come uscita
    ({'data_operazione': create_localized_datetime(OGGI.year - 3, 1, 1)}, "fuori dall'anno"),
    ({'data_operazione': None}, 'data'),
    ({'id': 123}, 'già un id'),
])
def test_validazione(client, api_base, modifiche, messaggio):
    with pytest.raises(ValueError, match=messaggio):
        client.post_voce(nuova_voce(client, **modifiche))
    assert salvate(api_base) == []


def test_validazione_conto_non_attivo(client, api_base):
    conto_chiuso = ContoCassa.from_payload(conto(234, 'CONTO CHIUSO', nolongeractive=True))
    with pytest.raises(ValueError, match='conti attivi'):
        client.post_voce(nuova_voce(client, conto=conto_chiuso))
    assert salvate(api_base) == []


def test_validazione_incarico_sola_lettura(client, api_base):
    v = nuova_voce(client)
    client.select_incarico(2, reload=False)
    with pytest.raises(ValueError, match='sola lettura'):
        client.post_voce(v)
    assert salvate(api_base) == []


def test_validazione_anno_bloccato(client, api_base):
    api_base.replace('POST', f'{API_BASE_URL}/rendiconto/checkifnoteditable', json=True)
    with pytest.raises(ValueError, match='bloccato'):
        client.post_voce(nuova_voce(client))
    assert salvate(api_base) == []


def test_entrata_di_gruppo_valida(client, api_base):
    api_base.post(SAVE, json=voce(556, str(OGGI), entrata=10.0))
    client.post_voce(nuova_voce(client, dati_uscita=None, dati_entrata=DettagliVoce(importo=10.0, idtipo=242)))
    v = json.loads(salvate(api_base)[0].request.body)['vocecassa']
    assert v['e_idtipo'] == 242 and v['e_descrizionetipo'] == 'A.1 Quota associativa di Gruppo'


def test_senza_validazione(client, api_base):
    '''valida=False mantiene il comportamento precedente per gli script esistenti'''
    api_base.post(SAVE, json=voce(557, str(OGGI), uscita=1.0))
    client.post_voce(nuova_voce(client, dati_uscita=DettagliVoce(importo=1, idtipo=323)), valida=False)
    assert len(salvate(api_base)) == 1


# --- Eliminazione

DELETE = f'{API_BASE_URL}/vocecassa/delete'


@pytest.mark.parametrize('risposta', [{'json': 555}, {'body': '555', 'content_type': 'text/plain'}])
def test_eliminazione_ok(client, api_base, risposta):
    api_base.post(DELETE, **risposta)
    client.delete_voce(555, contoid=233)
    body = json.loads(api_base.calls[-1].request.body)
    assert body['voceCassaToDeleteId'] == 555
    assert body['req']['contoid'] == 233 and body['req']['rendicontoid'] == 6


def test_eliminazione_senza_contoid(client, api_base):
    api_base.post(DELETE, json=555)
    client.delete_voce(555)
    assert 'contoid' not in json.loads(api_base.calls[-1].request.body)['req']


@pytest.mark.parametrize('risposta', [
    {'json': 'Voce consolidata, impossibile eliminare'},
    {'body': 'Voce consolidata, impossibile eliminare', 'content_type': 'text/plain'},
])
def test_eliminazione_rifiutata(client, api_base, risposta):
    api_base.post(DELETE, **risposta)
    with pytest.raises(ToolBilancioRifiutoError, match='consolidata'):
        client.delete_voce(555, contoid=233)


def test_eliminazione_risposta_inattesa(client, api_base):
    api_base.post(DELETE, json={'id': 999})
    with pytest.raises(ToolBilancioResponseError):
        client.delete_voce(555)
