"""
Prova dal vivo dell'unità delle voci, con il modulo.

Prima parte, solo lettura: mostra le unità dell'incarico come le propone l'app web e quante
voci dell'anno sono già assegnate a ciascuna unità.

Seconda parte, solo dopo conferma. ATTENZIONE: scrive sul bilancio reale. Inserisce un'uscita
da 0,01 € con descrizione "TEST MCP" assegnata a un'unità, le cambia unità, la toglie, e infine
elimina la voce, controllando ogni passaggio rileggendo la voce. Si ferma al primo problema.

Credenziali come per prova_scrittura.py (TB_CODICE_SOCIO, TB_PASSWORD, oppure richieste a
terminale). Parametri, modificabili con variabili d'ambiente:
    TB_INCARICO   indice dell'incarico di gruppo (default 0)
    TB_ANNO       rendicontoid, oppure anno di inizio (es. 2025 per il 2025-26); default
                  quello in corso; ammesso anche un anno precedente ancora modificabile
    TB_CONTO      id del conto (default: il primo conto attivo)
    TB_TIPO       id del tipo di uscita (default: la prima voce scout di uscita del gruppo)
    TB_UNITA      codice dell'unità del primo inserimento (default: la prima unità non di gruppo)

Uso:
    ../.venv/bin/python development/prova_unita.py
"""

import collections
import datetime
import logging
import os
import sys

from agesci_tool_bilancio_pyhelper import (
    DettagliVoce,
    ToolBilancioClient,
    VoceBilancio,
    create_localized_datetime,
)

from prova_scrittura import DESCRIZIONE, IMPORTO, credenziali, stop

INCARICO = int(os.environ.get('TB_INCARICO', '0'))


def voci_di_prova(client, conto, oggi):
    return [
        v for v in client.list_voci(conto=conto, data_da=oggi, data_a=oggi)
        if v.descrizione == DESCRIZIONE and round(abs(v.importo), 2) == IMPORTO
    ]


def elimina(client, voceid, conto):
    print('\n## Eliminazione')
    try:
        client.delete_voce(voceid, contoid=conto)
        print(f'Eliminata voce {voceid}')
    except Exception as e:
        print(f'ELIMINAZIONE FALLITA: {type(e).__name__}: {e}')
        print(f"Eliminare a mano dall'app la voce id={voceid} (\"{DESCRIZIONE}\").")
        sys.exit(1)


def controlla(client, voceid, conto, atteso, nome):
    '''Rilegge la voce e confronta l'unità con quella attesa (None = nessuna unità)'''
    riletta = client.get_voce(voceid, conto=conto)
    codice = atteso.codice if atteso else None
    nome_atteso = (atteso.nome if atteso else None) or None
    esito = riletta.unita_codice == codice and (riletta.unita_nome or None) == nome_atteso
    print(f'{nome}: unita_codice={riletta.unita_codice!r} unita_nome={riletta.unita_nome!r} '
          f'unitaFullName={riletta.unita_full_name!r} -> {"OK" if esito else "DIVERSO dall atteso " + repr(codice)}')
    return esito, riletta


