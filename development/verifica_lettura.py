"""
Verifica dal vivo, SOLO LETTURE, dell'API di Tool Bilancio.

Fa login, poi legge incarichi, anni di esercizio, tipi di conto, conti,
categorie, ultime voci, tipi di entrata/uscita e stato di blocco dell'anno,
e stampa un resoconto da incollare.
Non stampa mai password né token. Non esegue alcuna scrittura.

Credenziali da variabili d'ambiente (se mancano e c'è un terminale, le chiede):
    TB_CODICE_SOCIO   codice socio
    TB_PASSWORD       password BuonaStrada
Opzionali:
    TB_INCARICO       indice dell'incarico da usare (default: scelta della libreria)
    TB_ANNO           rendicontoid da usare (default: anno in corso, se c'è)
    TB_NUM_VOCI       quante voci recenti mostrare (default 5)

Uso:
    read -rp 'Codice socio: ' TB_CODICE_SOCIO; read -rsp 'Password: ' TB_PASSWORD; echo
    export TB_CODICE_SOCIO TB_PASSWORD
    ../.venv/bin/python development/verifica_lettura.py
"""

import datetime
import getpass
import os
import sys
import time
from dataclasses import fields

import jwt
import requests

from agesci_tool_bilancio_pyhelper import (
    AnnoEsercizio,
    Categoria,
    ContoCassa,
    DescrizioneAccesso,
    VoceBilancio,
)
from agesci_tool_bilancio_pyhelper.main import API_BASE_URL

TIMEOUT = 30  # secondi
PAUSA = 1.0  # secondi tra una chiamata e l'altra
UTC = datetime.timezone.utc


def titolo(testo):
    print(f'\n## {testo}')


def credenziali():
    codice = os.environ.get('TB_CODICE_SOCIO')
    password = os.environ.get('TB_PASSWORD')
    if (not codice or not password) and sys.stdin.isatty():
        codice = codice or input('Codice socio: ').strip()
        password = password or getpass.getpass('Password BuonaStrada: ')
    if not codice or not password:
        sys.exit('Mancano TB_CODICE_SOCIO e/o TB_PASSWORD.')
    return codice, password


class Api:
    def __init__(self):
        self.session = requests.Session()
        self.chiamate = 0

    def call(self, method, path, **kwargs):
        if self.chiamate:
            time.sleep(PAUSA)
        self.chiamate += 1
        t0 = time.monotonic()
        resp = self.session.request(method, f'{API_BASE_URL}{path}', timeout=TIMEOUT, **kwargs)
        dt = time.monotonic() - t0
        ctype = resp.headers.get('Content-Type', '')
        print(f'- {method} {path} -> HTTP {resp.status_code}, {ctype or "?"}, {len(resp.content)} byte, {dt:.2f}s')
        return resp


def json_o_none(resp):
    try:
        return resp.json()
    except ValueError:
        print(f'  risposta non JSON (primi 200 caratteri): {resp.text[:200]!r}')
        return None


def chiavi_non_usate(raw: dict, cls) -> list[str]:
    '''Campi presenti nella risposta che la dataclass della libreria non conosce (per nome).'''
    noti = {f.name for f in fields(cls)}
    return sorted(k for k in raw if k not in noti)


