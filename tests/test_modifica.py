import datetime
import json

import pytest

from agesci_tool_bilancio_pyhelper import (
    TipoVoce,
    ToolBilancioResponseError,
    ToolBilancioRifiutoError,
    VoceBilancio,
)
from agesci_tool_bilancio_pyhelper.main import API_BASE_URL

from .conftest import client_per_scrittura, voce

SAVE = f'{API_BASE_URL}/vocecassa/save'

LIST = f'{API_BASE_URL}/vocecassa/listbyparams'
OGGI = datetime.date.today()
IERI = OGGI - datetime.timedelta(days=1) if OGGI.month != 10 or OGGI.day != 1 else OGGI


@pytest.fixture
def client(api_base):
    return client_per_scrittura(api_base)


def salvate(api):
    return [c for c in api.calls if c.request.url == SAVE]


def elenco(api, *voci):
    api.post(LIST, json=list(voci))


def inviata(api):
    return json.loads(salvate(api)[0].request.body)


def risposta(api, **kwargs):
    '''Il servizio risponde con la voce salvata'''
    api.post(SAVE, json=voce(555, str(OGGI), **kwargs))


def test_modifica_descrizione(client, api_base):
    originale = voce(555, str(OGGI), uscita=5.0, descrizione='vecchia')
    elenco(api_base, voce(554, str(OGGI), entrata=1.0), originale)
    risposta(api_base, uscita=5.0, descrizione='nuova')

    salvata = client.update_voce(555, descrizione='  nuova ', conto_attuale=233)

    assert salvata.id == 555 and salvata.descrizione == 'nuova'
    body = inviata(api_base)
    assert body['req']['contoid'] == 233 and body['req']['rendicontoid'] == 6
    # Si rimanda la voce com'era, con il solo campo cambiato
    assert body['vocecassa'] == {**originale, 'descrizione': 'nuova'}
    richiesta_elenco = next(c for c in api_base.calls if c.request.url == LIST)
    assert json.loads(richiesta_elenco.request.body)['contoid'] == 233


def test_tipo_invariato_non_piu_selezionabile(client, api_base):
    '''La voce ha un tipo di zona (323) e l'incarico è di gruppo: cambiando altro va accettata'''
    elenco(api_base, voce(555, str(OGGI), uscita=5.0))
    risposta(api_base, uscita=7.5)
    client.update_voce(555, importo=7.499)
    v = inviata(api_base)['vocecassa']
    assert v['u_importo'] == 7.5 and v['u_idtipo'] == 323 and v['u_descrizionetipo'] == 'Oneri bancari'


def test_modifica_tipo(client, api_base):
    elenco(api_base, voce(555, str(OGGI), uscita=5.0))
    risposta(api_base, uscita=5.0)
    client.update_voce(555, idtipo=300)
    v = inviata(api_base)['vocecassa']
    assert v['u_idtipo'] == 300
    assert v['u_descrizionetipo'] == 'A.2 Oneri bancari - gruppo' and v['u_codicetipo'] == 'A.2'
    assert v['tipoUscitaMinisteroId'] is None


def test_cambio_verso(client, api_base):
    elenco(api_base, voce(555, str(OGGI), uscita=5.0))
    risposta(api_base, entrata=5.0)
    client.update_voce(555, verso='entrata', importo=5, idtipo=242)
    v = inviata(api_base)['vocecassa']
    assert v['u_importo'] is None and v['u_idtipo'] is None and v['u_descrizionetipo'] is None
    assert v['e_importo'] == 5 and v['e_idtipo'] == 242
    assert v['e_descrizionetipo'] == 'A.1 Quota associativa di Gruppo'


def test_cambio_verso_senza_importo_e_tipo(client, api_base):
    elenco(api_base, voce(555, str(OGGI), uscita=5.0))
    with pytest.raises(ValueError, match='importo e tipo'):
        client.update_voce(555, verso='entrata', importo=5)
    assert salvate(api_base) == []


