"""
Prova dal vivo della modifica di una voce, con il modulo.

ATTENZIONE: scrive sul bilancio reale. Inserisce un'uscita da 0,01 € con descrizione
"TEST MCP", la modifica (data spostata a ieri e una nota) senza toccare importo e descrizione,
controlla il risultato e la elimina. Prima di scrivere controlla anno, conto e tipo e chiede
conferma; si ferma al primo problema.

Credenziali e parametri come per prova_scrittura.py (TB_CODICE_SOCIO, TB_PASSWORD,
TB_INCARICO, TB_ANNO, TB_CONTO, TB_TIPO).

Uso:
    ../.venv/bin/python development/prova_modifica.py
"""

import datetime
import logging
import sys

from agesci_tool_bilancio_pyhelper import (
    ROME,
    DettagliVoce,
    ToolBilancioClient,
    VoceBilancio,
    create_localized_datetime,
)

from prova_scrittura import ANNO, CONTO, DESCRIZIONE, IMPORTO, INCARICO, TIPO, credenziali, stop

NOTA = 'TEST MCP modifica'


def voci_di_prova(client, giorni):
    return [
        v for v in client.list_voci(conto=CONTO, data_da=min(giorni), data_a=max(giorni))
        if v.descrizione == DESCRIZIONE and round(abs(v.importo), 2) == IMPORTO
    ]


def elimina(client, voceid):
    print('\n## Eliminazione')
    try:
        client.delete_voce(voceid, contoid=CONTO)
        print(f'Eliminata voce {voceid}')
    except Exception as e:
        print(f'ELIMINAZIONE FALLITA: {type(e).__name__}: {e}')
        print(f"Eliminare a mano dall'app la voce id={voceid} (\"{DESCRIZIONE}\").")
        sys.exit(1)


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
    client.load_anni_esercizio()
    anno = next((a for a in client.anni_esercizio if a.id == ANNO), None)
    if anno is None:
        stop(f'anno {ANNO} inesistente')
    client.select_anno_esercizio(anno)
    print(f'Anno: {anno.longlabel} (in corso={anno.in_corso}, modificabile={anno.modificabile})')
    if not (anno.in_corso and anno.modificabile):
        stop("l'anno deve essere in corso e modificabile")

    oggi = datetime.date.today()
    ieri = oggi - datetime.timedelta(days=1)
    if create_localized_datetime(ieri.year, ieri.month, ieri.day) < anno.start:
        stop("ieri è fuori dall'anno di esercizio: ripetere la prova domani")
    conto = next((c for c in client.conti if c.id == CONTO), None)
    if conto is None:
        stop(f'conto {CONTO} non tra i conti attivi')
    tipo = next((t for t in client.get_tipi_voce('uscita') if t.id == TIPO), None)
    if tipo is None:
        stop(f'tipo di uscita {TIPO} non valido per questo incarico')
    print(f'Conto: {conto.label} ({conto.id}); tipo: {tipo.label} ({tipo.id})')

    gia_presenti = voci_di_prova(client, (ieri, oggi))
    if gia_presenti:
        stop(f'ci sono già voci "{DESCRIZIONE}" di ieri o di oggi su questo conto: id '
             f'{[v.id for v in gia_presenti]}; eliminarle prima dall\'app')

    voce = VoceBilancio(
        descrizione=DESCRIZIONE,
        conto=conto,
        data_operazione=create_localized_datetime(oggi.year, oggi.month, oggi.day),
        dati_uscita=DettagliVoce(importo=IMPORTO, idtipo=TIPO),
    )
    client.valida_voce(voce)
    print('Validazione della voce: OK')

    # ------------------------------------------------------------- conferma
    print('\n## Operazioni previste (3 scritture)')
    print(f'  1. inserimento: {oggi:%d/%m/%Y}  uscita {IMPORTO:.2f} €  "{DESCRIZIONE}"')
    print(f'     conto {conto.label}, tipo {tipo.label}, incarico {accesso.descrizione}, anno {anno.longlabel}')
    print(f'  2. modifica della stessa voce: data {ieri:%d/%m/%Y}, nota "{NOTA}"')
    print('  3. eliminazione della voce')
    if input('\nScrivi "si" per procedere: ').strip().lower() != 'si':
        stop('annullato')

    # --------------------------------------------------------- inserimento
    print('\n## Inserimento')
    try:
        inserita = client.post_voce(voce)
    except Exception as e:
        print(f'Inserimento fallito: {type(e).__name__}: {e}')
        rimaste = voci_di_prova(client, (ieri, oggi))
        if rimaste:
            print(f"ATTENZIONE: risultano voci \"{DESCRIZIONE}\": id {[v.id for v in rimaste]}. Eliminarle dall'app.")
        sys.exit(1)
    print(f'Inserita: id={inserita.id}')

    # ------------------------------------------------------------ modifica
    print('\n## Modifica')
    try:
        salvata = client.update_voce(inserita.id, conto_attuale=CONTO, data_operazione=ieri, note=NOTA, debug=True)
    except Exception as e:
        print(f'MODIFICA FALLITA: {type(e).__name__}: {e}')
        elimina(client, inserita.id)
        sys.exit(1)

    riletta = client.get_voce(inserita.id, conto=CONTO)
    differenze = []
    for nome, v in (('risposta', salvata), ('rilettura', riletta)):
        if v.id != inserita.id:
            differenze.append(f'{nome}: id')
        if v.descrizione != DESCRIZIONE:
            differenze.append(f'{nome}: descrizione')
        if round(v.importo, 2) != -IMPORTO:
            differenze.append(f'{nome}: importo')
        if not v.dati_uscita or v.dati_uscita.idtipo != TIPO:
            differenze.append(f'{nome}: tipo')
        if not v.conto or v.conto.id != CONTO:
            differenze.append(f'{nome}: conto')
        if v.data_operazione.astimezone(ROME).date() != ieri:
            differenze.append(f'{nome}: data ({v.data_operazione.isoformat()})')
        if v.note != NOTA:
            differenze.append(f'{nome}: nota ({v.note!r})')
    print(f'Confronto: {"OK" if not differenze else "DIFFERENZE in " + ", ".join(differenze)}')

    # --------------------------------------------------------- eliminazione
    client.valida_eliminazione(riletta)
    elimina(client, inserita.id)
    rimaste = voci_di_prova(client, (ieri, oggi))
    if rimaste:
        print(f'ATTENZIONE: risultano ancora voci "{DESCRIZIONE}": id {[v.id for v in rimaste]}.')
        print("Eliminarle dall'app.")
        sys.exit(1)
    print('Verifica: nessuna voce di prova rimasta.')
    if differenze:
        print('\n## Fine: operazioni eseguite, ma la modifica ha dato differenze (vedi sopra).')
    else:
        print('\n## Fine: inserimento, modifica ed eliminazione riusciti.')
    sys.exit(1 if differenze else 0)


if __name__ == '__main__':
    main()
