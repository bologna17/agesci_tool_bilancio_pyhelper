'''Categorie, conti e giroconti, con un servizio simulato che tiene lo stato tra una chiamata e l'altra'''
import datetime
import json

import pytest

from agesci_tool_bilancio_pyhelper import INVARIATO, ToolBilancioResponseError, ToolBilancioRifiutoError
from agesci_tool_bilancio_pyhelper.main import API_BASE_URL

from .conftest import categorie_payload, client_per_scrittura, conti_payload, conto, voce

OGGI = datetime.date.today()


def giroconto(id, da, a, importo, data, note=None):
    nomi = {233: 'CONTO BANCA', 238: 'CASSA CONTANTI'}
    return {
        'girocontoId': id, 'fromVoceCassaId': id * 10, 'fromContoId': da, 'fromConto': nomi.get(da),
        'fromTipoContoId': da, 'fromTipoConto': 'Banca', 'toVoceCassaId': id * 10 + 1, 'toContoId': a,
        'toConto': nomi.get(a), 'toTipoContoId': a, 'toTipoConto': 'Cassa', 'importo': importo,
        'dataEffettuazione': f'{data}T00:00:00', 'note': note, 'nomeRegione': None, 'nomeZona': 'ZONA PROVA',
        'nomeGruppo': 'GRUPPO PROVA 1', 'nomeUnita': None,
    }


class Servizio:
    '''Stato simulato di Tool Bilancio: categorie, conti, giroconti e voci'''

    def __init__(self, api):
        self.api = api
        self.categorie = categorie_payload()
        self.conti = conti_payload()
        self.giroconti = []
        self.voci = []
        self.rifiuto = None
        self.prossimo_id = 900
        for path, gestore in (
            ('/vocecassa/categorie', lambda b: self.categorie),
            ('/vocecassa/saveCategoria', self.save_categoria),
            ('/vocecassa/deleteCategoria', self.delete_categoria),
            ('/conto/listbyparams', lambda b: self.conti),
            ('/conto/save', self.save_conto),
            ('/conto/delete', self.delete_conto),
            ('/conto/girocontibyparams', lambda b: self.giroconti),
            ('/conto/saveGiroconto', self.save_giroconto),
            ('/conto/deleteGiroconto', self.delete_giroconto),
            ('/vocecassa/listbyparams', lambda b: self.voci),
        ):
            # Le risposte fisse registrate per il login lasciano il posto a quelle simulate
            api.remove('POST', f'{API_BASE_URL}{path}')
            api.add_callback('POST', f'{API_BASE_URL}{path}', callback=self._gestisci(gestore),
                             content_type='application/json')

    def _gestisci(self, gestore):
        def callback(request):
            if self.rifiuto is not None and request.url.split('/api')[1] in (
                    '/vocecassa/saveCategoria', '/vocecassa/deleteCategoria', '/conto/save', '/conto/delete',
                    '/conto/saveGiroconto', '/conto/deleteGiroconto'):
                return 200, {}, json.dumps(self.rifiuto)
            return 200, {}, json.dumps(gestore(json.loads(request.body or '{}')))
        return callback

    def _nuovo_id(self):
        self.prossimo_id += 1
        return self.prossimo_id

    def save_categoria(self, body):
        dati = body['categoria']
        if dati.get('value'):
            next(c for c in self.categorie if c['value'] == dati['value'])['label'] = dati['label']
        else:
            self.categorie.append({**dati, 'value': self._nuovo_id(), 'nomeUnita': None})
        return dati

    def delete_categoria(self, body):
        self.categorie = [c for c in self.categorie if c['value'] != body['categoriaToDeleteId']]
        return body['categoriaToDeleteId']

    def save_conto(self, body):
        dati = body['conto']
        if dati.get('value'):
            i = next(i for i, c in enumerate(self.conti) if c['value'] == dati['value'])
            self.conti[i] = {**self.conti[i], **dati, 'nolongeractive': bool(dati.get('data_fine_attivita'))}
        else:
            nuovo = conto(self._nuovo_id(), dati['label'], dati['idtipoconto'], dati['tipoconto'])
            self.conti.append({**nuovo, **dati, 'value': nuovo['value']})
        return dati

    def delete_conto(self, body):
        self.conti = [c for c in self.conti if c['value'] != body['contoToDeleteId']]
        return body['contoToDeleteId']

    def save_giroconto(self, body):
        dati = body['giroconto']
        if dati.get('girocontoId'):
            i = next(i for i, g in enumerate(self.giroconti) if g['girocontoId'] == dati['girocontoId'])
            self.giroconti[i] = dati
        else:
            self.giroconti.append({**giroconto(self._nuovo_id(), 0, 0, 0, OGGI), **dati,
                                   'girocontoId': self.prossimo_id})
        return dati

    def delete_giroconto(self, body):
        self.giroconti = [g for g in self.giroconti if g['girocontoId'] != body['giroContoToDeleteId']]
        return body['giroContoToDeleteId']

    def inviati(self, path):
        return [json.loads(c.request.body) for c in self.api.calls if c.request.url == f'{API_BASE_URL}{path}']