def test_modifica_data(client, api_base):
    elenco(api_base, voce(555, str(OGGI), uscita=5.0))
    risposta(api_base, uscita=5.0)
    client.update_voce(555, data_operazione=IERI)
    assert inviata(api_base)['vocecassa']['data_operazione'].startswith(f'{IERI}T00:00:00+0')


def test_modifica_conto_categoria_note(client, api_base):
    elenco(api_base, voce(555, str(OGGI), uscita=5.0, idcategoria=10))
    risposta(api_base, uscita=5.0)
    client.update_voce(555, conto=238, categoria=None, note='nota')
    body = inviata(api_base)
    v = body['vocecassa']
    assert v['idconto'] == 238 and v['conto'] == 'CASSA CONTANTI' and body['req']['contoid'] == 238
    assert v['idcategoria'] is None and v['note'] == 'nota'


def test_categoria_invariata_se_non_indicata(client, api_base):
    elenco(api_base, voce(555, str(OGGI), uscita=5.0, idcategoria=11))
    risposta(api_base, uscita=5.0)
    client.update_voce(555, descrizione='x')
    assert inviata(api_base)['vocecassa']['idcategoria'] == 11


@pytest.mark.parametrize('modifiche, messaggio', [
    ({'conto': 234}, 'conti attivi'),
    ({'categoria': 99}, 'categoria 99'),
    ({'idtipo': 323}, None),  # tipo invariato: accettato anche se non più selezionabile
    ({'idtipo': 2000}, 'tipo 2000'),
    ({'importo': 0}, "entrata oppure un'uscita"),
    ({'importo': -3}, 'positivo'),
    ({'descrizione': '   '}, 'descrizione'),
    ({'data_operazione': datetime.date(OGGI.year - 3, 1, 1)}, "fuori dall'anno"),
    ({'verso': 'boh'}, 'verso'),
])
def test_validazione(client, api_base, modifiche, messaggio):
    elenco(api_base, voce(555, str(OGGI), uscita=5.0))
    if messaggio is None:
        risposta(api_base, uscita=5.0)
        client.update_voce(555, **modifiche)
        return
    with pytest.raises(ValueError, match=messaggio):
        client.update_voce(555, **modifiche)
    assert salvate(api_base) == []


def test_tipo_c2_non_selezionabile(client, api_base):
    client.get_tipi_voce()
    client.tipi_voce.append(TipoVoce(id=5, label='C.2 Raccolte occasionali', verso='entrata', codice='C.2'))
    elenco(api_base, voce(555, str(OGGI), entrata=5.0))
    with pytest.raises(ValueError, match='C.2'):
        client.update_voce(555, idtipo=5)
    assert salvate(api_base) == []


@pytest.mark.parametrize('campi, messaggio', [
    ({'consolidata': True}, 'consolidata'),
    ({'is_saldoiniziale': True}, 'saldo iniziale'),
    ({'is_saldoiniziale_manuale': True}, 'saldo iniziale'),
])
def test_voce_non_modificabile(client, api_base, campi, messaggio):
    elenco(api_base, {**voce(555, str(OGGI), uscita=5.0), **campi})
    with pytest.raises(ValueError, match=messaggio):
        client.update_voce(555, descrizione='x')
    assert salvate(api_base) == []


def test_voce_inesistente(client, api_base):
    elenco(api_base, voce(554, str(OGGI), uscita=5.0))
    with pytest.raises(ValueError, match='555'):
        client.update_voce(555, descrizione='x')
    with pytest.raises(ValueError, match='0'):
        client.get_voce(0)


def test_incarico_sola_lettura(client, api_base):
    client.select_incarico(2, reload=False)
    elenco(api_base, voce(555, str(OGGI), uscita=5.0))
    with pytest.raises(ValueError, match='sola lettura'):
        client.update_voce(555, descrizione='x')
    assert salvate(api_base) == []


