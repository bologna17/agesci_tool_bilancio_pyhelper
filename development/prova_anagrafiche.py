"""
Prova dal vivo della gestione di categorie, giroconti e conti, con il modulo.

ATTENZIONE: scrive sul bilancio reale. In tre blocchi, ciascuno facoltativo:
  1. categoria "TEST MCP": creazione, rinomina, eliminazione;
  2. giroconto da 0,01 € con nota "TEST MCP" tra due conti attivi: creazione, modifica della
     nota, eliminazione;
  3. conto "TEST MCP" (tipo Altro Digitale): creazione, modifica della descrizione, eliminazione.
Ogni singola scrittura viene mostrata e chiede conferma ("si"); dopo ogni passo il risultato
viene riletto. Se un passo fallisce, prova a eliminare quanto creato e dice cosa resta da
eliminare a mano.

Credenziali e parametri come per prova_scrittura.py (TB_CODICE_SOCIO, TB_PASSWORD,
TB_INCARICO, TB_ANNO, TB_CONTO). In più TB_CONTO_2, conto di arrivo del giroconto (se manca,
lo script mostra i conti attivi e lo chiede).

Uso:
    ../.venv/bin/python development/prova_anagrafiche.py
"""

import datetime
import logging
import os
import sys

from agesci_tool_bilancio_pyhelper import ROME, ToolBilancioClient

from prova_scrittura import ANNO, CONTO, DESCRIZIONE, IMPORTO, INCARICO, credenziali, stop

TIPO_ALTRO_DIGITALE = 4


def conferma(testo: str) -> bool:
    return input(f'\n>>> {testo}\n    Scrivi "si" per eseguire: ').strip().lower() == 'si'


def passo(nome, funzione, *args, **kwargs):
    '''Esegue una scrittura; in caso di errore lo stampa e ritorna None'''
    try:
        risultato = funzione(*args, **kwargs)
        print(f'    {nome}: OK')
        return risultato if risultato is not None else True
    except Exception as e:
        print(f'    {nome} FALLITO: {type(e).__name__}: {e}')
        return None


def prova_categoria(client) -> bool:
    print('\n## 1. Categoria')
    if any(c.label.startswith(DESCRIZIONE) for c in client.categorie):
        print(f'    Esiste già una categoria "{DESCRIZIONE}...": eliminarla prima dall\'app. Salto.')
        return False
    if not conferma(f'Creare la categoria "{DESCRIZIONE}"?'):
        return True
    categoria = passo('Creazione', client.save_categoria, DESCRIZIONE, debug=True)
    if categoria is None:
        return False
    print(f'    Categoria creata: id={categoria.id}')
    ok = True
    nuovo_nome = f'{DESCRIZIONE} rinominata'
    if conferma(f'Rinominare la categoria {categoria.id} in "{nuovo_nome}"?'):
        rinominata = passo('Rinomina', client.save_categoria, nuovo_nome, categoria=categoria.id, debug=True)
        ok = bool(rinominata) and rinominata.id == categoria.id
        print(f'    Rilettura: {"OK" if ok else "DIFFERENZE"}')
    if conferma(f'Eliminare la categoria {categoria.id}?'):
        if passo('Eliminazione', client.delete_categoria, categoria.id, debug=True) is None:
            print(f"    Eliminare a mano dall'app la categoria id={categoria.id}.")
            return False
    else:
        print(f"    Categoria {categoria.id} lasciata: eliminarla dall'app.")
    return ok


def scegli_conto_arrivo(client, conto_partenza) -> int:
    if os.environ.get('TB_CONTO_2'):
        return int(os.environ['TB_CONTO_2'])
    print('    Conti attivi:')
    for c in client.conti:
        if c.id != conto_partenza:
            print(f'      {c.id}: {c.label} ({c.tipoconto_str})')
    risposta = input('    Id del conto di arrivo del giroconto (invio per saltare): ').strip()
    return int(risposta) if risposta.isdigit() else 0


