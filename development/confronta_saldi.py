"""
Confronto in sola lettura dei saldi iniziali di ogni conto, con e senza le raccolte fondi.

La pagina della prima nota dell'app web chiede le voci con loadMovimentiGroupedRF=true; il
modulo finora no. Lo script legge le voci dell'anno nei due modi e stampa, per ogni conto, il
saldo iniziale, le entrate, le uscite e il saldo finale, più le righe che compaiono solo con le
raccolte fondi (con i loro campi), per capire da dove nasce la differenza. Non scrive nulla.

Credenziali da TB_CODICE_SOCIO e TB_PASSWORD (oppure richieste a terminale).
TB_INCARICO indice dell'incarico (default 0), TB_ANNO rendicontoid (default: quello selezionato).

Uso:
    ../.venv/bin/python development/confronta_saldi.py
"""

import getpass
import json
import os

from agesci_tool_bilancio_pyhelper import ToolBilancioClient

INCARICO = int(os.environ.get('TB_INCARICO', '0'))


def riepilogo(voci, conto):
    righe = [v for v in voci if v.get('idconto') == conto]
    iniziale = sum((v.get('e_importo') or 0) - (v.get('u_importo') or 0) for v in righe
                   if v.get('is_saldoiniziale') or v.get('is_saldoiniziale_manuale'))
    altre = [v for v in righe if not (v.get('is_saldoiniziale') or v.get('is_saldoiniziale_manuale'))]
    entrate = sum(v.get('e_importo') or 0 for v in altre)
    uscite = sum(v.get('u_importo') or 0 for v in altre)
    return iniziale, entrate, uscite, iniziale + entrate - uscite, len(altre)


def chiave(v):
    return (v.get('id'), v.get('idconto'), v.get('e_importo'), v.get('u_importo'), v.get('descrizione'),
            v.get('is_saldoiniziale'), v.get('is_saldoiniziale_manuale'))


def main():
    codice = os.environ.get('TB_CODICE_SOCIO') or input('Codice socio: ').strip()
    password = os.environ.get('TB_PASSWORD') or getpass.getpass('Password BuonaStrada: ')
    client = ToolBilancioClient(codice)
    client.login(password)
    del password

    client.select_incarico(INCARICO, reload=False)
    client.load_anni_esercizio()
    if os.environ.get('TB_ANNO'):
        client.select_anno_esercizio(int(os.environ['TB_ANNO']))
    else:
        client.select_anno_esercizio(client.anno_esercizio_active)
    print(f'Incarico: {client.accesso_incarico_active.descrizione}; anno {client.anno_esercizio_active.longlabel}')

    base = {**client._payload_accesso(), 'contoid': 0}
    senza = client._get_json('POST', '/vocecassa/listbyparams', json=base)
    con = client._get_json('POST', '/vocecassa/listbyparams', json={**base, 'loadMovimentiGroupedRF': True})
    print(f'Righe: {len(senza)} senza raccolte fondi, {len(con)} con')

    conti = client._get_json('POST', '/conto/listbyparams', json=base)
    print(f"\n{'conto':<32} {'iniziale':>22} {'entrate':>22} {'uscite':>22} {'finale':>22}")
    print(f"{'':<32} {'senza RF / con RF':>22} {'senza / con':>22} {'senza / con':>22} {'senza / con':>22}")
    for c in conti:
        if c.get('isdummy'):
            continue
        a, b = riepilogo(senza, c['value']), riepilogo(con, c['value'])
        celle = [f'{a[i]:>10.2f} /{b[i]:>10.2f}' for i in range(4)]
        segno = '' if all(round(a[i] - b[i], 2) == 0 for i in range(4)) else '  <-- diverso'
        print(f"{c['label'][:31]:<32} {' '.join(f'{x:>22}' for x in celle)}{segno}")

    gia = {chiave(v) for v in senza}
    solo_con = [v for v in con if chiave(v) not in gia]
    print(f'\n## Righe presenti solo con le raccolte fondi: {len(solo_con)} (ne mostro 3 complete)')
    print(json.dumps(solo_con[:3], indent=1, ensure_ascii=False, default=str))
    for v in solo_con[3:40]:
        print(f"  conto {v.get('idconto')}  {str(v.get('data_operazione'))[:10]}  "
              f"E {v.get('e_importo')}  U {v.get('u_importo')}  {v.get('descrizione')!r}  "
              f"iniziale={v.get('is_saldoiniziale')}/{v.get('is_saldoiniziale_manuale')}")
    nuove = sorted({k for v in con for k in v} - {k for v in senza for k in v})
    if nuove:
        print(f'\nCampi che compaiono solo con le raccolte fondi: {nuove}')


if __name__ == '__main__':
    main()