def test_anno_bloccato(client, api_base):
    api_base.replace('POST', f'{API_BASE_URL}/rendiconto/checkifnoteditable', json=True)
    elenco(api_base, voce(555, str(OGGI), uscita=5.0))
    with pytest.raises(ValueError, match='bloccato'):
        client.update_voce(555, descrizione='x')
    assert salvate(api_base) == []


def test_modifica_rifiutata(client, api_base):
    elenco(api_base, voce(555, str(OGGI), uscita=5.0))
    api_base.post(SAVE, json='Operazione non consentita')
    with pytest.raises(ToolBilancioRifiutoError, match='non consentita'):
        client.update_voce(555, descrizione='x')


def test_risposta_con_altra_voce(client, api_base):
    elenco(api_base, voce(555, str(OGGI), uscita=5.0))
    api_base.post(SAVE, json=voce(999, str(OGGI), uscita=5.0))
    with pytest.raises(ToolBilancioResponseError, match='999'):
        client.update_voce(555, descrizione='x')


# --- Lettura di una voce e controlli prima dell'eliminazione

def test_get_voce(client, api_base):
    elenco(api_base, voce(554, str(OGGI), entrata=1.0), voce(555, str(OGGI), uscita=5.0, descrizione='y'))
    v = client.get_voce(555, conto=233)
    assert v.id == 555 and v.descrizione == 'y' and v.importo == -5.0


def test_valida_eliminazione_ok(client, api_base):
    elenco(api_base, voce(555, str(OGGI), uscita=5.0))
    client.valida_eliminazione(client.get_voce(555))


@pytest.mark.parametrize('campi, messaggio', [
    ({'consolidata': True}, 'consolidata'),
    ({'is_saldoiniziale_manuale': True}, 'saldo iniziale'),
])
def test_valida_eliminazione_voce(client, api_base, campi, messaggio):
    elenco(api_base, {**voce(555, str(OGGI), uscita=5.0), **campi})
    with pytest.raises(ValueError, match=messaggio):
        client.valida_eliminazione(client.get_voce(555))


def test_valida_eliminazione_anno_bloccato(client, api_base):
    api_base.replace('POST', f'{API_BASE_URL}/rendiconto/checkifnoteditable', json=True)
    elenco(api_base, voce(555, str(OGGI), uscita=5.0))
    with pytest.raises(ValueError, match='bloccato'):
        client.valida_eliminazione(client.get_voce(555))


def test_voce_di_un_giroconto(client, api_base):
    from .test_anagrafiche import giroconto
    api_base.replace('POST', f'{API_BASE_URL}/conto/girocontibyparams', json=[giroconto(55, 233, 238, 5.0, OGGI)])
    elenco(api_base, voce(550, str(OGGI), uscita=5.0))  # 550 = voce di uscita del giroconto 55
    with pytest.raises(ValueError, match='giroconto 55'):
        client.update_voce(550, descrizione='x')
    with pytest.raises(ValueError, match='giroconto 55'):
        client.valida_eliminazione(client.get_voce(550))
    assert salvate(api_base) == []


def test_modifica_solo_verifica(client, api_base):
    elenco(api_base, voce(7, str(OGGI), uscita=5.0))
    risultato = client.update_voce(7, descrizione='Nuova', importo=6.0, solo_verifica=True)
    assert risultato.descrizione == 'Nuova' and round(risultato.importo, 2) == -6.0
    assert salvate(api_base) == []
    with pytest.raises(ValueError):
        client.update_voce(7, importo=-1, solo_verifica=True)


def test_movimento_raccolta_fondi_protetto(client, api_base):
    elenco(api_base, {**voce(8, str(OGGI), uscita=5.0), 'idRaccoltaFondi': 3, 'is_movimento_rf': True})
    with pytest.raises(ValueError, match='non è tra le voci'):
        client.get_voce(8)
    voce_rf = VoceBilancio.from_payload({**voce(9, str(OGGI), uscita=5.0), 'is_raccolta_fondi': True},
                                        client.conti, client.categorie)
    with pytest.raises(ValueError, match='raccolta fondi'):
        client.valida_eliminazione(voce_rf)