def main():
    codice, password = credenziali()
    api = Api()

    # ---------------------------------------------------------------- login
    titolo('Login')
    try:
        resp = api.call('POST', '/login', json={'username': codice, 'password': password})
    except requests.RequestException as e:
        sys.exit(f'Errore di rete al login: {type(e).__name__}')
    finally:
        del password
    data = json_o_none(resp)
    if resp.status_code != 200 or not isinstance(data, dict) or 'accessToken' not in data:
        sys.exit('Login non riuscito (dettagli omessi per non esporre dati sensibili).')

    print(f'Chiavi della risposta: {sorted(data)}')
    user_info = data.get('userInfo') or {}
    print(f'Chiavi di userInfo: {sorted(user_info)}')
    candidati_refresh = [k for k in list(data) + list(user_info) if 'refresh' in k.lower()]
    print(f'Campi che sembrano refresh token: {candidati_refresh or "nessuno"}')

    token = data['accessToken']
    claims = jwt.decode(token, options={'verify_signature': False})
    header = jwt.get_unverified_header(token)
    print(f'JWT: algoritmo {header.get("alg")}, claim presenti {sorted(claims)}')
    now = datetime.datetime.now(UTC)
    exp = datetime.datetime.fromtimestamp(claims['exp'], UTC) if 'exp' in claims else None
    iat = datetime.datetime.fromtimestamp(claims['iat'], UTC) if 'iat' in claims else None
    if exp:
        print(f'Scadenza (UTC): {exp:%Y-%m-%d %H:%M:%S}, mancano {exp - now}')
    if exp and iat:
        print(f'Durata totale del token (exp - iat): {exp - iat}')
    api.session.headers['Authorization'] = f'Bearer {token}'
    del token

    # ------------------------------------------------------------ incarichi
    titolo('Incarichi')
    main_tipo = user_info.get('tipoIncarico')
    incarichi_raw = user_info.get('incarichiSocio') or []
    accessi = []
    for i, raw in enumerate(incarichi_raw):
        try:
            acc = DescrizioneAccesso.from_payload_incarico(usercode=codice, main=main_tipo, incarico_socio=raw)
        except Exception as e:
            print(f'[{i}] parsing fallito: {type(e).__name__}: {e}; chiavi {sorted(raw)}')
            continue
        accessi.append(acc)
        print(f'[{i}] {acc.descrizione} (tipoIncarico={acc.tipoIncarico} accessoTipo={acc.accessoTipo} '
              f'unità={acc.codiceUnita}){" [sola lettura]" if acc.sola_lettura else ""}')
    if incarichi_raw:
        print(f'Chiavi di un incarico: {sorted(incarichi_raw[0])}')
    if not accessi:
        sys.exit('Nessun incarico utilizzabile.')

    scelta = os.environ.get('TB_INCARICO')
    if scelta is not None:
        accesso = accessi[int(scelta)]
    else:  # stessa logica della libreria: preferisce l'incarico di gruppo
        accesso = next((a for a in accessi if not a.sola_lettura), accessi[0])
    print(f'Uso incarico: {accesso.descrizione}')

    # ---------------------------------------------------------------- anni
    titolo('Anni di esercizio')
    anni_raw = json_o_none(api.call('GET', '/rendiconto/list')) or []
    local_now = datetime.datetime.now(UTC)
    anni = []
    for raw in anni_raw:
        try:
            anno = AnnoEsercizio.from_payload_item(raw)
        except Exception as e:
            print(f'parsing fallito: {type(e).__name__}: {e}; chiavi {sorted(raw)}')
            continue
        anni.append(anno)
        in_corso = anno.start <= local_now <= anno.end
        modificabile = anno.edit_until is None or local_now <= anno.edit_until
        print(f'id={anno.id} {anno.longlabel}: {anno.start:%Y-%m-%d} → {anno.end:%Y-%m-%d}, '
              f'modificabile fino a {anno.edit_until:%Y-%m-%d} '
              f'[{"in corso" if in_corso else "-"}, {"modificabile" if modificabile else "chiuso"}]')
    if anni_raw:
        print(f'Chiavi di un anno: {sorted(anni_raw[0])}')

    scelta = os.environ.get('TB_ANNO')
    if scelta is not None:
        anno = next((a for a in anni if a.id == int(scelta)), None)
    else:
        anno = next((a for a in anni if a.start <= local_now <= a.end), None)
    if anno is None:
        sys.exit('Nessun anno di esercizio in corso: indicarne uno con TB_ANNO.')
    print(f'Uso anno: {anno}')
    base = {**accesso.to_payload(), **anno.to_payload()}

    # ----------------------------------------------------------- tipi conto
    titolo('Tipi di conto (/conto/tipi_conto)')
    tipi = json_o_none(api.call('GET', '/conto/tipi_conto'))
    print(f'Risposta: {tipi}')

    # ---------------------------------------------------------------- conti
    titolo('Conti')
    conti_raw = json_o_none(api.call('POST', '/conto/listbyparams',
                                     json={**base, 'loadAllByZona': False, 'contoid': 0})) or []
    conti = []
    for raw in conti_raw:
        try:
            c = ContoCassa.from_payload(raw)
        except Exception as e:
            print(f'parsing fallito: {type(e).__name__}: {e}; chiavi {sorted(raw)}')
            continue
        conti.append(c)
        print(f'{c} attivo={c.is_active(anno.id)}')
    if conti_raw:
        print(f'Campi non mappati dalla libreria: {chiavi_non_usate(conti_raw[0], ContoCassa)}')

    # ------------------------------------------------------------ categorie
    titolo('Categorie')
    cat_raw = json_o_none(api.call('POST', '/vocecassa/categorie', json=base)) or []
    categorie = []
    for raw in cat_raw:
        try:
            categorie.append(Categoria.from_payload(raw))
        except Exception as e:
            print(f'parsing fallito: {type(e).__name__}: {e}; chiavi {sorted(raw)}')
    print(f'{len(categorie)} categorie: {", ".join(c.label for c in categorie[:15])}'
          f'{" ..." if len(categorie) > 15 else ""}')
    if cat_raw:
        print(f'Chiavi di una categoria: {sorted(cat_raw[0])}')

    # ---------------------------------------------------------------- voci
    titolo('Voci (/vocecassa/listbyparams, tutti i conti)')
    voci_raw = json_o_none(api.call('POST', '/vocecassa/listbyparams', json={**base, 'contoid': 0})) or []
    if not isinstance(voci_raw, list):
        chiavi = sorted(voci_raw) if isinstance(voci_raw, dict) else '-'
        print(f'Risposta inattesa di tipo {type(voci_raw).__name__}: chiavi {chiavi}')
        voci_raw = []
    print(f'{len(voci_raw)} voci restituite')
    voci, errori = [], 0
    for raw in voci_raw:
        try:
            voci.append(VoceBilancio.from_payload(raw, conti, categorie))
        except Exception as e:
            errori += 1
            if errori == 1:
                print(f'parsing fallito (prima voce): {type(e).__name__}: {e}')
    if errori:
        print(f'{errori} voci non interpretate dalla libreria')
    if voci_raw:
        print(f'Chiavi di una voce: {sorted(voci_raw[0])}')
        mappate = {'idconto', 'idcategoria', 'unitaFullName', 'idRaccoltaFondi', 'descrizioneRF',
                   'denominazioneEventoRF', 'data_inizioRF', 'data_fineRF', 'raccoltaFondiURL',
                   'tipoEntrataMinisteroId', 'tipoUscitaMinisteroId'}
        mappate |= {f.name for f in fields(VoceBilancio)}
        mappate |= {f'{p}_{k}' for p in 'eu' for k in ('importo', 'idtipo', 'codicetipo', 'descrizionetipo')}
        print(f'Campi non mappati dalla libreria: {sorted(k for k in voci_raw[0] if k not in mappate)}')
        consolidate = sum(1 for v in voci_raw if v.get('consolidata'))
        print(f'Voci consolidate: {consolidate}')

    n = int(os.environ.get('TB_NUM_VOCI', '5'))
    voci.sort(key=lambda v: (v.data_operazione or datetime.datetime.min.replace(tzinfo=UTC), v.id or 0))
    for v in voci[-n:]:
        e, u = v.dati_entrata, v.dati_uscita
        movimento = (f'+{e.importo} (tipo {e.idtipo} {e.codicetipo})' if e and e.importo
                     else f'-{u.importo} (tipo {u.idtipo} {u.codicetipo})' if u else '?')
        print(f'id={v.id} {v.data_operazione:%Y-%m-%d} conto={v.conto.label if v.conto else "?"} '
              f'cat={v.categoria.label if v.categoria else "-"} {movimento} '
              f'consolidata={v.consolidata} "{v.descrizione[:40]}"')

    # Tipi ministeriali visti nelle voci: aiuta a ricostruire l'elenco
    titolo('Tipi ministeriali presenti nelle voci')
    for pref, nome in (('e', 'Entrate'), ('u', 'Uscite')):
        visti = {}
        for raw in voci_raw:
            if raw.get(f'{pref}_idtipo') is not None:
                visti[raw[f'{pref}_idtipo']] = (raw.get(f'{pref}_codicetipo'), raw.get(f'{pref}_descrizionetipo'))
        print(f'{nome}: ' + ('; '.join(f'{k}={c} {d}' for k, (c, d) in sorted(visti.items())) or 'nessuno'))

    con_categoria = sum(1 for raw in voci_raw if raw.get('idcategoria') is not None)
    risolte = sum(1 for v in voci if v.categoria is not None)
    print(f'Voci con idcategoria: {con_categoria}, collegate a una categoria caricata: {risolte}')

    # ------------------------------------------------- tipi entrata/uscita
    id_visti = {
        'entrata': {raw['e_idtipo'] for raw in voci_raw if raw.get('e_idtipo') is not None},
        'uscita': {raw['u_idtipo'] for raw in voci_raw if raw.get('u_idtipo') is not None},
    }
    for verso, all_ in (('entrata', 'false'), ('uscita', 'false'), ('entrata', 'true')):
        titolo(f'Tipi di {verso} (/vocecassa/tipi_{verso}, all={all_})')
        tipi = json_o_none(api.call('GET', f'/vocecassa/tipi_{verso}',
                                    params={'all': all_, 'rendicontoId': anno.id}))
        if not isinstance(tipi, list):
            print(f'Risposta inattesa: {str(tipi)[:300]}')
            continue
        print(f'{len(tipi)} tipi')
        if not tipi:
            continue
        print(f'Chiavi di un tipo: {sorted(tipi[0])}')
        ministero = [t for t in tipi if t.get('voceMinisteroId') is None]
        scout = [t for t in tipi if t.get('voceMinisteroId') is not None]
        gz = sorted({str(t.get('gruppoZona')) for t in tipi})
        print(f'Voci ministero (voceMinisteroId nullo): {len(ministero)}; '
              f'voci scout: {len(scout)}; valori di gruppoZona: {gz}')
        for nome, gruppo in (('ministero', ministero), ('scout', scout)):
            for t in gruppo[:4]:
                altri = {k: v for k, v in t.items() if k not in ('label', 'nome')}
                print(f'  {nome}: {altri} label={str(t.get("label"))[:70]!r}')
        valori = {t.get('value') for t in tipi}
        mancanti = sorted(id_visti[verso] - valori)
        print(f'Id usati nelle voci e assenti da questo elenco: {mancanti or "nessuno"}')

    # ------------------------------------------------------ anno bloccato?
    titolo('Anno bloccato (/rendiconto/checkifnoteditable)')
    resp = api.call('POST', '/rendiconto/checkifnoteditable', json={**base, 'contoid': 0})
    print(f'Risposta: {resp.text[:200]!r}')

    titolo('Fine')
    print(f'{api.chiamate} chiamate, nessuna scrittura.')


if __name__ == '__main__':
    main()
