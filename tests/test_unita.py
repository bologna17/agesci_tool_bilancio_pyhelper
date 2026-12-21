import datetime
import json

import pytest

from agesci_tool_bilancio_pyhelper import DettagliVoce, Unita, VoceBilancio, create_localized_datetime
from agesci_tool_bilancio_pyhelper.main import API_BASE_URL

from .conftest import client_per_scrittura, voce

SAVE = f'{API_BASE_URL}/vocecassa/save'
LIST = f'{API_BASE_URL}/vocecassa/listbyparams'
OGGI = datetime.date.today()

# Forma dei dati delle unità nell'incarico restituito dal login, come li legge l'app web
UNITA_GRUPPO = [
    {'cun': 'L', 'prog': 1, 'nome': 'BRANCO SEEONEE'},
    {'cun': 'E', 'prog': 1, 'nome': 'REPARTO AQUILE'},
    {'cun': 'G', 'prog': 1, 'nome': 'GRUPPO PROVA 1'},
    {'cun': 'R', 'prog': None, 'nome': 'SENZA PROGRESSIVO'},
]


@pytest.fixture
def client(api_base):
    c = client_per_scrittura(api_base)
    c.user_info['incarichiSocio'][0]['dati']['unita'] = [dict(u) for u in UNITA_GRUPPO]
    return c


def inviata(api):
    return json.loads(next(c for c in api.calls if c.request.url == SAVE).request.body)


def nuova_voce(client, **kwargs):
    dati = dict(
        descrizione='TEST MCP',
        conto=client.conti[0],
        data_operazione=create_localized_datetime(OGGI.year, OGGI.month, OGGI.day),
        dati_uscita=DettagliVoce(importo=0.01, idtipo=300),
    )
    return VoceBilancio(**{**dati, **kwargs})


def con_unita(raw, codice, nome):
    return {**raw, 'unita_codice': codice, 'unita_nome': nome, 'unitaFullName': f'{codice} - {nome}'}


def test_elenco_unita_come_app_web(client):
    unita = client.get_unita()
    assert [u.codice for u in unita] == ['E1', 'G1', 'L1']
    assert [u.label for u in unita] == ['E1 - REPARTO AQUILE', 'Gruppo G1', 'L1 - BRANCO SEEONEE']
    assert unita[1].is_gruppo and unita[1].nome == 'GRUPPO PROVA 1'


def test_unita_solo_per_incarichi_di_gruppo(client):
    client.select_incarico(1, reload=False)  # tesoriere di zona
    assert client.get_unita() == []


def test_unita_dallo_storico_dell_anno(client):
    dati = client.user_info['incarichiSocio'][0]['dati']
    fine = client.anno_esercizio_active.end.year
    dati['unita'] = []
    dati['storicoUnita'] = [
        {'anno': fine, 'cun': 'R', 'prog': 1, 'nome': 'CLAN ANNO ATTIVO'},
        {'anno': fine, 'cun': 'G', 'prog': 1, 'nome': 'GRUPPO PROVA 1'},
        {'anno': fine - 1, 'cun': 'L', 'prog': 2, 'nome': 'BRANCO ANNO PRIMA'},
    ]
    assert [u.codice for u in client.get_unita()] == ['G1', 'R1']
    dati['storicoUnita'][1]['nome'] = ''
    assert [(u.label, u.nome) for u in client.get_unita()][0] == ('Gruppo G1', '')
    client.select_anno_esercizio(5, reload=False)
    assert [u.codice for u in client.get_unita()] == ['L2']


def test_storico_senza_anno_usa_unita(client):
    client.user_info['incarichiSocio'][0]['dati']['storicoUnita'] = [{'anno': 1990, 'cun': 'R', 'prog': 1}]
    assert [u.codice for u in client.get_unita()] == ['E1', 'G1', 'L1']


def test_unita_assenti(client):
    client.user_info['incarichiSocio'][0]['dati'].pop('unita')
    assert client.get_unita() == []


def test_inserimento_con_unita(client, api_base):
    api_base.post(SAVE, json=con_unita(voce(555, str(OGGI), uscita=0.01), 'L1', 'BRANCO SEEONEE'))
    inserita = client.post_voce(nuova_voce(client, unita_codice=' l1 '))
    v = inviata(api_base)['vocecassa']
    assert v['unita_codice'] == 'L1' and v['unita_nome'] == 'BRANCO SEEONEE'
    assert inserita.unita_codice == 'L1'


