"""
Esplorazione in sola lettura di conti, giroconti e categorie, per conoscere il formato delle
risposte del servizio. Non scrive nulla.

Stampa: tipi di conto, un conto completo, il numero di conti attivi e "dummy", i primi giroconti,
le prime categorie e le voci di prima nota collegate a un giroconto o a un altro conto.

Credenziali come per prova_scrittura.py (TB_CODICE_SOCIO e TB_PASSWORD, oppure richieste a
terminale). TB_INCARICO indice dell'incarico (default 1), TB_ANNO rendicontoid (default 6).

Uso:
    ../.venv/bin/python development/esplora_conti.py
"""

import getpass
import json
import os
import sys

from agesci_tool_bilancio_pyhelper import ToolBilancioClient

INCARICO = int(os.environ.get('TB_INCARICO', '1'))
ANNO = int(os.environ.get('TB_ANNO', '6'))


def mostra(titolo, dati, quanti=3):
    print(f'\n## {titolo}')
    if isinstance(dati, list):
        print(f'({len(dati)} elementi, ne mostro {min(quanti, len(dati))})')
        dati = dati[:quanti]
    print(json.dumps(dati, indent=1, ensure_ascii=False, default=str))


def main():
    codice = os.environ.get('TB_CODICE_SOCIO') or input('Codice socio: ').strip()
    password = os.environ.get('TB_PASSWORD') or getpass.getpass('Password BuonaStrada: ')
    client = ToolBilancioClient(codice)
    client.login(password)
    del password

    client.select_incarico(INCARICO, reload=False)
    client.load_anni_esercizio()
    client.select_anno_esercizio(ANNO)
    print(f'Incarico: {client.accesso_incarico_active.descrizione}; anno {client.anno_esercizio_active.longlabel}')

    base = client._payload_accesso()
    mostra('Tipi di conto', client._get_json('GET', '/conto/tipi_conto'), 10)

    conti = client._get_json('POST', '/conto/listbyparams', json={**base, 'contoid': 0})
    if not isinstance(conti, list):
        sys.exit(f'Risposta inattesa per i conti: {conti!r}')
    veri = [c for c in conti if not c.get('isdummy')]
    attivi = [c for c in veri if not c.get('nolongeractive')]
    print(f'\nConti: {len(conti)} in totale, {len(veri)} non dummy, {len(attivi)} attivi non dummy')
    mostra('Un conto completo', veri[:1], 1)
    mostra('Conti "dummy" (nascosti dall\'app)', [c for c in conti if c.get('isdummy')], 2)
    mostra('Conti con un conto padre', [c for c in conti if c.get('idcontoparent')], 3)

    giroconti = client._get_json('POST', '/conto/girocontibyparams',
                                 json={**base, 'contoid': 0, 'filterbydate': True})
    mostra('Giroconti', giroconti, 3)

    categorie = client._get_json('POST', '/vocecassa/categorie', json={**base, 'contoid': 0})
    mostra('Categorie', categorie, 3)

    voci = client._get_json('POST', '/vocecassa/listbyparams', json={**base, 'contoid': 0})
    id_voci_giroconti = {g.get(k) for g in giroconti for k in ('fromVoceCassaId', 'toVoceCassaId')}
    mostra('Voci di prima nota create dai giroconti', [v for v in voci if v.get('id') in id_voci_giroconti], 4)
    collegate = [v for v in voci if v.get('idconto_movimento') or v.get('conto_movimento')
                 or v.get('is_movimento_rf') or v.get('idcontoDummy') or v.get('idcontoParent')]
    mostra('Voci di prima nota collegate a un altro conto', collegate, 3)


if __name__ == '__main__':
    main()
