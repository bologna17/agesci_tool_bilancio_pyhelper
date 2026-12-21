### AGESCI TOOL BILANCIO PYHELPER

Questo modulo python nasce con l'idea di poter aiutare ad automatizzare le operazioni di inserimento di grosse quantità di dati sul portale/app
[https://bilancio.agesci.it/](https://bilancio.agesci.it/)

Potrebbe essere utile a capi scout AGESCI, soprattuto a tesorieri di gruppo o di unità, per scrivere script che permettano, ad esempio, di caricare tutte le operazioni presenti sul foglio di calcolo.

Questo modulo non è ufficiale ma è stato creato analizzando le chiamate fatte dalla Single Page Application mentre la usavo. Se cambiano qualcosa potrebbe smettere di funzionare.

Io ho provato il grosso con il mio accesso da tesoriere di gruppo e, in parte, da capo unità. Non ho idea se funzionalità con accesso limitato ai tesorieri di zona possano funzionare.

#### Terminologie usate nelle API e classi corrispondenti

Alcuni termini usati negli endpoint e nei payload:
1. rendiconto/rendicontoid e affini: si intende un anno di esercizio/di bilancio, ad esempio l'anno di esercizio/bilancio 2023-2024 è identificato da rendicontoid = 3.
2. incarico e accesso: è una tripletta di 3 valori interi che identificano il ruolo/l'incarico/le autorizzazioni di un certo socio, si accompagnano a delle informazioni su unità, gruppo, zona, regione di appartenenza. Ad esempio possono identificare "essere incaricato tesoriere di gruppo per il gruppo X, zona, Y, regione Z" oppure "essere capo unità dell'unità U, gruppo X, zona Y, regione Z", eccetera...
3. conto: un conto corrente o una cassa contanti o una carta prepagate. Gli stessi oggetti che trovate nella pagina "Configura Conti" del portale
4. voci: tutte le operazioni che vengono inserite nella pagina "Prima Nota", ovvero ogni voce di entrata o di uscita da un conto
5. categorie: si tratta di una etichetta che può essere applicata ad ogni voce/operazione

Per gestire in python questi oggetti ho sviluppato delle classi:
1. `AnnoEsercizio`
2. `DescrizioneAccesso`
3. `ContoCassa`
4. `VoceBilancio`
5. `Categoria`

Vedere gli esempi. Non penso scriverò della documentazione.

#### Login e load dati

Esempio base di login:

```python
from agesci_tool_bilancio_pyhelper import ToolBilancioClient

CODICE_SOCIO = '123456'
BUONASTRADA_PASSWORD = 'password'

client = ToolBilancioClient(CODICE_SOCIO, BUONASTRADA_PASSWORD)
client.login_and_load()
```

La password si può anche passare solo al login, così il client non la conserva:

```python
client = ToolBilancioClient(CODICE_SOCIO)
client.login_and_load(BUONASTRADA_PASSWORD)
```

Il token di accesso dura 7 giorni. Per riusarlo senza password (ad esempio in un servizio che non deve conservare le credenziali) si salvano `client.token` e `client.user_info` e si ricrea il client:

```python
client = ToolBilancioClient.from_token(token, user_info)
client.load()
```

#### Incarico e anno di esercizio

Quasi tutte le chiamate dipendono dall'incarico e dall'anno di esercizio selezionati.

- Incarico: di default il primo non in sola lettura, come fa l'app. Gli incarichi sono in `client.accessi_incarichi` (con `descrizione`, ad esempio "Capo gruppo - NOME GRUPPO", e `sola_lettura`); si cambia con `client.select_incarico(indice)`.
- Anno: di default quello in corso, altrimenti il più recente ancora modificabile. Gli anni sono in `client.anni_esercizio` (con `in_corso` e `modificabile`); si cambia con `client.select_anno_esercizio(rendicontoid)`. `client.is_anno_bloccato()` dice se il servizio permette ancora modifiche.

Cambiando incarico o anno conti e categorie vengono ricaricati.

#### Letture

- `client.conti`, `client.categorie`: conti attivi e categorie
- `client.list_voci(conto=..., data_da=..., data_a=..., categoria=..., tipo='entrata'|'uscita', unita=...)`: voci di prima nota, filtrate e ordinate per data (`unita='L1'` per le voci di un'unità, `senza_unita=True` per quelle non assegnate). Il servizio filtra solo per conto, gli altri filtri sono applicati sul risultato. Come la prima nota dell'app, comprende i movimenti delle raccolte fondi occasionali (`voce.is_movimento_raccolta_fondi`), che contano nei saldi ma si modificano solo dalla sezione Raccolte fondi: senza di loro il servizio calcola anche i saldi iniziali in modo diverso dall'app. Con `anno=rendicontoid` legge le voci di un altro anno dello stesso incarico senza cambiare quello selezionato (i tipi sono quelli di quell'anno: vanno confrontati per descrizione, non per id).
- `client.get_voce(id, conto=...)`: una voce cercata per id (il conto è facoltativo).
- `client.get_unita()`: unità a cui si possono assegnare le voci (codice come "L1", nome e `label` come nell'app). Come nell'app, l'unità si sceglie solo negli incarichi di gruppo, da capo gruppo o tesoriere di gruppo; il gruppo stesso compare come unità "G1". L'elenco arriva con i dati del login, non con una chiamata a parte.
- `client.get_tipi_voce(verso='entrata'|'uscita', scout=None)`: tipi di entrata/uscita utilizzabili con l'incarico selezionato. Ci sono le voci del ministero e le voci "scout", più dettagliate, diverse per gruppo, zona e regione. Gli id cambiano ogni anno, per cui i file in `development/tipologie-*.json` sono solo un esempio storico.

#### Scritture

`client.post_voce(voce)` inserisce una voce. Prima dell'invio la voce viene controllata (`client.valida_voce(voce)`): incarico non in sola lettura, conto attivo, una sola tra entrata e uscita con importo diverso da 0, tipo valido per l'incarico, data dentro l'anno, anno non bloccato, unità (`voce.unita_codice`, facoltativa) tra quelle di `get_unita()`; dall'anno 2024-25 non è ammesso il tipo C.2, come nell'app. Il nome dell'unità lo aggiunge il client. Se il servizio rifiuta l'operazione viene sollevato `ToolBilancioRifiutoError` con il messaggio del servizio.

`client.update_voce(id, descrizione=..., data_operazione=..., importo=..., verso=..., idtipo=..., conto=..., categoria=..., note=..., unita=...)` modifica una voce come fa l'app: la rilegge dal servizio, cambia solo i campi indicati e la rimanda con il suo id. Per togliere la categoria si passa `categoria=None`, per togliere l'unità `unita=None`. Cambiando tra entrata e uscita vanno indicati anche importo e tipo. Valgono gli stessi controlli dell'inserimento; il tipo che la voce già ha è accettato anche se oggi non sarebbe più selezionabile. Le voci consolidate e i saldi iniziali non si modificano. Con `solo_verifica=True` fa tutti i controlli senza inviare nulla e ritorna la voce come sarebbe dopo la modifica (lo stesso vale per `save_giroconto`).

`client.delete_voce(id, contoid=...)` elimina una voce. `client.valida_eliminazione(client.get_voce(id))` fa prima i controlli: incarico, anno modificabile e non bloccato, voce non consolidata e non saldo iniziale.

Le due voci che il servizio crea per ogni giroconto si cambiano solo attraverso il giroconto: `update_voce` e `valida_eliminazione` le rifiutano.

Categorie, conti e giroconti:

- `client.save_categoria(nome)` crea una categoria, `client.save_categoria(nome, categoria=id)` la rinomina, `client.delete_categoria(id)` la elimina. I nomi non si ripetono.
- `client.list_conti_tutti()` elenca anche i conti chiusi (`client.conti` contiene solo quelli attivi; i conti "dummy" che l'app nasconde sono esclusi). `client.save_conto(nome, descrizione=..., idtipoconto=..., data_inizio=...)` crea un conto; con `conto=id` modifica solo i campi indicati, `data_fine=data` lo chiude e `data_fine=None` lo riapre. Come nell'app, i conti aperti sono al massimo 16 per la zona e 4 per ogni unità per il gruppo. `client.delete_conto(id)` elimina un conto senza voci né giroconti nell'anno.
- `client.list_giroconti()` elenca i giroconti dell'anno; `client.save_giroconto(da_conto, a_conto, importo, data, note=...)` ne registra uno tra due conti attivi, con `giroconto=id` lo modifica (solo i campi indicati); `client.delete_giroconto(id)` lo elimina.

Attenzione: non esiste un ambiente di prova, ogni scrittura finisce nel bilancio reale.

#### Messaggi ed errori

Il modulo usa `logging` (logger `agesci_tool_bilancio_pyhelper`) e non stampa nulla. Per vedere i messaggi:

```python
import logging
logging.basicConfig(level=logging.INFO)
```

Password e token non vengono mai registrati. Tutte le richieste hanno un timeout (30 secondi di default, parametro `timeout` del client). Gli errori sono eccezioni `ToolBilancio...Error`, definite in `errors.py`.

# Esempi

Vedere `esempio.py` per vedere un esempio aggiornato di utilizzo del modulo.

Nella cartella `archivio` ci sono un po' di script che ho scritto. Ma alcuni potrebbero non funzionare con l'ultima versione.

#### Prerequisiti e installazione

Python 3.11 o successivo. Moduli requests, pyjwt e pytz.

```bash
pip install git+https://github.com/Agno94/agesci_tool_bilancio_pyhelper.git
```

#### Test

I test usano risposte HTTP simulate e non chiamano il servizio reale:

```bash
pip install -e '.[dev]'
pytest
```

`development/verifica_lettura.py` fa invece una verifica dal vivo, in sola lettura, con le proprie credenziali (vedi le istruzioni nel file).

#### Licenza

Vedi `LICENSE`: licenza di tipo MIT, con in più il divieto di includere il software in dataset usati per addestrare o migliorare algoritmi di apprendimento automatico, inclusi intelligenza artificiale, elaborazione del linguaggio naturale e data mining.