@pytest.fixture
def client(api_base):
    return client_per_scrittura(api_base)


@pytest.fixture
def tb(client, api_base):
    return Servizio(api_base)


# --- Categorie

def test_crea_categoria(client, tb):
    nuova = client.save_categoria('  Tende reparto ')
    assert nuova.label == 'Tende reparto' and nuova.id == 901
    body = tb.inviati('/vocecassa/saveCategoria')[0]
    assert body['categoria'] == {'label': 'Tende reparto'}
    assert body['req']['rendicontoid'] == 6 and body['req']['contoid'] == 0
    assert 'Tende reparto' in [c.label for c in client.categorie]


def test_rinomina_categoria(client, tb):
    client.save_categoria('Censimenti 2027', categoria=10)
    body = tb.inviati('/vocecassa/saveCategoria')[0]
    assert body['categoria']['value'] == 10 and body['categoria']['label'] == 'Censimenti 2027'


@pytest.mark.parametrize('nome, categoria, messaggio', [
    ('', None, 'obbligatorio'),
    ('censimenti', None, 'Esiste già'),
    ('x' * 101, None, 'troppo lungo'),
    ('Nuovo nome', 99, 'non esiste'),
])
def test_categoria_non_valida(client, tb, nome, categoria, messaggio):
    with pytest.raises(ValueError, match=messaggio):
        client.save_categoria(nome, categoria=categoria)
    assert tb.inviati('/vocecassa/saveCategoria') == []


def test_rinomina_con_stesso_nome_ammessa(client, tb):
    client.save_categoria('CENSIMENTI', categoria=10)
    assert len(tb.inviati('/vocecassa/saveCategoria')) == 1


def test_elimina_categoria(client, tb):
    client.delete_categoria(11)
    assert tb.inviati('/vocecassa/deleteCategoria')[0]['categoriaToDeleteId'] == 11
    assert 11 not in [c.id for c in client.categorie]


def test_elimina_categoria_inesistente(client, tb):
    with pytest.raises(ValueError, match='99'):
        client.delete_categoria(99)


def test_categoria_rifiutata(client, tb):
    tb.rifiuto = 'Categoria in uso'
    with pytest.raises(ToolBilancioRifiutoError, match='in uso'):
        client.delete_categoria(11)


def test_scritture_con_incarico_sola_lettura(client, tb):
    client.select_incarico(2, reload=False)
    with pytest.raises(ValueError, match='sola lettura'):
        client.save_categoria('X')
    with pytest.raises(ValueError, match='sola lettura'):
        client.save_conto('X', descrizione='x', idtipoconto=4, data_inizio=OGGI)


# --- Conti

def test_crea_conto(client, tb):
    nuovo = client.save_conto('Tende reparto', descrizione='Fondi per le tende', idtipoconto=4,
                              data_inizio=datetime.date(2026, 10, 1))
    assert nuovo.label == 'Tende reparto' and nuovo.idtipoconto == 4
    dati = tb.inviati('/conto/save')[0]['conto']
    assert dati['label'] == 'Tende reparto' and dati['descrizione'] == 'Fondi per le tende'
    assert dati['idtipoconto'] == 4 and dati['tipoconto'] == 'Altro Digitale'
    assert dati['data_inizio_attivita'] == '2026-10-01T00:00:00.000Z' and dati['data_fine_attivita'] is None
    assert dati['codiceUnita'] is None and 'value' not in dati
    assert 'Tende reparto' in [c.label for c in client.conti]


