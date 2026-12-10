import json
import datetime
import logging
from typing import Any, Optional, Union

import requests
import jwt

from .errors import ToolBilancioHttpError
from .errors import ToolBilancioLoginError
from .errors import ToolBilancioNoAnnoError
from .errors import ToolBilancioNoIncaricoError
from .errors import ToolBilancioNoLoginError
from .errors import ToolBilancioResponseError
from .errors import ToolBilancioRifiutoError


from .types import AnnoEsercizio
from .types import VoceBilancio
from .types import DettagliVoce
from .types import Categoria
from .types import ContoCassa
from .types import DescrizioneAccesso
from .types import TipoVoce

from .utils import ROME


API_BASE_URL = 'https://bilancio.agesci.it/api'
logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 30
'''Timeout in secondi per ogni richiesta HTTP'''


class _Invariato:
    def __repr__(self):
        return 'INVARIATO'


INVARIATO: Any = _Invariato()
'''Valore predefinito dei campi di update_voce in cui None ha un significato (es. togliere la categoria)'''


class ToolBilancioClient:

    def __init__(
        self,
        usercode: Optional[str] = None,
        password: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT,
    ):
        '''
        `password` è facoltativa: si può passare direttamente a login(), così il client non la
        conserva, oppure creare il client da un token già ottenuto con from_token().
        '''
        # requests.Session per non settare ogni volta gli headers
        self.session = requests.Session()
        self.timeout = timeout
        # Info login, inizializzate a none
        self.usercode = usercode
        self.password = password
        self.token: Optional[str] = None
        self.token_expires_at: Optional[datetime.datetime] = None
        self.user_info: Optional[dict] = None
        '''Campo userInfo della risposta di login (contiene anche dati personali: non registrarlo)'''
        # Descrizioni accessi/incarichi autorizzati
        self.accessi_incarichi: list[DescrizioneAccesso] = None
        self.accesso_incarico_active: Optional[DescrizioneAccesso] = None
        # Attributi "rendiconti"(ovvero anni esercizio bilancio)
        self.anni_esercizio: list[AnnoEsercizio] = []
        self.anno_esercizio_active: Optional[AnnoEsercizio] = None
        # Altributo conti(casse/banche)
        self.conti: list[ContoCassa] = []
        self.tipi_conto: Optional[dict[int, str]] = None
        '''Mappa idtipoconto -> nome, caricata da /conto/tipi_conto al primo load_conti()'''
        # Altributo categorie
        self.categorie: list[Categoria] = []
        # Tipi di entrata/uscita (codici ministeriali e voci scout), caricati alla prima richiesta
        self.tipi_voce: Optional[list[TipoVoce]] = None

    @classmethod
    def from_token(cls, token: str, user_info: dict, timeout: float = DEFAULT_TIMEOUT) -> 'ToolBilancioClient':
        '''
        Crea un client da una sessione già ottenuta (token e user_info di un login precedente),
        senza bisogno della password. Non fa chiamate: usare load() per caricare i dati.
        '''
        client = cls(usercode=str(user_info['codiceSocio']), timeout=timeout)
        client._set_session(token, user_info)
        return client

    def login_and_load(self, password: Optional[str] = None):
        # Login
        self.login(password)
        self.load()

    def load(self):
        '''Carica anni di esercizio e, se è stato possibile selezionare anno e incarico, conti e categorie'''
        # Inizializzazione "rendiconti"(ovvero anni esercizio bilancio)
        self.load_anni_esercizio()
        if self.anno_esercizio_active is None or self.accesso_incarico_active is None:
            logger.warning('Anno di esercizio o incarico non selezionato: conti e categorie non caricati')
            return
        # Inizializzazione conti(casse/banche)
        self.load_conti()
        # Inizializzazione categorie
        self.load_categorie()

    def login(self, password: Optional[str] = None):
        '''
        Login con codice socio e password. La password passata come argomento non viene
        conservata nel client; se manca si usa quella data al costruttore.
        '''
        password = password if password is not None else self.password
        if not self.usercode or not password:
            raise ValueError('Per il login servono codice socio e password')

        self.session.headers.pop('Authorization', None)
        response = self._request('POST', '/login', json={
            "username": self.usercode,
            "password": password,
        })
        del password

        if response.status_code in (400, 401, 403):
            raise ToolBilancioLoginError(f'Login rifiutato (HTTP {response.status_code})')
        self._check_status(response, 'Login')
        data = self._json(response, 'Login')
        if not isinstance(data, dict) or not data.get('accessToken') or not isinstance(data.get('userInfo'), dict):
            raise ToolBilancioLoginError('Login rifiutato: risposta senza token')

        self._set_session(data['accessToken'], data['userInfo'])
        logger.info('Login riuscito, token valido fino a %s', self.token_expires_at)

    def _set_session(self, token: str, user_info: dict):
        '''Imposta token e incarichi a partire dai dati restituiti dal login'''
        # Salva il token JWT
        self.token = token
        decoded_token = jwt.decode(
            self.token, options={"verify_signature": False})
        # Scadenza come datetime con fuso UTC: fromtimestamp senza tz darebbe l'ora locale "naive"
        self.token_expires_at = datetime.datetime.fromtimestamp(decoded_token["exp"], tz=datetime.timezone.utc)
        self.session.headers['Authorization'] = f'Bearer {self.token}'
        self.user_info = user_info

        # Dati socio
        main_tipo_incarico = user_info['tipoIncarico']
        self.accessi_incarichi = [
            DescrizioneAccesso.from_payload_incarico(
                usercode=self.usercode,
                main=main_tipo_incarico,
                incarico_socio=raw_incarico,
            )
            for raw_incarico in user_info.get("incarichiSocio") or []
        ]
        self.accesso_incarico_active = self._incarico_predefinito()

        if not self.accessi_incarichi:
            logger.warning('Nessun accesso/incarico disponibile')

        logger.info(
            'Trovati %d incarichi/accessi autorizzati, scelto come attivo: %s',
            len(self.accessi_incarichi),
            self.accesso_incarico_active.descrizione if self.accesso_incarico_active else None,
        )

    def _incarico_predefinito(self) -> Optional[DescrizioneAccesso]:
        '''Come l'app web sceglie il primo incarico, saltando però quelli in sola lettura'''
        return next(
            (a for a in self.accessi_incarichi if not a.sola_lettura),
            self.accessi_incarichi[0] if self.accessi_incarichi else None,
        )

    def select_incarico(self, incarico: Union[int, DescrizioneAccesso], reload: bool = True):
        '''
        Seleziona l'incarico con cui lavorare, per indice in `accessi_incarichi` o come oggetto.
        Conti e categorie dipendono dall'incarico: con reload=True vengono ricaricati,
        altrimenti vengono svuotati.
        '''
        if isinstance(incarico, int):
            if not 0 <= incarico < len(self.accessi_incarichi or []):
                raise ValueError(f'Incarico {incarico} inesistente: disponibili {len(self.accessi_incarichi or [])}')
            incarico = self.accessi_incarichi[incarico]
        elif incarico not in (self.accessi_incarichi or []):
            raise ValueError('Incarico non presente tra quelli del socio')

        self.accesso_incarico_active = incarico
        self.conti = []
        self.categorie = []
        self.tipi_voce = None
        logger.info('Selezionato incarico: %s', incarico.descrizione)
        if reload and self.anno_esercizio_active is not None:
            self.load_conti()
            self.load_categorie()

    def _accesso(self) -> DescrizioneAccesso:
        if not self.is_authenticated():
            raise ToolBilancioNoLoginError()
        if self.accesso_incarico_active is None:
            raise ToolBilancioNoIncaricoError('Nessun incarico selezionato')
        return self.accesso_incarico_active

    def _payload_accesso(self) -> dict:
        '''Payload comune a quasi tutte le chiamate: incarico e anno di esercizio selezionati'''
        accesso = self._accesso()
        if self.anno_esercizio_active is None:
            raise ToolBilancioNoAnnoError('Nessun anno di esercizio selezionato')
        return {
            **accesso.to_payload(),
            **self.anno_esercizio_active.to_payload(),
        }

    def is_authenticated(self) -> bool:
        if self.token is None:
            return False

        return datetime.datetime.now(datetime.timezone.utc) < self.token_expires_at

    def load_anni_esercizio(self):
        if not self.is_authenticated():
            raise ToolBilancioNoLoginError()

        anni_raw = self._get_json('GET', '/rendiconto/list')
        self.anni_esercizio = [AnnoEsercizio.from_payload_item(obj_raw) for obj_raw in anni_raw]

        # Mantiene l'anno già selezionato se esiste ancora, altrimenti sceglie quello predefinito
        id_attivo = self.anno_esercizio_active.id if self.anno_esercizio_active else None
        self.anno_esercizio_active = (
            next((a for a in self.anni_esercizio if a.id == id_attivo), None)
            or self._anno_predefinito()
        )

        logger.info(
            'Trovati %d anni di esercizio, %d modificabili; selezionato: %s',
            len(self.anni_esercizio), sum(a.modificabile for a in self.anni_esercizio),
            self.anno_esercizio_active,
        )
        if self.anno_esercizio_active is None:
            logger.warning('Nessun anno di esercizio in corso o modificabile: selezionarne uno')

    def _anno_predefinito(self) -> Optional[AnnoEsercizio]:
        '''L'anno in corso; altrimenti il più recente ancora modificabile'''
        in_corso = next((a for a in self.anni_esercizio if a.in_corso), None)
        if in_corso:
            return in_corso
        modificabili = [a for a in self.anni_esercizio if a.modificabile]
        return max(modificabili, key=lambda a: a.start) if modificabili else None

    def select_anno_esercizio(self, anno: Union[int, AnnoEsercizio], reload: bool = True):
        '''
        Seleziona l'anno di esercizio, per id (rendicontoid) o come oggetto.
        Conti e categorie dipendono dall'anno: con reload=True vengono ricaricati,
        altrimenti vengono svuotati.
        '''
        if isinstance(anno, int):
            trovato = next((a for a in self.anni_esercizio if a.id == anno), None)
            if trovato is None:
                raise ValueError(f'Anno di esercizio {anno} inesistente')
            anno = trovato
        elif anno not in self.anni_esercizio:
            raise ValueError('Anno di esercizio non presente nella lista caricata')

        self.anno_esercizio_active = anno
        self.conti = []
        self.categorie = []
        self.tipi_voce = None
        logger.info('Selezionato anno di esercizio: %s', anno)
        if reload and self.accesso_incarico_active is not None:
            self.load_conti()
            self.load_categorie()

    def load_tipi_conto(self):
        tipi_raw = self._get_json('GET', '/conto/tipi_conto')
        try:
            self.tipi_conto = {int(t['value']): t['label'] for t in tipi_raw}
        except (TypeError, KeyError, ValueError) as e:
            raise ToolBilancioResponseError('Tipi di conto: formato della risposta inatteso') from e
        logger.info('Trovati %d tipi di conto', len(self.tipi_conto))

    def load_conti(self):
        payload = {
            **self._payload_accesso(),
            'loadAllByZona': False,
            'contoid': 0,
        }
        if self.tipi_conto is None:
            self.load_tipi_conto()

        conti_raw = self._get_json('POST', '/conto/listbyparams', json=payload)

        self.conti = []
        for obj_raw in conti_raw:
            conto_obj = ContoCassa.from_payload(obj_raw, self.tipi_conto)

            if not conto_obj.is_active(payload['rendicontoid']):
                logger.debug('Ignorato conto non attivo %s', conto_obj)
                continue

            self.conti.append(conto_obj)
            logger.debug('Trovato conto attivo %s', conto_obj)

        logger.info('Trovati %d conti/casse attive', len(self.conti))

    def load_categorie(self):
        if not self.is_authenticated():
            raise ToolBilancioNoLoginError()

        payload = {
            **self._payload_accesso(),
        }

        categorie_raw = self._get_json('POST', '/vocecassa/categorie', json=payload)
        self.categorie = list(map(Categoria.from_payload, categorie_raw))

        logger.info('Trovate %d categorie', len(self.categorie))

    def load_tipi_voce(self):
        '''
        Carica i tipi di entrata e uscita dell'anno selezionato. Come l'app web chiede l'elenco
        completo (all=true) solo per gli incarichi di livello regionale.
        '''
        accesso = self._accesso()
        if self.anno_esercizio_active is None:
            raise ToolBilancioNoAnnoError('Nessun anno di esercizio selezionato')
        params = {
            'all': 'true' if accesso.livello_tipi == 'r' else 'false',
            'rendicontoId': self.anno_esercizio_active.id,
        }
        tipi = []
        for verso in ('entrata', 'uscita'):
            tipi_raw = self._get_json('GET', f'/vocecassa/tipi_{verso}', params=params)
            if not isinstance(tipi_raw, list):
                raise ToolBilancioResponseError(f'Tipi di {verso}: formato della risposta inatteso')
            try:
                tipi.extend(TipoVoce.from_payload(t) for t in tipi_raw)
            except (KeyError, TypeError) as e:
                raise ToolBilancioResponseError(f'Tipi di {verso}: tipo non interpretabile ({e})') from e
        self.tipi_voce = tipi
        logger.info('Trovati %d tipi di entrata/uscita', len(tipi))

    def is_anno_bloccato(self) -> bool:
        '''
        True se il servizio non permette modifiche all'anno di esercizio selezionato
        (stessa verifica che fa l'app web prima di abilitare l'inserimento di voci).
        '''
        payload = {**self._payload_accesso(), 'contoid': 0}
        risposta = self._get_json('POST', '/rendiconto/checkifnoteditable', json=payload)
        if not isinstance(risposta, bool):
            raise ToolBilancioResponseError('Verifica blocco anno: formato della risposta inatteso')
        return risposta

    def get_tipi_voce(self, verso: Optional[str] = None, scout: Optional[bool] = None) -> list[TipoVoce]:
        '''
        Tipi utilizzabili con l'incarico selezionato, come li propone l'app web: le voci del ministero
        e le voci scout del livello dell'incarico (gruppo, zona o regione).

        verso: 'entrata', 'uscita' o None per entrambi.
        scout: True solo voci scout, False solo voci del ministero, None entrambe.
        '''
        if verso not in (None, 'entrata', 'uscita'):
            raise ValueError("verso deve essere 'entrata', 'uscita' o None")
        livello = self._accesso().livello_tipi
        if self.tipi_voce is None:
            self.load_tipi_voce()

        def filtro(tipo: TipoVoce) -> bool:
            if not tipo.utilizzabile:
                return False
            if verso is not None and tipo.verso != verso:
                return False
            if tipo.is_ministero:
                return scout is not True
            return scout is not False and tipo.gruppo_zona == livello

        return [t for t in self.tipi_voce if filtro(t)]

    def get_conti_by_params(
        self,
        id: Optional[int] = None,
        label: Optional[str] = None,
        tipoconto: Union[None, str, int] = None,
        codice_unita: Optional[str] = None,
    ) -> tuple[int, list[ContoCassa]]:
        def filtro(conto: ContoCassa):
            if id is not None and id != conto.id:
                return False
            if label is not None and label != conto.label:
                return False
            if codice_unita is not None and codice_unita != conto.codiceUnita:
                return False
            if isinstance(tipoconto, int) and tipoconto != conto.idtipoconto:
                return False
            if isinstance(tipoconto, str) and tipoconto not in (conto.tipoconto_str, conto.tipoconto):
                return False
            return True

        conti_selezionati = list(filter(filtro, self.conti))
        return len(conti_selezionati), conti_selezionati

    def get_categorie_by_params(
        self,
        id: Optional[int] = None,
        label: Optional[str] = None,
    ) -> Optional[Categoria]:
        def filtro(conto: Categoria):
            if id is not None and id != conto.id:
                return False
            if label is not None and label != conto.label:
                return False
            return True

        return next(filter(filtro, self.categorie), None)

    def list_voci(
        self,
        conto: Union[None, int, ContoCassa] = None,
        data_da: Union[None, datetime.date, datetime.datetime] = None,
        data_a: Union[None, datetime.date, datetime.datetime] = None,
        categoria: Union[None, int, Categoria] = None,
        tipo: Optional[str] = None,
        includi_saldi_calcolati: bool = False,
    ) -> list[VoceBilancio]:
        '''
        Voci di prima nota dell'anno di esercizio e dell'incarico selezionati, ordinate per data.

        Filtri facoltativi: conto (id o oggetto), intervallo di date di operazione (estremi inclusi,
        confrontati come date in ora italiana), categoria (id o oggetto), tipo ('entrata' o 'uscita').
        Le righe "Saldo Iniziale Calcolato" (id 0, generate dal servizio) sono escluse, a meno di
        includi_saldi_calcolati=True.
        Il servizio filtra solo per conto: gli altri filtri sono applicati sul risultato.
        '''
        if tipo not in (None, 'entrata', 'uscita'):
            raise ValueError("tipo deve essere 'entrata', 'uscita' o None")
        contoid = conto.id if isinstance(conto, ContoCassa) else (conto or 0)
        categoriaid = categoria.id if isinstance(categoria, Categoria) else categoria
        if isinstance(data_da, datetime.datetime):
            data_da = data_da.astimezone(ROME).date() if data_da.tzinfo else data_da.date()
        if isinstance(data_a, datetime.datetime):
            data_a = data_a.astimezone(ROME).date() if data_a.tzinfo else data_a.date()

        payload = {**self._payload_accesso(), 'contoid': contoid}
        voci_raw = self._get_json('POST', '/vocecassa/listbyparams', json=payload)
        if not isinstance(voci_raw, list):
            raise ToolBilancioResponseError('Elenco voci: formato della risposta inatteso')

        voci = []
        for raw in voci_raw:
            try:
                voci.append(VoceBilancio.from_payload(raw, self.conti, self.categorie))
            except (KeyError, TypeError, ValueError) as e:
                raise ToolBilancioResponseError(
                    f'Elenco voci: voce non interpretabile ({type(e).__name__}: {e})') from e

        def filtro(voce: VoceBilancio) -> bool:
            if voce.is_saldo_calcolato and not includi_saldi_calcolati:
                return False
            giorno = voce.data_operazione.astimezone(ROME).date() if voce.data_operazione else None
            if data_da is not None and (giorno is None or giorno < data_da):
                return False
            if data_a is not None and (giorno is None or giorno > data_a):
                return False
            if categoriaid is not None and (voce.categoria is None or voce.categoria.id != categoriaid):
                return False
            if tipo == 'entrata' and not voce.is_entrata:
                return False
            if tipo == 'uscita' and not voce.is_uscita:
                return False
            return True

        minimo = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
        risultato = sorted(filter(filtro, voci), key=lambda v: (v.data_operazione or minimo, v.id or 0))
        logger.info('Trovate %d voci (%d prima dei filtri)', len(risultato), len(voci))
        return risultato

    def valida_voce(self, voce: VoceBilancio) -> TipoVoce:
        '''
        Controlla una nuova voce prima dell'invio, con le regole dell'app web e qualche verifica
        in più; solleva ValueError con un messaggio comprensibile. Ritorna il tipo della voce.
        '''
        if voce.id is not None:
            raise ValueError('La voce ha già un id: post_voce serve solo per inserire voci nuove')
        return self._valida_dati_voce(voce)

    def _valida_scrittura(self) -> AnnoEsercizio:
        '''Incarico e anno selezionati permettono di scrivere? Ritorna l'anno selezionato'''
        accesso = self._accesso()
        anno = self.anno_esercizio_active
        if anno is None:
            raise ToolBilancioNoAnnoError('Nessun anno di esercizio selezionato')
        if accesso.sola_lettura:
            raise ValueError(f"L'incarico \"{accesso.descrizione}\" è in sola lettura")
        if not anno.modificabile:
            raise ValueError(f"L'anno di esercizio {anno.longlabel} non è più modificabile")
        return anno

    def _valida_dati_voce(self, voce: VoceBilancio, tipo_attuale: Optional[TipoVoce] = None) -> TipoVoce:
        '''
        Controlli comuni a inserimento e modifica. `tipo_attuale` è il tipo che la voce già ha:
        nella modifica è accettato anche se oggi non sarebbe più selezionabile, come nell'app web.
        '''
        anno = self._valida_scrittura()
        if voce.conto is None:
            raise ValueError('La voce deve avere un conto attivo')
        if voce.conto.id not in {c.id for c in self.conti}:
            raise ValueError(f'Il conto "{voce.conto.label}" non è tra i conti attivi di incarico e anno selezionati')
        if voce.categoria is not None and voce.categoria.id not in {c.id for c in self.categorie}:
            raise ValueError(f'La categoria "{voce.categoria.label}" non è tra quelle disponibili')
        if not (voce.descrizione or '').strip():
            raise ValueError('Manca la descrizione')

        entrata = voce.dati_entrata if voce.dati_entrata and voce.dati_entrata.importo else None
        uscita = voce.dati_uscita if voce.dati_uscita and voce.dati_uscita.importo else None
        if (entrata is None) == (uscita is None):
            raise ValueError("La voce deve essere un'entrata oppure un'uscita, con importo diverso da 0")
        verso, dettagli = ('entrata', entrata) if entrata else ('uscita', uscita)
        if dettagli.importo < 0:
            raise ValueError("L'importo deve essere positivo: il verso dice se è un'entrata o un'uscita")

        if tipo_attuale is not None and tipo_attuale.id == dettagli.idtipo and tipo_attuale.verso == verso:
            tipo = tipo_attuale
        else:
            tipo = next((t for t in self.get_tipi_voce(verso) if t.id == dettagli.idtipo), None)
            if tipo is None:
                raise ValueError(
                    f'Il tipo {dettagli.idtipo} non è un tipo di {verso} valido per incarico e anno selezionati')
            # Come l'app web: dall'anno 2024-25 la C.2 si registra nelle raccolte fondi occasionali
            if tipo.codice == 'C.2' and anno.end.year >= 2025:
                raise ValueError("La tipologia C.2 non è selezionabile: usare la sezione "
                                 "'Raccolte fondi occasionali' dell'app web")

        if voce.data_operazione is None:
            raise ValueError('Manca la data operazione')
        data = voce.data_operazione
        if data.tzinfo is None:
            data = ROME.localize(data)
        if not anno.start <= data <= anno.end:
            raise ValueError(f'La data {data:%d/%m/%Y} è fuori dall\'anno di esercizio {anno.longlabel}')
        if self.is_anno_bloccato():
            raise ValueError(f"L'anno di esercizio {anno.longlabel} è bloccato sul servizio")
        return tipo

    def post_voce(self, vocebilancio: VoceBilancio, debug: bool = False, valida: bool = True):
        '''
        Inserisce una nuova voce. Con valida=True (predefinito) la voce viene prima controllata con
        valida_voce() e la descrizione del tipo viene compilata come fa l'app web.
        '''
        conto = vocebilancio.conto
        if conto is None:
            raise ValueError('La voce deve avere un conto')
        tipo = self.valida_voce(vocebilancio) if valida else None

        payload = {
            'vocecassa': vocebilancio.payload_for_post(),
            'req': {
                **self._payload_accesso(),
                'contoid': conto.id,
            },
        }
        if tipo is not None:
            prefisso = 'e' if tipo.verso == 'entrata' else 'u'
            payload['vocecassa'][f'{prefisso}_descrizionetipo'] = (
                payload['vocecassa'].get(f'{prefisso}_descrizionetipo') or tipo.label)

        log_payload = logger.info if debug else logger.debug
        log_payload('Invio payload: %s', json.dumps(payload))

        response = self._request('POST', '/vocecassa/save', json=payload)
        self._check_status(response, 'Salvataggio voce')
        log_payload('Ricevuto payload: %s', response.text)
        voce_raw = self._json_o_rifiuto(response, 'Salvataggio voce')

        try:
            inserted_voce = VoceBilancio.from_payload(voce_raw, self.conti, self.categorie)
        except Exception as e:
            logger.warning('POST di voce potrebbe essere fallito, parsing non riuscito: %s', response.text)
            raise ToolBilancioResponseError('Parsing risposta fallito') from e

        return inserted_voce

    def _voce_grezza(self, voceid: int, conto: Union[None, int, ContoCassa] = None) -> dict:
        '''Voce come la restituisce listbyparams (è ciò che l'app web rimanda quando la modifica)'''
        contoid = conto.id if isinstance(conto, ContoCassa) else (conto or 0)
        payload = {**self._payload_accesso(), 'contoid': contoid}
        voci_raw = self._get_json('POST', '/vocecassa/listbyparams', json=payload)
        if not isinstance(voci_raw, list):
            raise ToolBilancioResponseError('Elenco voci: formato della risposta inatteso')
        for raw in voci_raw:
            if isinstance(raw, dict) and raw.get('id') == voceid and voceid:
                return raw
        raise ValueError(f'La voce {voceid} non è tra le voci di incarico e anno selezionati')

    def get_voce(self, voceid: int, conto: Union[None, int, ContoCassa] = None) -> VoceBilancio:
        '''
        Una voce dell'incarico e dell'anno selezionati, cercata per id. Indicare il conto, se noto,
        rende la richiesta più leggera. Solleva ValueError se la voce non c'è.
        '''
        raw = self._voce_grezza(voceid, conto)
        try:
            return VoceBilancio.from_payload(raw, self.conti, self.categorie)
        except (KeyError, TypeError, ValueError) as e:
            raise ToolBilancioResponseError(f'Voce {voceid} non interpretabile ({type(e).__name__})') from e

    @staticmethod
    def _valida_voce_esistente(voce: VoceBilancio, operazione: str):
        if voce.is_saldo_calcolato or voce.is_saldoiniziale or voce.is_saldoiniziale_manuale:
            raise ValueError(f"La voce {voce.id} è un saldo iniziale: la {operazione} si fa dall'app web")
        if voce.consolidata:
            raise ValueError(f'La voce {voce.id} è consolidata e non si può più cambiare')

    def valida_eliminazione(self, voce: VoceBilancio):
        '''Controlli prima di eliminare una voce (letta con get_voce); solleva ValueError'''
        anno = self._valida_scrittura()
        self._valida_voce_esistente(voce, 'eliminazione')
        if self.is_anno_bloccato():
            raise ValueError(f"L'anno di esercizio {anno.longlabel} è bloccato sul servizio")

    def update_voce(
        self,
        voceid: int,
        *,
        conto_attuale: Union[None, int, ContoCassa] = None,
        descrizione: Optional[str] = None,
        data_operazione: Union[None, datetime.date, datetime.datetime] = None,
        importo: Optional[float] = None,
        verso: Optional[str] = None,
        idtipo: Optional[int] = None,
        conto: Union[None, int, ContoCassa] = None,
        categoria: Any = INVARIATO,
        note: Any = INVARIATO,
        debug: bool = False,
    ) -> VoceBilancio:
        '''
        Modifica una voce esistente come fa l'app web: rilegge la voce dal servizio, cambia solo
        i campi indicati e la rimanda a /vocecassa/save con il suo id. Ritorna la voce salvata.

        conto_attuale: conto in cui si trova ora la voce (facoltativo, rende la ricerca più leggera).
        importo: in euro, positivo; verso: 'entrata' o 'uscita'. Cambiando verso vanno indicati
        anche importo e tipo, perché l'app web li azzera.
        conto: nuovo conto. categoria: id, Categoria o None per toglierla. note: testo o None.
        I campi non indicati restano invariati. Prima dell'invio la voce viene controllata con le
        stesse regole dell'inserimento.
        '''
        if verso not in (None, 'entrata', 'uscita'):
            raise ValueError("verso deve essere 'entrata', 'uscita' o None")
        raw = self._voce_grezza(voceid, conto_attuale)
        attuale = VoceBilancio.from_payload(raw, self.conti, self.categorie)
        self._valida_voce_esistente(attuale, 'modifica')

        verso_attuale = 'entrata' if raw.get('e_idtipo') else 'uscita'
        p_attuale = 'e' if verso_attuale == 'entrata' else 'u'
        nuovo_verso = verso or verso_attuale
        p = 'e' if nuovo_verso == 'entrata' else 'u'
        voce = dict(raw)

        if descrizione is not None:
            voce['descrizione'] = descrizione.strip()
        if data_operazione is not None:
            if isinstance(data_operazione, datetime.datetime):
                data_operazione = (data_operazione.astimezone(ROME).date() if data_operazione.tzinfo
                                   else data_operazione.date())
            voce['data_operazione'] = ROME.localize(datetime.datetime(
                data_operazione.year, data_operazione.month, data_operazione.day)).isoformat()

        if nuovo_verso != verso_attuale:
            if importo is None or idtipo is None:
                raise ValueError(f"Per trasformare la voce in {nuovo_verso} servono anche importo e tipo")
            for chiave in ('importo', 'idtipo', 'codicetipo', 'descrizionetipo'):
                voce[f'{p_attuale}_{chiave}'] = None
            voce['tipoEntrataMinisteroId' if p_attuale == 'e' else 'tipoUscitaMinisteroId'] = None
        if importo is not None:
            voce[f'{p}_importo'] = round(float(importo), 2)
        tipo_cambiato = idtipo is not None and (idtipo != raw.get(f'{p}_idtipo') or nuovo_verso != verso_attuale)
        if idtipo is not None:
            voce[f'{p}_idtipo'] = idtipo

        if conto is not None:
            contoid = conto.id if isinstance(conto, ContoCassa) else conto
            nuovo_conto = next((c for c in self.conti if c.id == contoid), None)
            if nuovo_conto is None:
                raise ValueError(f'Il conto {contoid} non è tra i conti attivi di incarico e anno selezionati')
            voce['idconto'] = nuovo_conto.id
            voce['conto'] = nuovo_conto.label
        if categoria is not INVARIATO:
            categoriaid = categoria.id if isinstance(categoria, Categoria) else categoria
            nuova_categoria = None
            if categoriaid is not None:
                nuova_categoria = next((c for c in self.categorie if c.id == categoriaid), None)
                if nuova_categoria is None:
                    raise ValueError(f'La categoria {categoriaid} non è tra quelle disponibili')
            voce['idcategoria'] = categoriaid
            if 'categoria' in voce:
                voce['categoria'] = nuova_categoria.label if nuova_categoria else None
        if note is not INVARIATO:
            voce['note'] = note

        try:
            modificata = VoceBilancio.from_payload(voce, self.conti, self.categorie)
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f'Dati della voce non validi ({type(e).__name__})') from e
        dettagli_attuali = DettagliVoce.from_voce_payload(p_attuale, raw)
        tipo_attuale = None
        if dettagli_attuali is not None and dettagli_attuali.idtipo:
            tipo_attuale = next((t for t in self.tipi_voce or [] if t.id == dettagli_attuali.idtipo), None) or TipoVoce(
                id=dettagli_attuali.idtipo, label=dettagli_attuali.descrizionetipo or '',
                verso=verso_attuale, codice=dettagli_attuali.codicetipo)
        tipo = self._valida_dati_voce(modificata, tipo_attuale=None if tipo_cambiato else tipo_attuale)
        if tipo_cambiato:
            # Come l'app web aggiorna la descrizione del tipo; il codice e la voce del ministero
            # li ricalcola il servizio (nell'inserimento non vengono inviati)
            voce[f'{p}_descrizionetipo'] = tipo.label
            voce[f'{p}_codicetipo'] = tipo.codice
            voce['tipoEntrataMinisteroId' if p == 'e' else 'tipoUscitaMinisteroId'] = None

        payload = {
            'req': {**self._payload_accesso(), 'contoid': voce['idconto']},
            'vocecassa': voce,
        }
        log_payload = logger.info if debug else logger.debug
        log_payload('Invio payload: %s', json.dumps(payload))

        response = self._request('POST', '/vocecassa/save', json=payload)
        self._check_status(response, f'Modifica voce {voceid}')
        log_payload('Ricevuto payload: %s', response.text)
        voce_raw = self._json_o_rifiuto(response, f'Modifica voce {voceid}')
        try:
            salvata = VoceBilancio.from_payload(voce_raw, self.conti, self.categorie)
        except Exception as e:
            logger.warning('Modifica di %s potrebbe essere fallita, parsing non riuscito: %s', voceid, response.text)
            raise ToolBilancioResponseError('Parsing risposta fallito') from e
        if salvata.id != voceid:
            logger.warning('Modifica di %s: il servizio ha risposto con la voce %s', voceid, salvata.id)
            raise ToolBilancioResponseError(f'Modifica voce {voceid}: il servizio ha risposto con la voce {salvata.id}')
        return salvata

    def delete_voce(self, voceid: int, debug: bool = False, contoid: Optional[int] = None):
        '''
        Elimina una voce. `contoid` è il conto della voce: l'app web lo invia sempre, è facoltativo
        per compatibilità. Se il servizio rifiuta l'eliminazione solleva ToolBilancioRifiutoError.
        '''
        payload = {
            'req': {
                **self._payload_accesso(),
                **({'contoid': contoid} if contoid is not None else {}),
            },
            'voceCassaToDeleteId': voceid,
        }

        log_payload = logger.info if debug else logger.debug
        log_payload('Invio payload: %s', json.dumps(payload))

        response = self._request('POST', '/vocecassa/delete', json=payload)
        self._check_status(response, f'Eliminazione voce {voceid}')
        log_payload('Ricevuto payload: %s', response.text)
        # In caso di successo il servizio risponde con l'id della voce eliminata
        try:
            data = response.json()
        except ValueError:
            data = response.text
        if str(data).strip() == str(voceid):
            return
        if isinstance(data, str):
            messaggio = data.strip()[:300] or 'nessun messaggio'
            raise ToolBilancioRifiutoError(f'Eliminazione voce {voceid} rifiutata dal servizio: {messaggio}')
        logger.warning('POST per eliminazione di %s potrebbe essere fallito: %s', voceid, response.text)
        raise ToolBilancioResponseError('Risposta delete voce non gestita')

    def request(self, method: str, url_end: str, *args, **kwargs) -> requests.Response:
        '''Richiesta generica verso l'API; non controlla lo status della risposta.'''
        return self._request(method, url_end, *args, **kwargs)

    # Helper HTTP

    def _request(self, method: str, path: str, *args, **kwargs) -> requests.Response:
        '''Esegue una richiesta con timeout; gli errori di rete diventano ToolBilancioHttpError.'''
        kwargs.setdefault('timeout', self.timeout)
        try:
            return self.session.request(method, f'{API_BASE_URL}{path}', *args, **kwargs)
        except requests.exceptions.RequestException as e:
            raise ToolBilancioHttpError(f'Errore di rete in {method} {path}: {type(e).__name__}') from e

    @staticmethod
    def _check_status(response: requests.Response, operazione: str):
        if response.status_code != 200:
            raise ToolBilancioHttpError(f'{operazione}: HTTP {response.status_code}')

    @staticmethod
    def _json(response: requests.Response, operazione: str):
        try:
            return response.json()
        except ValueError as e:
            raise ToolBilancioResponseError(f'{operazione}: risposta non in formato JSON') from e

    @staticmethod
    def _json_o_rifiuto(response: requests.Response, operazione: str):
        '''
        Per le operazioni di scrittura il servizio risponde 200 anche quando rifiuta l'operazione,
        con un messaggio testuale al posto dell'oggetto JSON (l'app web lo mostra come errore).
        '''
        try:
            data = response.json()
        except ValueError:
            data = response.text
        if isinstance(data, str):
            messaggio = data.strip()[:300] or 'nessun messaggio'
            raise ToolBilancioRifiutoError(f'{operazione} rifiutato dal servizio: {messaggio}')
        if not isinstance(data, dict):
            raise ToolBilancioResponseError(f'{operazione}: formato della risposta inatteso')
        return data

    def _get_json(self, method: str, path: str, **kwargs):
        '''Richiesta che deve rispondere 200 con JSON; ritorna il JSON decodificato.'''
        response = self._request(method, path, **kwargs)
        self._check_status(response, f'{method} {path}')
        return self._json(response, f'{method} {path}')