def test_inserimento_senza_unita(client, api_base):
    api_base.post(SAVE, json=voce(555, str(OGGI), uscita=0.01))
    client.post_voce(nuova_voce(client, unita_nome='nome senza codice'))
    v = inviata(api_base)['vocecassa']
    assert v['unita_codice'] is None and v['unita_nome'] is None


def test_inserimento_unita_inesistente(client, api_base):
    with pytest.raises(ValueError, match='"C1".*E1, G1, L1'):
        client.post_voce(nuova_voce(client, unita_codice='C1'))
    with pytest.raises(ValueError, match='"R"'):
        client.valida_voce(nuova_voce(client, unita_codice='R'))
    assert not any(c.request.url == SAVE for c in api_base.calls)


def test_inserimento_unita_con_incarico_di_zona(client, api_base):
    client.select_incarico(1)
    voce_zona = nuova_voce(client, unita_codice='L1', dati_uscita=DettagliVoce(importo=0.01, idtipo=323))
    with pytest.raises(ValueError, match="non si assegnano a un'unità"):
        client.valida_voce(voce_zona)


def test_modifica_unita(client, api_base):
    originale = con_unita(voce(555, str(OGGI), uscita=5.0), 'L1', 'BRANCO SEEONEE')
    api_base.post(LIST, json=[originale])
    api_base.post(SAVE, json=con_unita(originale, 'E1', 'REPARTO AQUILE'))

    salvata = client.update_voce(555, unita='e1')

    assert inviata(api_base)['vocecassa'] == {**originale, 'unita_codice': 'E1', 'unita_nome': 'REPARTO AQUILE'}
    assert salvata.unita_codice == 'E1'


def test_togli_unita(client, api_base):
    originale = con_unita(voce(555, str(OGGI), uscita=5.0), 'L1', 'BRANCO SEEONEE')
    api_base.post(LIST, json=[originale])
    api_base.post(SAVE, json=voce(555, str(OGGI), uscita=5.0))
    client.update_voce(555, unita=None)
    v = inviata(api_base)['vocecassa']
    assert v['unita_codice'] is None and v['unita_nome'] is None


def test_unita_invariata_se_non_indicata(client, api_base):
    originale = con_unita(voce(555, str(OGGI), uscita=5.0), 'X9', 'UNITA SCIOLTA')
    api_base.post(LIST, json=[originale])
    api_base.post(SAVE, json=originale)
    client.update_voce(555, descrizione='nuova')
    v = inviata(api_base)['vocecassa']
    assert v['unita_codice'] == 'X9' and v['unita_nome'] == 'UNITA SCIOLTA'


def test_modifica_unita_solo_verifica(client, api_base):
    api_base.post(LIST, json=[con_unita(voce(555, str(OGGI), uscita=5.0), 'L1', 'BRANCO SEEONEE')])
    dopo = client.update_voce(555, unita=Unita('G1', 'G', 'GRUPPO PROVA 1'), solo_verifica=True)
    assert dopo.unita_codice == 'G1' and dopo.unita_nome == 'GRUPPO PROVA 1' and dopo.unita_full_name is None
    assert not any(c.request.url == SAVE for c in api_base.calls)


def test_modifica_unita_inesistente(client, api_base):
    api_base.post(LIST, json=[voce(555, str(OGGI), uscita=5.0)])
    with pytest.raises(ValueError, match='"C1"'):
        client.update_voce(555, unita='C1')


def test_togli_unita_con_incarico_di_zona(client, api_base):
    client.select_incarico(1, reload=False)
    client.conti = client.list_conti_tutti()
    client.tipi_voce = None
    api_base.post(LIST, json=[con_unita(voce(555, str(OGGI), uscita=5.0), 'L1', 'BRANCO SEEONEE')])
    with pytest.raises(ValueError, match="non si assegnano a un'unità"):
        client.update_voce(555, unita=None)


def test_filtro_unita(client, api_base):
    api_base.post(LIST, json=[
        con_unita(voce(1, str(OGGI), uscita=1.0), 'L1', 'BRANCO'),
        con_unita(voce(2, str(OGGI), uscita=2.0), 'E1', 'REPARTO'),
        voce(3, str(OGGI), uscita=3.0),
    ])
    assert [v.id for v in client.list_voci(unita='l1')] == [1]
    assert [v.id for v in client.list_voci(senza_unita=True)] == [3]
    with pytest.raises(ValueError, match='non entrambi'):
        client.list_voci(unita='L1', senza_unita=True)
