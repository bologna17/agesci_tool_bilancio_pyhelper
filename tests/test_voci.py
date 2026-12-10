import datetime
import json

import pytest

from agesci_tool_bilancio_pyhelper import ToolBilancioClient, ToolBilancioResponseError
from agesci_tool_bilancio_pyhelper.main import API_BASE_URL

from .conftest import CODICE_SOCIO, PASSWORD, voce

VOCI = [
    voce(3, '2026-12-05', uscita=1.0, descrizione='spese bancarie'),
    voce(1, '2026-10-15', entrata=120.0, idcategoria=10, descrizione='censimenti'),
    voce(2, '2026-11-20', idconto=238, uscita=45.5, idcategoria=11, descrizione='bolletta'),
    voce(4, '2026-12-05', entrata=0.01, descrizione='TEST'),
    {**voce(0, '2026-10-01', entrata=261.1, descrizione='Saldo Iniziale Calcolato'), 'is_saldoiniziale': True},
]


@pytest.fixture
def client(api_base):
    api_base.post(f'{API_BASE_URL}/vocecassa/listbyparams', json=VOCI)
    c = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    c.login_and_load()
    return c


def ids(voci):
    return [v.id for v in voci]


def test_tutte_ordinate_per_data(client):
    assert ids(client.list_voci()) == [1, 2, 3, 4]


def test_conto_passato_al_servizio(client, api_base):
    client.list_voci(conto=client.conti[1])
    assert b'"contoid": 238' in api_base.calls[-1].request.body
    client.list_voci()
    assert b'"contoid": 0' in api_base.calls[-1].request.body


def test_filtro_date_inclusive(client):
    voci = client.list_voci(data_da=datetime.date(2026, 11, 20), data_a=datetime.date(2026, 12, 4))
    assert ids(voci) == [2]
    assert ids(client.list_voci(data_da=datetime.date(2026, 12, 5))) == [3, 4]


def test_filtro_categoria(client):
    assert ids(client.list_voci(categoria=10)) == [1]
    assert ids(client.list_voci(categoria=client.categorie[1])) == [2]


def test_filtro_tipo(client):
    assert ids(client.list_voci(tipo='entrata')) == [1, 4]
    assert ids(client.list_voci(tipo='uscita')) == [2, 3]
    with pytest.raises(ValueError):
        client.list_voci(tipo='altro')


def test_importo_con_segno(client):
    importi = {v.id: v.importo for v in client.list_voci()}
    assert importi == {1: 120.0, 2: -45.5, 3: -1.0, 4: 0.01}


def test_conto_e_categoria_collegati(client):
    v = client.list_voci(categoria=10)[0]
    assert v.conto.label == 'CONTO BANCA'
    assert v.categoria.label == 'CENSIMENTI'


def test_risposta_inattesa(api_base):
    api_base.post(f'{API_BASE_URL}/vocecassa/listbyparams', json={'errore': 'x'})
    c = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    c.login_and_load()
    with pytest.raises(ToolBilancioResponseError):
        c.list_voci()


def test_voce_non_interpretabile(api_base):
    rotta = voce(9, '2026-12-01', uscita=1.0)
    del rotta['idconto']
    api_base.post(f'{API_BASE_URL}/vocecassa/listbyparams', json=[rotta])
    c = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    c.login_and_load()
    with pytest.raises(ToolBilancioResponseError, match='idconto'):
        c.list_voci()


def test_saldi_calcolati(client):
    assert 0 not in ids(client.list_voci())
    voci = client.list_voci(includi_saldi_calcolati=True)
    assert ids(voci) == [0, 1, 2, 3, 4]
    assert voci[0].is_saldo_calcolato and not voci[1].is_saldo_calcolato


def test_list_voci_altro_anno(client, api_base):
    api_base.post(f'{API_BASE_URL}/vocecassa/listbyparams', json=[])
    client.list_voci(anno=5)
    body = json.loads(api_base.calls[-1].request.body)
    assert body['rendicontoid'] == 5
    assert client.anno_esercizio_active.id == 6
    with pytest.raises(ValueError, match='inesistente'):
        client.list_voci(anno=99)


def test_list_voci_con_raccolte_fondi(client, api_base):
    rf = {**voce(0, '2025-11-10', uscita=30.0), 'descrizione': 'Raccolta fondi', 'idRaccoltaFondi': 77,
          'is_movimento_rf': True}
    saldo = {**voce(0, '2025-10-01', entrata=100.0), 'descrizione': 'Saldo Iniziale Calcolato',
             'is_saldoiniziale': True}
    api_base.replace('POST', f'{API_BASE_URL}/vocecassa/listbyparams',
                     json=[saldo, rf, voce(5, '2025-11-11', uscita=1.0)])
    voci = client.list_voci()
    assert json.loads(api_base.calls[-1].request.body)['loadMovimentiGroupedRF'] is True
    assert [(v.id, v.is_movimento_raccolta_fondi) for v in voci] == [(0, True), (5, False)]
    con_saldi = client.list_voci(includi_saldi_calcolati=True)
    assert [v.is_saldo_calcolato for v in con_saldi] == [True, False, False]
    assert round(sum(v.importo for v in con_saldi), 2) == 69.0