def test_modifica_conto(client, tb):
    client.save_conto(conto=233, descrizione='IBAN nuovo')
    dati = tb.inviati('/conto/save')[0]['conto']
    assert dati['value'] == 233 and dati['descrizione'] == 'IBAN nuovo' and dati['label'] == 'CONTO BANCA'
    assert dati['data_inizio_attivita'] == '2020-01-01T00:00:00.000Z' and dati['data_fine_attivita'] is None


def test_chiudi_conto(client, tb):
    chiuso = client.save_conto(conto=238, data_fine=datetime.date(2026, 9, 30))
    assert tb.inviati('/conto/save')[0]['conto']['data_fine_attivita'] == '2026-09-30T00:00:00.000Z'
    assert chiuso.nolongeractive and 238 not in [c.id for c in client.conti]


@pytest.mark.parametrize('argomenti, messaggio', [
    ({'nome': 'X'}, 'servono nome'),
    ({'nome': 'conto banca', 'descrizione': 'x', 'idtipoconto': 4, 'data_inizio': OGGI}, 'Esiste già'),
    ({'nome': 'X', 'descrizione': 'x', 'idtipoconto': 9, 'data_inizio': OGGI}, 'Tipo di conto 9'),
    ({'nome': 'X', 'descrizione': ' ', 'idtipoconto': 4, 'data_inizio': OGGI}, 'descrizione del conto'),
    ({'conto': 999, 'descrizione': 'x'}, 'non esiste'),
    ({'conto': 233, 'data_fine': datetime.date(2019, 1, 1)}, 'non può precedere'),
])
def test_conto_non_valido(client, tb, argomenti, messaggio):
    with pytest.raises(ValueError, match=messaggio):
        client.save_conto(**argomenti)
    assert tb.inviati('/conto/save') == []


def test_limite_conti_zona(client, tb):
    client.select_incarico(1, reload=False)
    tb.conti = [conto(1000 + i, f'C{i}') for i in range(16)]
    with pytest.raises(ValueError, match='massimo di conti aperti \\(16\\)'):
        client.save_conto('Nuovo', descrizione='x', idtipoconto=4, data_inizio=OGGI)
    tb.conti[0]['nolongeractive'] = True
    client.select_anno_esercizio(6)
    client.save_conto('Nuovo', descrizione='x', idtipoconto=4, data_inizio=OGGI)


def test_limite_conti_gruppo_per_unita(client, tb):
    client.user_info['incarichiSocio'][0]['dati']['unita'] = [{'cun': 'L', 'prog': 1}]
    tb.conti = [conto(1000 + i, f'C{i}') for i in range(4)]
    with pytest.raises(ValueError, match='\\(4\\)'):
        client.save_conto('Nuovo', descrizione='x', idtipoconto=4, data_inizio=OGGI)


def test_elimina_conto(client, tb):
    client.delete_conto(238)
    assert tb.inviati('/conto/delete')[0]['contoToDeleteId'] == 238
    assert 238 not in [c.id for c in client.list_conti_tutti()]


def test_elimina_conto_con_voci(client, tb):
    tb.voci = [voce(1, str(OGGI), idconto=238, uscita=5.0)]
    with pytest.raises(ValueError, match='1 voci'):
        client.delete_conto(238)
    assert tb.inviati('/conto/delete') == []


def test_elimina_conto_con_giroconti(client, tb):
    tb.giroconti = [giroconto(5, 233, 238, 10.0, OGGI)]
    with pytest.raises(ValueError, match='giroconti'):
        client.delete_conto(238)


def test_conto_non_salvato(client, tb):
    tb.api.remove('POST', f'{API_BASE_URL}/conto/save')
    tb.api.post(f'{API_BASE_URL}/conto/save', json={})
    with pytest.raises(ToolBilancioResponseError, match='non risulta salvato'):
        client.save_conto('Fantasma', descrizione='x', idtipoconto=4, data_inizio=OGGI)


def test_list_conti_tutti_comprende_i_chiusi(client, tb):
    tb.conti.append({**conto(777, 'MODELLO D 21-22'), 'isdummy': True})
    ids = [c.id for c in client.list_conti_tutti()]
    assert 234 in ids and 777 not in ids