def main():
    logging.basicConfig(level=logging.WARNING, format='  [%(levelname)s] %(message)s')
    codice_socio, password = credenziali()

    client = ToolBilancioClient(codice_socio)
    client.login(password)
    del password

    # -------------------------------------------------------------- lettura
    print('\n## Incarico e anno')
    if not 0 <= INCARICO < len(client.accessi_incarichi):
        stop(f'incarico {INCARICO} inesistente')
    client.select_incarico(INCARICO, reload=False)
    accesso = client.accesso_incarico_active
    print(f'Incarico: {accesso.descrizione} (tipoIncarico={accesso.tipoIncarico}, accessoTipo={accesso.accessoTipo})')
    client.load_anni_esercizio()
    print('Anni di esercizio:')
    for a in client.anni_esercizio:
        print(f'  id={a.id:<4} {a.longlabel}  in_corso={a.in_corso} modificabile={a.modificabile}')
    if os.environ.get('TB_ANNO'):
        valore = int(os.environ['TB_ANNO'])
        # Un valore come 2025 indica l'anno di esercizio che inizia il 1 ottobre di quell'anno
        scelto = next((a for a in client.anni_esercizio
                       if (a.start.year == valore if valore >= 2000 else a.id == valore)), None)
        if scelto is None:
            stop(f'anno di esercizio {valore} inesistente')
        client.select_anno_esercizio(scelto)
    else:
        client.load_conti()
        client.load_categorie()
    anno = client.anno_esercizio_active
    print(f'Anno: {anno.longlabel} (in corso={anno.in_corso}, modificabile={anno.modificabile})')

    print('\n## Unità nei dati del login')
    dati = client._incarico_grezzo().get('dati') or {}
    print(f'Campi dei dati dell\'incarico (solo i nomi): {sorted(dati)}')
    for campo in ('unita', 'unitaAttive', 'storicoUnita'):
        righe = dati.get(campo)
        if not isinstance(righe, list):
            print(f'{campo}: {type(righe).__name__}')
            continue
        chiavi = sorted({k for u in righe if isinstance(u, dict) for k in u})
        print(f'{campo}: {len(righe)} righe, campi: {chiavi}')
        for u in righe:
            if isinstance(u, dict):
                print(f"  anno={u.get('anno')!r} cun={u.get('cun')!r} prog={u.get('prog')!r} nome={u.get('nome')!r}")
    print(f'Anno usato per lo storico: {anno.end.year}')
    print(f'Assegnazione unità permessa con questo incarico: {accesso.assegna_unita}')
    unita = client.get_unita()
    print('Unità proposte (come la tendina dell\'app):')
    for u in unita:
        print(f'  {u.codice:4} {u.label}')

    print('\n## Voci dell\'anno per unità')
    voci = client.list_voci()
    conteggio = collections.Counter(v.unita_codice for v in voci)
    esempi = {}
    for v in voci:
        esempi.setdefault(v.unita_codice, (v.unita_nome, v.unita_full_name))
    for codice, n in sorted(conteggio.items(), key=lambda x: (x[0] is None, x[0] or '')):
        nome, completo = esempi[codice]
        print(f'  {codice!r:6} {n:4} voci   unita_nome={nome!r} unitaFullName={completo!r}')

    if not unita or not accesso.assegna_unita:
        stop('nessuna unità assegnabile con questo incarico: impossibile provare la scrittura')

    # --------------------------------------------------- preparazione prova
    if not anno.modificabile:
        stop("l'anno deve essere modificabile")
    if not anno.in_corso:
        print(f"\nATTENZIONE: l'anno {anno.longlabel} non è quello in corso (scelto con TB_ANNO).")
    # La voce di prova va dentro l'anno scelto: oggi, oppure l'ultimo giorno di un anno precedente
    oggi = datetime.date.today()
    inizio, fine = anno.start.date(), anno.end.date()
    if not inizio <= oggi <= fine:
        oggi = fine
    contoid = int(os.environ['TB_CONTO']) if os.environ.get('TB_CONTO') else (
        client.conti[0].id if client.conti else None)
    conto = next((c for c in client.conti if c.id == contoid), None)
    if conto is None:
        stop(f'conto {contoid} non tra i conti attivi')
    tipi = client.get_tipi_voce('uscita', scout=True)
    tipoid = int(os.environ['TB_TIPO']) if os.environ.get('TB_TIPO') else (tipi[0].id if tipi else None)
    tipo = next((t for t in client.get_tipi_voce('uscita') if t.id == tipoid), None)
    if tipo is None:
        stop(f'tipo di uscita {tipoid} non valido per questo incarico')
    codice_prima = os.environ.get('TB_UNITA') or next((u.codice for u in unita if not u.is_gruppo), unita[0].codice)
    prima = client._trova_unita(codice_prima)
    seconda = next((u for u in unita if u.codice != prima.codice), None)
    if seconda is None:
        stop('serve almeno una seconda unità per provare il cambio')

    if voci_di_prova(client, conto.id, oggi):
        stop(f'ci sono già voci "{DESCRIZIONE}" del {oggi:%d/%m/%Y} su questo conto: eliminarle prima dall\'app')
    voce = VoceBilancio(
        descrizione=DESCRIZIONE,
        conto=conto,
        data_operazione=create_localized_datetime(oggi.year, oggi.month, oggi.day),
        dati_uscita=DettagliVoce(importo=IMPORTO, idtipo=tipo.id),
        unita_codice=prima.codice,
    )
    client.valida_voce(voce)
    print('\nValidazione della voce: OK')

    # ------------------------------------------------------------- conferma
    print('\n## Operazioni previste (4 scritture)')
    print(f'  1. inserimento: {oggi:%d/%m/%Y}  uscita {IMPORTO:.2f} €  "{DESCRIZIONE}"  unità {prima.label}')
    print(f'     conto {conto.label} ({conto.id}), tipo {tipo.label} ({tipo.id})')
    print(f'     incarico {accesso.descrizione}, anno {anno.longlabel}')
    print(f'  2. modifica della stessa voce: unità {seconda.label}')
    print('  3. modifica della stessa voce: unità tolta')
    print('  4. eliminazione della voce')
    if input('\nScrivi "si" per procedere: ').strip().lower() != 'si':
        stop('annullato')

    # --------------------------------------------------------------- prova
    print('\n## Inserimento')
    try:
        inserita = client.post_voce(voce)
    except Exception as e:
        print(f'Inserimento fallito: {type(e).__name__}: {e}')
        rimaste = voci_di_prova(client, conto.id, oggi)
        if rimaste:
            print(f"ATTENZIONE: risultano voci \"{DESCRIZIONE}\": id {[v.id for v in rimaste]}. Eliminarle dall'app.")
        sys.exit(1)
    print(f'Inserita: id={inserita.id}')
    esiti = []
    try:
        esiti.append(controlla(client, inserita.id, conto.id, prima, 'Dopo inserimento')[0])
        print('\n## Cambio unità')
        client.update_voce(inserita.id, conto_attuale=conto.id, unita=seconda.codice)
        esiti.append(controlla(client, inserita.id, conto.id, seconda, 'Dopo cambio')[0])
        print('\n## Unità tolta')
        client.update_voce(inserita.id, conto_attuale=conto.id, unita=None)
        esiti.append(controlla(client, inserita.id, conto.id, None, 'Dopo rimozione')[0])
    except Exception as e:
        print(f'MODIFICA FALLITA: {type(e).__name__}: {e}')
        esiti.append(False)

    riletta = client.get_voce(inserita.id, conto=conto.id)
    client.valida_eliminazione(riletta)
    elimina(client, inserita.id, conto.id)
    rimaste = voci_di_prova(client, conto.id, oggi)
    if rimaste:
        print(f'ATTENZIONE: risultano ancora voci "{DESCRIZIONE}": id {[v.id for v in rimaste]}. Eliminarle dall\'app.')
        sys.exit(1)
    print('Verifica: nessuna voce di prova rimasta.')
    if all(esiti):
        print('\n## Fine: inserimento, cambio e rimozione dell\'unità riusciti; voce eliminata.')
        sys.exit(0)
    print('\n## Fine: voce eliminata, ma qualche controllo sull\'unità non è tornato (vedi sopra).')
    sys.exit(1)


if __name__ == '__main__':
    main()