def prova_giroconto(client, oggi) -> bool:
    print('\n## 2. Giroconto')
    conti = {c.id: c for c in client.conti}
    if CONTO not in conti:
        print(f'    Il conto {CONTO} non è tra i conti attivi. Salto.')
        return False
    arrivo = scegli_conto_arrivo(client, CONTO)
    if not arrivo:
        return True
    if arrivo not in conti or arrivo == CONTO:
        print(f'    Conto di arrivo {arrivo} non valido. Salto.')
        return False
    if any(g.note and g.note.startswith(DESCRIZIONE) for g in client.list_giroconti()):
        print(f'    Esiste già un giroconto con nota "{DESCRIZIONE}...": eliminarlo prima dall\'app. Salto.')
        return False
    descrizione = (f'{oggi:%d/%m/%Y}, {IMPORTO:.2f} € da "{conti[CONTO].label}" a "{conti[arrivo].label}", '
                   f'nota "{DESCRIZIONE}"')
    if not conferma(f'Registrare il giroconto {descrizione}?'):
        return True
    giroconto = passo('Creazione', client.save_giroconto, CONTO, arrivo, IMPORTO, oggi, note=DESCRIZIONE, debug=True)
    if giroconto is None:
        rimasti = [g.id for g in client.list_giroconti() if g.note == DESCRIZIONE]
        if rimasti:
            print(f"    ATTENZIONE: risultano giroconti \"{DESCRIZIONE}\": id {rimasti}. Eliminarli dall'app.")
        return False
    print(f'    Giroconto creato: {giroconto}')

    ok = True
    voci = {v.id: v for v in client.list_voci(data_da=oggi, data_a=oggi)}
    for voceid, conto, segno in ((giroconto.da_voce_id, CONTO, -1), (giroconto.a_voce_id, arrivo, 1)):
        v = voci.get(voceid)
        if v is None:
            print(f'    Voce collegata {voceid}: NON TROVATA tra le voci di oggi')
            ok = False
            continue
        corretta = v.conto is not None and v.conto.id == conto and round(v.importo, 2) == segno * IMPORTO
        ok = ok and corretta
        print(f'    Voce collegata {voceid}: conto {v.conto.label if v.conto else None}, importo {v.importo}, '
              f'descrizione {v.descrizione!r}, tipo {getattr(v.dati_uscita or v.dati_entrata, "codicetipo", None)!r} '
              f'{"OK" if corretta else "DIFFERENZE"}')
    try:
        client.valida_eliminazione(client.get_voce(giroconto.da_voce_id, conto=CONTO))
        print('    Protezione delle voci del giroconto: NON SCATTATA')
        ok = False
    except ValueError as e:
        print(f'    Protezione delle voci del giroconto: OK ({e})')
    except Exception as e:
        print(f'    Protezione delle voci del giroconto: errore {type(e).__name__}: {e}')
        ok = False

    nota = f'{DESCRIZIONE} modifica'
    if conferma(f'Cambiare la nota del giroconto {giroconto.id} in "{nota}"?'):
        modificato = passo('Modifica', client.save_giroconto, note=nota, giroconto=giroconto.id, debug=True)
        corretto = bool(modificato) and modificato.note == nota and round(modificato.importo, 2) == IMPORTO \
            and modificato.da_conto_id == CONTO and modificato.a_conto_id == arrivo
        ok = ok and corretto
        print(f'    Rilettura: {"OK" if corretto else "DIFFERENZE"} {modificato}')
    if conferma(f'Eliminare il giroconto {giroconto.id} (e le sue due voci)?'):
        if passo('Eliminazione', client.delete_giroconto, giroconto.id, debug=True) is None:
            print(f"    Eliminare a mano dall'app il giroconto id={giroconto.id}.")
            return False
        rimaste = {v.id for v in client.list_voci(data_da=oggi, data_a=oggi)} & {
            giroconto.da_voce_id, giroconto.a_voce_id}
        print(f'    Voci collegate rimaste: {sorted(rimaste) or "nessuna"}')
        ok = ok and not rimaste
    else:
        print(f"    Giroconto {giroconto.id} lasciato: eliminarlo dall'app.")
    return ok


def prova_conto(client, anno) -> bool:
    print('\n## 3. Conto')
    tutti = client.list_conti_tutti()
    if any(c.label.startswith(DESCRIZIONE) for c in tutti):
        print(f'    Esiste già un conto "{DESCRIZIONE}...": eliminarlo prima dall\'app. Salto.')
        return False
    limite = client._limite_conti()
    print(f'    Conti aperti: {len(client.conti)} (massimo {limite if limite is not None else "non indicato"})')
    inizio = anno.start.astimezone(ROME).date()
    if not conferma(f'Creare il conto "{DESCRIZIONE}" (Altro Digitale, attivo dal {inizio:%d/%m/%Y})?'):
        return True
    conto = passo('Creazione', client.save_conto, DESCRIZIONE, descrizione=DESCRIZIONE,
                  idtipoconto=TIPO_ALTRO_DIGITALE, data_inizio=inizio, debug=True)
    if conto is None:
        rimasti = [c.id for c in client.list_conti_tutti() if c.label == DESCRIZIONE]
        if rimasti:
            print(f"    ATTENZIONE: risultano conti \"{DESCRIZIONE}\": id {rimasti}. Eliminarli dall'app.")
        return False
    print(f'    Conto creato: id={conto.id}, tipo={conto.tipoconto_str}, dal {conto.data_inizio_attivita}')
    ok = conto.idtipoconto == TIPO_ALTRO_DIGITALE and conto.data_inizio_attivita.date() == inizio

    descrizione = f'{DESCRIZIONE} modifica'
    if conferma(f'Cambiare la descrizione del conto {conto.id} in "{descrizione}"?'):
        modificato = passo('Modifica', client.save_conto, conto=conto.id, descrizione=descrizione, debug=True)
        corretto = bool(modificato) and modificato.descrizione == descrizione and modificato.label == DESCRIZIONE \
            and modificato.data_inizio_attivita.date() == inizio
        ok = ok and corretto
        print(f'    Rilettura: {"OK" if corretto else "DIFFERENZE"}')
    if conferma(f'Eliminare il conto {conto.id}?'):
        if passo('Eliminazione', client.delete_conto, conto.id, debug=True) is None:
            print(f"    Eliminare a mano dall'app il conto id={conto.id}.")
            return False
    else:
        print(f"    Conto {conto.id} lasciato: eliminarlo dall'app.")
    return ok


def main():
    logging.basicConfig(level=logging.INFO, format='  [%(levelname)s] %(message)s')
    codice, password = credenziali()

    client = ToolBilancioClient(codice)
    client.login(password)
    del password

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
    if not (anno.in_corso and anno.modificabile) or client.is_anno_bloccato():
        stop("l'anno deve essere in corso, modificabile e non bloccato")

    esiti = {
        'categoria': prova_categoria(client),
        'giroconto': prova_giroconto(client, datetime.date.today()),
        'conto': prova_conto(client, anno),
    }
    print('\n## Fine')
    for nome, ok in esiti.items():
        print(f'  {nome}: {"OK" if ok else "PROBLEMI (vedi sopra)"}')
    sys.exit(0 if all(esiti.values()) else 1)


if __name__ == '__main__':
    main()