# --- Giroconti

def test_list_giroconti(client, tb):
    tb.giroconti = [giroconto(6, 238, 233, 20.0, OGGI, 'versamento'), giroconto(5, 233, 238, 105.0, OGGI)]
    g = client.list_giroconti()
    assert [x.id for x in g] == [5, 6]
    assert (g[0].da_conto_id, g[0].a_conto_id, g[0].importo, g[0].da_voce_id, g[0].a_voce_id) == (
        233, 238, 105.0, 50, 51)
    assert g[1].note == 'versamento' and g[1].da_conto == 'CASSA CONTANTI'


def test_crea_giroconto(client, tb):
    nuovo = client.save_giroconto(233, 238, 50.004, OGGI, note=' prelievo ')
    assert nuovo.id == 901 and nuovo.importo == 50.0
    body = tb.inviati('/conto/saveGiroconto')[0]
    g = body['giroconto']
    assert (g['fromContoId'], g['toContoId'], g['importo'], g['note']) == (233, 238, 50.0, 'prelievo')
    assert g['dataEffettuazione'] == f'{OGGI}T00:00:00.000Z' and 'girocontoId' not in g
    assert body['req']['filterbydate'] is True and body['req']['rendicontoid'] == 6


def test_modifica_giroconto(client, tb):
    tb.giroconti = [giroconto(5, 233, 238, 105.0, OGGI)]
    salvato = client.save_giroconto(importo=110, giroconto=5)
    g = tb.inviati('/conto/saveGiroconto')[0]['giroconto']
    assert g['girocontoId'] == 5 and g['importo'] == 110 and g['fromContoId'] == 233 and g['note'] is None
    assert salvato.importo == 110


@pytest.mark.parametrize('argomenti, messaggio', [
    ({'da_conto': 233, 'a_conto': 233, 'importo': 1, 'data': OGGI}, 'coincidono'),
    ({'da_conto': 233, 'a_conto': 234, 'importo': 1, 'data': OGGI}, 'conto 234'),
    ({'da_conto': 233, 'a_conto': 238, 'importo': 0, 'data': OGGI}, 'maggiore di zero'),
    ({'da_conto': 233, 'a_conto': 238, 'importo': 1, 'data': datetime.date(OGGI.year - 3, 1, 1)}, "fuori dall'anno"),
    ({'da_conto': 233, 'importo': 1, 'data': OGGI}, 'servono'),
    ({'importo': 1, 'giroconto': 99}, 'giroconto 99'),
])
def test_giroconto_non_valido(client, tb, argomenti, messaggio):
    with pytest.raises(ValueError, match=messaggio):
        client.save_giroconto(**argomenti)
    assert tb.inviati('/conto/saveGiroconto') == []


def test_giroconto_anno_bloccato(client, tb, api_base):
    api_base.replace('POST', f'{API_BASE_URL}/rendiconto/checkifnoteditable', json=True)
    with pytest.raises(ValueError, match='bloccato'):
        client.save_giroconto(233, 238, 1, OGGI)


def test_elimina_giroconto(client, tb):
    tb.giroconti = [giroconto(5, 233, 238, 105.0, OGGI)]
    client.delete_giroconto(5)
    assert tb.inviati('/conto/deleteGiroconto')[0]['giroContoToDeleteId'] == 5
    assert tb.giroconti == []


def test_elimina_giroconto_rifiutato(client, tb):
    tb.giroconti = [giroconto(5, 233, 238, 105.0, OGGI)]
    tb.rifiuto = 'Rendiconto chiuso'
    with pytest.raises(ToolBilancioRifiutoError, match='chiuso'):
        client.delete_giroconto(5)


def test_note_invariate_di_default():
    assert repr(INVARIATO) == 'INVARIATO'


def test_giroconto_solo_verifica(client, tb):
    g = client.save_giroconto(233, 238, 3, OGGI, note='x', solo_verifica=True)
    assert (g.id, g.da_conto_id, g.a_conto_id, g.importo, g.note) == (0, 233, 238, 3.0, 'x')
    assert tb.inviati('/conto/saveGiroconto') == []
