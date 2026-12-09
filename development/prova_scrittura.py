"""
Prova dal vivo di inserimento ed eliminazione di una voce, con il modulo.

ATTENZIONE: scrive sul bilancio reale. Inserisce un'uscita da 0,01 € con descrizione
"TEST MCP" e la elimina subito. Prima di scrivere controlla anno, conto e tipo e chiede
conferma; si ferma al primo problema.

Credenziali come per verifica_lettura.py (TB_CODICE_SOCIO e TB_PASSWORD, oppure richieste
a terminale). Parametri, modificabili con variabili d'ambiente:
    TB_INCARICO   indice dell'incarico (default 1)
    TB_ANNO       rendicontoid (default 6)
    TB_CONTO      id del conto (default 233)
    TB_TIPO       id del tipo di uscita (default 323)

Uso:
    ../.venv/bin/python development/prova_scrittura.py
"""

import datetime
import getpass
import logging
import os
import sys

from agesci_tool_bilancio_pyhelper import (
    DettagliVoce,
    ToolBilancioClient,
    VoceBilancio,
    create_localized_datetime,
)

DESCRIZIONE = 'TEST MCP'
IMPORTO = 0.01

INCARICO = int(os.environ.get('TB_INCARICO', '1'))
ANNO = int(os.environ.get('TB_ANNO', '6'))
CONTO = int(os.environ.get('TB_CONTO', '233'))
TIPO = int(os.environ.get('TB_TIPO', '323'))


def stop(messaggio):
    sys.exit(f'\nSTOP: {messaggio}\nNessuna scrittura eseguita.')


def credenziali():
    codice = os.environ.get('TB_CODICE_SOCIO')
    password = os.environ.get('TB_PASSWORD')
    if not sys.stdin.isatty():
        sys.exit('Serve un terminale interattivo per la conferma.')
    codice = codice or input('Codice socio: ').strip()
    password = password or getpass.getpass('Password BuonaStrada: ')
    return codice, password


def voci_di_prova(client, oggi):
    '''Voci "TEST MCP" da 0,01 € di oggi sul conto di prova (per ritrovarle in caso di problemi)'''
    return [
        v for v in client.list_voci(conto=CONTO, data_da=oggi, data_a=oggi)
        if v.descrizione == DESCRIZIONE and round(abs(v.importo), 2) == IMPORTO
    ]


def main():
    logging.basicConfig(level=logging.INFO, format='  [%(levelname)s] %(message)s')
    codice, password = credenziali()

    client = ToolBilancioClient(codice)
    client.login(password)
    del password

    # ------------------------------------------------------------ controlli
    print('\n## Controlli')
    if not 0 <= INCARICO < len(client.accessi_incarichi):
        stop(f'incarico {INCARICO} inesistente')
    client.select_incarico(INCARICO, reload=False)
    accesso = client.accesso_incarico_active
    print(f'Incarico: {accesso.descrizione}')
    if accesso.sola_lettura:
        stop('incarico in sola lettura')

    client.load_anni_esercizio()
    anno = next((a for a in client.anni_esercizio if a.id == ANNO), None)
    if anno is None:
        stop(f'anno {ANNO} inesistente')
    client.select_anno_esercizio(anno)
    print(f'Anno: {anno.longlabel} (in corso={anno.in_corso}, modificabile={anno.modificabile})')
    if not (anno.in_corso and anno.modificabile):
        stop("l'anno deve essere in corso e modificabile")
    if client.is_anno_bloccato():
        stop("l'anno risulta bloccato sul servizio")

    conto = next((c for c in client.conti if c.id == CONTO), None)
    if conto is None:
        stop(f'conto {CONTO} non tra i conti attivi')
    print(f'Conto: {conto.label} ({conto.id})')

    tipo = next((t for t in client.get_tipi_voce('uscita') if t.id == TIPO), None)
    if tipo is None:
        stop(f'tipo di uscita {TIPO} non valido per questo incarico')
    print(f'Tipo: {tipo.label} ({tipo.id})')

    oggi = datetime.date.today()
    gia_presenti = voci_di_prova(client, oggi)
    if gia_presenti:
        stop(f'ci sono già voci "{DESCRIZIONE}" di oggi su questo conto: id {[v.id for v in gia_presenti]}; '
             'eliminarle prima dall\'app')

    voce = VoceBilancio(
        descrizione=DESCRIZIONE,
        conto=conto,
        data_operazione=create_localized_datetime(oggi.year, oggi.month, oggi.day),
        dati_uscita=DettagliVoce(importo=IMPORTO, idtipo=TIPO),
    )
    client.valida_voce(voce)
    print('Validazione della voce: OK')

    # ------------------------------------------------------------- conferma
    print('\n## Voce da inserire e poi eliminare')
    print(f'  {oggi:%d/%m/%Y}  uscita {IMPORTO:.2f} €  "{DESCRIZIONE}"')
    print(f'  conto {conto.label}, tipo {tipo.label}')
    print(f'  incarico {accesso.descrizione}, anno {anno.longlabel}')
    if input('\nScrivi "si" per procedere: ').strip().lower() != 'si':
        stop('annullato')

    # --------------------------------------------------------- inserimento
    print('\n## Inserimento')
    try:
        inserita = client.post_voce(voce)
    except Exception as e:
        print(f'Inserimento fallito: {type(e).__name__}: {e}')
        rimaste = voci_di_prova(client, oggi)
        if rimaste:
            print(f'ATTENZIONE: risultano comunque voci "{DESCRIZIONE}" di oggi: id {[v.id for v in rimaste]}.')
            print("Eliminarle dall'app (Prima Nota).")
        else:
            print('Nessuna voce di prova risulta inserita.')
        sys.exit(1)

    u = inserita.dati_uscita
    print(f'Inserita: id={inserita.id} data={inserita.data_operazione:%d/%m/%Y} importo={inserita.importo} '
          f'tipo={u.idtipo if u else None} ({u.descrizionetipo if u else None}) '
          f'conto={inserita.conto.id if inserita.conto else None} "{inserita.descrizione}"')
    differenze = []
    if inserita.descrizione != DESCRIZIONE:
        differenze.append('descrizione')
    if round(inserita.importo, 2) != -IMPORTO:
        differenze.append('importo')
    if not u or u.idtipo != TIPO:
        differenze.append('tipo')
    if not inserita.conto or inserita.conto.id != CONTO:
        differenze.append('conto')
    if inserita.data_operazione.date() != oggi:
        differenze.append('data')
    print(f'Confronto con la voce inviata: {"OK" if not differenze else "DIFFERENZE in " + ", ".join(differenze)}')

    # --------------------------------------------------------- eliminazione
    print('\n## Eliminazione')
    try:
        client.delete_voce(inserita.id, contoid=CONTO)
        print(f'Eliminata voce {inserita.id}')
    except Exception as e:
        print(f'ELIMINAZIONE FALLITA: {type(e).__name__}: {e}')
        print(f'Eliminare a mano dall\'app la voce id={inserita.id} ("{DESCRIZIONE}", {oggi:%d/%m/%Y}).')
        sys.exit(1)

    rimaste = voci_di_prova(client, oggi)
    if rimaste:
        print(f'ATTENZIONE: risultano ancora voci "{DESCRIZIONE}": id {[v.id for v in rimaste]}. Eliminarle dall\'app.')
        sys.exit(1)
    print('Verifica: nessuna voce di prova rimasta.')
    print('\n## Fine: inserimento ed eliminazione riusciti.')


if __name__ == '__main__':
    main()
