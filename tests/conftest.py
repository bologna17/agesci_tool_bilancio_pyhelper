'''
Dati finti con la stessa forma delle risposte reali di Tool Bilancio.
Nessun test chiama il servizio vero: tutte le richieste HTTP sono intercettate da `responses`.
'''
import datetime

import jwt
import pytest
import responses

from agesci_tool_bilancio_pyhelper.main import API_BASE_URL

CODICE_SOCIO = '123456'
PASSWORD = 'password-finta'


def make_token(exp_in: datetime.timedelta = datetime.timedelta(days=7)) -> str:
    now = datetime.datetime.now(datetime.timezone.utc)
    claims = {
        'Id': '1', 'Username': CODICE_SOCIO, 'aud': 'test', 'iss': 'test', 'jti': 'x',
        'iat': int(now.timestamp()), 'nbf': int(now.timestamp()), 'exp': int((now + exp_in).timestamp()),
    }
    return jwt.encode(claims, 'chiave-finta-di-almeno-64-byte-per-hs512-' + 'x' * 32, algorithm='HS512')


def incarico(tipo_incarico, accesso_tipo, nome, codice_unita=None):
    return {
        'tipoIncarico': tipo_incarico,
        'accessoTipo': accesso_tipo,
        'codiceUnita': codice_unita,
        'selected': False,
        'dati': {
            'creg': 'F', 'czona': 1, 'ord': 17, 'nome': nome,
            'nomeGruppo': nome, 'nomeRegione': 'EMILIA ROMAGNA', 'nomeZona': 'ZONA PROVA',
            'codiceFiscale': '00000000000', 'email': 'privato@example.org', 'unita': [],
        },
    }


def login_payload(token=None):
    return {
        'accessToken': token or make_token(),
        'username': CODICE_SOCIO,
        'version': '1',
        'userInfo': {
            'codiceSocio': int(CODICE_SOCIO),
            'tipoIncarico': 0,
            'incarichiSocio': [
                incarico(2, 3, 'GRUPPO PROVA 1'),
                incarico(1, 2, 'COM ZONA PROVA'),
                incarico(0, 13, 'COM ZONA PROVA'),
            ],
        },
    }


def anno(value, start_year, edit_until):
    return {
        'value': value,
        'label': f'{start_year}-{start_year + 1 - 2000}',
        'order': value,
        'start': f'{start_year}-10-01T00:00:00',
        'end': f'{start_year + 1}-09-30T23:59:59',
        'lastDateForEdit': edit_until,
        'sstart': f'01/10/{start_year}',
        'send': f'30/09/{start_year + 1}',
    }


def anni_payload(oggi=None):
    '''Due anni modificabili insieme (in corso e precedente) e uno chiuso, relativi alla data di oggi.'''
    oggi = oggi or datetime.date.today()
    inizio = oggi.year if oggi.month >= 10 else oggi.year - 1
    return [
        anno(6, inizio, f'{inizio + 2}-01-14T23:59:59'),
        anno(5, inizio - 1, f'{inizio + 1}-01-14T23:59:59'),
        anno(4, inizio - 2, f'{inizio - 1}-01-31T23:59:59'),
    ]


def conto(value, label, idtipoconto=2, tipoconto='Banca', nolongeractive=False):
    return {
        'value': value, 'label': label, 'idtipoconto': idtipoconto, 'tipoconto': tipoconto,
        'descrizione': label, 'contanti': None, 'nomeRegione': '', 'cReg': 'F', 'nomeZona': '',
        'cZona': 1, 'ordinale': 17, 'nomeGruppo': '', 'codiceUnita': None, 'nomeUnita': None,
        'nomeUnitaEsteso': None, 'idcontoparent': None, 'isdummy': False,
        'nolongeractive': nolongeractive, 'canbedeleted': False, 'idrendiconto': None,
        'data_inizio_attivita': '2020-01-01T00:00:00', 'data_fine_attivita': None,
        'assigned': True, 'banca': None, 'cassa': None, 'hasVociCassa': True,
    }


def conti_payload():
    return [
        conto(233, 'CONTO BANCA'),
        conto(238, 'CASSA CONTANTI', idtipoconto=1, tipoconto='Cassa'),
        conto(234, 'CONTO CHIUSO', nolongeractive=True),
    ]


def tipi_conto_payload():
    return [
        {'value': 1, 'label': 'Cassa'}, {'value': 2, 'label': 'Banca'}, {'value': 3, 'label': 'Prepagata'},
        {'value': 4, 'label': 'Altro Digitale'}, {'value': 5, 'label': 'Altro Contanti'},
        {'value': 6, 'label': 'Nuovo Tipo'},
    ]


def categorie_payload():
    return [
        {'value': 10, 'label': 'CENSIMENTI', 'nomeUnita': None},
        {'value': 11, 'label': 'BASI - UTENZE', 'nomeUnita': None},
    ]


def voce(id, data, idconto=233, entrata=None, uscita=None, idcategoria=None, descrizione='voce'):
    return {
        'id': id, 'idconto': idconto, 'conto': 'CONTO BANCA', 'idcategoria': idcategoria,
        'categoria': None, 'descrizione': descrizione,
        'data_operazione': f'{data}T00:00:00', 'data_inserimento': f'{data}T10:00:00',
        'e_importo': entrata, 'e_idtipo': 249 if entrata else None,
        'e_codicetipo': 'A.1' if entrata else None, 'e_descrizionetipo': 'Quote' if entrata else None,
        'u_importo': uscita, 'u_idtipo': 323 if uscita else None,
        'u_codicetipo': 'A.2' if uscita else None, 'u_descrizionetipo': 'Oneri bancari' if uscita else None,
        'tipoEntrataMinisteroId': None, 'tipoUscitaMinisteroId': None,
        'saldo': 0, 'is_saldoiniziale': False, 'is_saldoiniziale_manuale': False,
        'isdummy': False, 'consolidata': None, 'contanti': False, 'cassa': None, 'banca': None,
    }


@pytest.fixture
def api():
    '''Intercetta tutte le richieste HTTP; una richiesta non registrata fa fallire il test.'''
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        yield rsps


@pytest.fixture
def api_base(api):
    '''Risposte standard per login e caricamento iniziale.'''
    api.post(f'{API_BASE_URL}/login', json=login_payload())
    api.get(f'{API_BASE_URL}/rendiconto/list', json=anni_payload())
    api.get(f'{API_BASE_URL}/conto/tipi_conto', json=tipi_conto_payload())
    api.post(f'{API_BASE_URL}/conto/listbyparams', json=conti_payload())
    api.post(f'{API_BASE_URL}/vocecassa/categorie', json=categorie_payload())
    return api


def tipo(value, i_o, codice, label, voce_ministero_id=None, gruppo_zona=None, selezionabile=True):
    return {
        'value': value, 'label': f'{codice} {label}', 'nome': label, 'codice': codice,
        'gruppo': codice[0], 'numerale': int(codice[-1]), 'i_o': i_o, 'idrendiconto': 6,
        'voceMinisteroId': voce_ministero_id, 'gruppoZona': gruppo_zona,
        'voceMinistero': None if voce_ministero_id is None else f'{codice} voce ministero',
        'codiceVoceMinistero': None if voce_ministero_id is None else codice,
        'selezionabile': selezionabile, 'disabled': None,
    }


def tipi_entrata_payload():
    return [
        tipo(1, 'i', 'A.1', 'Entrate da quote associative'),
        tipo(4, 'i', 'A.4', 'Erogazioni liberali'),
        tipo(9, 'i', 'A.9', 'Non selezionabile', selezionabile=False),
        tipo(242, 'i', 'A.1', 'Quota associativa di Gruppo', 1, 'g'),
        tipo(249, 'i', 'A.1', 'Quota censimento - censiti in zona', 1, 'z'),
        tipo(269, 'i', 'A.1', 'Quota associativa di Regione', 1, 'r'),
    ]


def tipi_uscita_payload():
    return [
        tipo(2, 'o', 'A.2', 'Servizi'),
        tipo(300, 'o', 'A.2', 'Oneri bancari - gruppo', 2, 'g'),
        tipo(323, 'o', 'A.2', 'Oneri e servizi bancari - zona', 2, 'z'),
    ]


def client_per_scrittura(api_base):
    '''Client autenticato, con tipi di voce caricati e anno non bloccato'''
    from agesci_tool_bilancio_pyhelper import ToolBilancioClient
    api_base.get(f'{API_BASE_URL}/vocecassa/tipi_entrata', json=tipi_entrata_payload())
    api_base.get(f'{API_BASE_URL}/vocecassa/tipi_uscita', json=tipi_uscita_payload())
    api_base.post(f'{API_BASE_URL}/rendiconto/checkifnoteditable', json=False)
    api_base.post(f'{API_BASE_URL}/conto/girocontibyparams', json=[])
    c = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    c.login_and_load()
    return c
