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
from .types import Giroconto
from .types import TipoVoce
from .types import Unita

from .utils import ROME
from .utils import parse_nullable_isoformat_datetime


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

    def _incarico_grezzo(self) -> dict:
        '''Dati dell'incarico selezionato come li ha restituiti il login'''
        accesso = self._accesso()
        indice = next((i for i, a in enumerate(self.accessi_incarichi) if a is accesso), None)
        incarichi = (self.user_info or {}).get('incarichiSocio') or []
        if indice is None or indice >= len(incarichi) or not isinstance(incarichi[indice], dict):
            return {}
        return incarichi[indice]

    def get_unita(self) -> list[Unita]:
        '''
        Unità a cui si possono assegnare le voci con l'incarico selezionato, come le propone
        l'app web: solo negli incarichi di gruppo, per capo gruppo e tesoriere di gruppo
        (altrimenti la lista è vuota). Il gruppo stesso compare come unità di branca "G".
        Dipendono anche dall'anno di esercizio selezionato (storico delle unità).
        '''
        if not self._accesso().assegna_unita:
            return []
        unita = [Unita.from_payload(r) for r in self._unita_grezze() if isinstance(r, dict)]
        return sorted((u for u in unita if u is not None), key=lambda u: u.label)

    def _unita_grezze(self) -> list:
        '''
        Come l'app web: le unità dell'anno di esercizio selezionato da dati.storicoUnita (anno =
        anno solare di fine dell'esercizio), se ci sono, altrimenti dati.unita
        '''
        dati = self._incarico_grezzo().get('dati') or {}
        anno = self.anno_esercizio_active
        storico = dati.get('storicoUnita') or []
        if anno is not None and isinstance(storico, list):
            dell_anno = [u for u in storico if isinstance(u, dict) and str(u.get('anno')) == str(anno.end.year)]
            if dell_anno:
                return dell_anno
        return dati.get('unita') or []

    def _valida_assegna_unita(self):
        accesso = self._accesso()
        if not accesso.assegna_unita:
            raise ValueError(f"Con l'incarico \"{accesso.descrizione}\" le voci non si assegnano a un'unità")

    def _trova_unita(self, unita: Union[str, Unita]) -> Unita:
        '''Unità indicata per codice (es. "L1") tra quelle dell'incarico; ValueError se non c'è'''
        self._valida_assegna_unita()
        codice = (unita.codice if isinstance(unita, Unita) else str(unita)).strip().upper()
        disponibili = self.get_unita()
        trovata = next((u for u in disponibili if u.codice.upper() == codice), None)
        if trovata is None:
            elenco = ', '.join(u.codice for u in disponibili) or 'nessuna'
            raise ValueError(f'L\'unità "{codice}" non è tra quelle del gruppo (disponibili: {elenco})')
        return trovata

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
        anno: Union[None, int, AnnoEsercizio] = None,
        unita: Union[None, str, Unita] = None,
        senza_unita: bool = False,
    ) -> list[VoceBilancio]:
        '''
        Voci di prima nota dell'anno di esercizio e dell'incarico selezionati, ordinate per data.

        Filtri facoltativi: conto (id o oggetto), intervallo di date di operazione (estremi inclusi,
        confrontati come date in ora italiana), categoria (id o oggetto), tipo ('entrata' o 'uscita').
        Le righe "Saldo Iniziale Calcolato" (id 0, generate dal servizio) sono escluse, a meno di
        includi_saldi_calcolati=True. Come nella prima nota dell'app web, sono compresi i movimenti
        delle raccolte fondi occasionali (VoceBilancio.is_movimento_raccolta_fondi): senza, il
        servizio calcola anche i saldi iniziali senza le raccolte fondi degli anni precedenti.
        Il servizio filtra solo per conto: gli altri filtri sono applicati sul risultato.
        anno: per leggere le voci di un altro anno di esercizio dello stesso incarico senza
        cambiare quello selezionato (i conti non più attivi restano senza oggetto conto, e i tipi
        sono quelli di quell'anno: confrontarli per codice e nome, non per id).
        unita: solo le voci assegnate all'unità con questo codice (es. "L1"); senza_unita=True:
        solo le voci non assegnate a nessuna unità.
        '''
        if tipo not in (None, 'entrata', 'uscita'):
            raise ValueError("tipo deve essere 'entrata', 'uscita' o None")
        if unita is not None and senza_unita:
            raise ValueError('Indicare unita oppure senza_unita, non entrambi')
        codice_unita = (unita.codice if isinstance(unita, Unita) else str(unita)).strip().upper() \
            if unita is not None else None
        contoid = conto.id if isinstance(conto, ContoCassa) else (conto or 0)
        categoriaid = categoria.id if isinstance(categoria, Categoria) else categoria
        if isinstance(data_da, datetime.datetime):
            data_da = data_da.astimezone(ROME).date() if data_da.tzinfo else data_da.date()
        if isinstance(data_a, datetime.datetime):
            data_a = data_a.astimezone(ROME).date() if data_a.tzinfo else data_a.date()

        payload = {**self._payload_accesso(), 'contoid': contoid, 'loadMovimentiGroupedRF': True}
        if anno is not None:
            anno_obj = anno if isinstance(anno, AnnoEsercizio) else next(
                (a for a in self.anni_esercizio or [] if a.id == anno), None)
            if anno_obj is None:
                raise ValueError(f'Anno di esercizio {anno} inesistente')
            payload.update(anno_obj.to_payload())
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
            if codice_unita is not None and (voce.unita_codice or '').strip().upper() != codice_unita:
                return False
            if senza_unita and voce.unita_codice:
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
        tipo = self._valida_dati_voce(voce)
        if voce.unita_codice:
            self._trova_unita(voce.unita_codice)
        return tipo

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
        valida_voce() e la descrizione del tipo viene compilata come fa l'app web. Per assegnarla
        a un'unità basta indicare voce.unita_codice (vedi get_unita()): il nome lo aggiunge il client.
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
            # Come l'app web: con l'unità si invia il suo nome, senza unità entrambi i campi vuoti
            unita = self._trova_unita(vocebilancio.unita_codice) if vocebilancio.unita_codice else None
            payload['vocecassa']['unita_codice'] = unita.codice if unita else None
            payload['vocecassa']['unita_nome'] = unita.nome if unita else None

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
            if isinstance(raw, dict) and raw.get('id') == voceid and voceid and not (
                    raw.get('is_raccolta_fondi') or raw.get('is_movimento_rf') or raw.get('idRaccoltaFondi')):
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

    def _valida_voce_esistente(self, voce: VoceBilancio, operazione: str):
        if voce.is_saldo_calcolato or voce.is_saldoiniziale or voce.is_saldoiniziale_manuale:
            raise ValueError(f"La voce {voce.id} è un saldo iniziale: la {operazione} si fa dall'app web")
        if voce.consolidata:
            raise ValueError(f'La voce {voce.id} è consolidata e non si può più cambiare')
        if voce.is_movimento_raccolta_fondi:
            raise ValueError(f'La voce {voce.id} è un movimento di una raccolta fondi: la {operazione} si fa '
                             "dalla sezione Raccolte fondi dell'app web")
        giroconto = next((g for g in self.list_giroconti() if voce.id in (g.da_voce_id, g.a_voce_id)), None)
        if giroconto is not None:
            raise ValueError(f'La voce {voce.id} fa parte del giroconto {giroconto.id}: per la {operazione} '
                             'agire sul giroconto, non sulla singola voce')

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
        unita: Any = INVARIATO,
        solo_verifica: bool = False,
        debug: bool = False,
    ) -> VoceBilancio:
        '''
        Modifica una voce esistente come fa l'app web: rilegge la voce dal servizio, cambia solo
        i campi indicati e la rimanda a /vocecassa/save con il suo id. Ritorna la voce salvata.

        conto_attuale: conto in cui si trova ora la voce (facoltativo, rende la ricerca più leggera).
        importo: in euro, positivo; verso: 'entrata' o 'uscita'. Cambiando verso vanno indicati
        anche importo e tipo, perché l'app web li azzera.
        conto: nuovo conto. categoria: id, Categoria o None per toglierla. note: testo o None.
        unita: codice dell'unità (es. "L1", vedi get_unita()), Unita o None per toglierla.
        I campi non indicati restano invariati. Prima dell'invio la voce viene controllata con le
        stesse regole dell'inserimento. Con solo_verifica=True non invia nulla e ritorna la voce
        come sarebbe dopo la modifica.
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
        unita_cambiata = False
        if unita is not INVARIATO:
            if unita is None or (isinstance(unita, str) and not unita.strip()):
                if raw.get('unita_codice'):
                    self._valida_assegna_unita()
                nuova_unita = None
            else:
                nuova_unita = self._trova_unita(unita)
            unita_cambiata = (nuova_unita.codice if nuova_unita else None) != (raw.get('unita_codice') or None)
            voce['unita_codice'] = nuova_unita.codice if nuova_unita else None
            voce['unita_nome'] = nuova_unita.nome if nuova_unita else None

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
        if solo_verifica:
            verificata = VoceBilancio.from_payload(voce, self.conti, self.categorie)
            if unita_cambiata:
                verificata.unita_full_name = None  # lo ricalcola il servizio
            return verificata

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

    # Scritture di categorie, conti e giroconti

    def _scrivi(self, path: str, payload: dict, operazione: str, debug: bool = False, id_atteso=None):
        '''
        POST di scrittura con le convenzioni dell'app web: 200 sempre, e in caso di rifiuto un
        messaggio testuale al posto dei dati. Se `id_atteso` è indicato, una risposta uguale a
        quell'id (come per le eliminazioni) è un successo. Ritorna i dati della risposta.
        '''
        log_payload = logger.info if debug else logger.debug
        log_payload('Invio payload: %s', json.dumps(payload))
        response = self._request('POST', path, json=payload)
        self._check_status(response, operazione)
        log_payload('Ricevuto payload: %s', response.text)
        try:
            data = response.json()
        except ValueError:
            data = response.text
        if id_atteso is not None and str(data).strip() == str(id_atteso):
            return data
        if isinstance(data, str):
            messaggio = data.strip()[:300] or 'nessun messaggio'
            raise ToolBilancioRifiutoError(f'{operazione} rifiutato dal servizio: {messaggio}')
        return data

    def _payload_scrittura(self, **extra) -> dict:
        return {**self._payload_accesso(), 'contoid': 0, **extra}

    def _valida_incarico_scrivibile(self):
        accesso = self._accesso()
        if accesso.sola_lettura:
            raise ValueError(f"L'incarico \"{accesso.descrizione}\" è in sola lettura")

    # --- Categorie

    def save_categoria(self, nome: str, categoria: Union[None, int, Categoria] = None,
                       debug: bool = False) -> Categoria:
        '''
        Crea una categoria, oppure rinomina quella indicata (id o oggetto). Il nome non può
        ripetersi (senza distinguere maiuscole e minuscole). Ritorna la categoria salvata.
        '''
        self._valida_incarico_scrivibile()
        nome = (nome or '').strip()
        if not nome:
            raise ValueError('Il nome della categoria è obbligatorio')
        if len(nome) > 100:
            raise ValueError('Il nome della categoria è troppo lungo (massimo 100 caratteri)')
        categorie_raw = self._get_json('POST', '/vocecassa/categorie', json=self._payload_accesso())
        if not isinstance(categorie_raw, list):
            raise ToolBilancioResponseError('Categorie: formato della risposta inatteso')
        categoriaid = categoria.id if isinstance(categoria, Categoria) else categoria
        if any(c.get('label', '').strip().lower() == nome.lower() and c.get('value') != categoriaid
               for c in categorie_raw):
            raise ValueError(f'Esiste già una categoria "{nome}"')
        if categoriaid is None:
            dati = {'label': nome}
        else:
            esistente = next((c for c in categorie_raw if c.get('value') == categoriaid), None)
            if esistente is None:
                raise ValueError(f'La categoria {categoriaid} non esiste')
            dati = {**esistente, 'label': nome}

        operazione = 'Salvataggio categoria'
        self._scrivi('/vocecassa/saveCategoria', {'req': self._payload_scrittura(), 'categoria': dati},
                     operazione, debug)
        self.load_categorie()
        salvata = next((c for c in self.categorie if c.label == nome), None)
        if salvata is None:
            raise ToolBilancioResponseError(f'{operazione}: la categoria "{nome}" non risulta salvata')
        return salvata

    def delete_categoria(self, categoria: Union[int, Categoria], debug: bool = False):
        '''Elimina una categoria (id o oggetto). Le voci che la usano restano, senza categoria.'''
        self._valida_incarico_scrivibile()
        categoriaid = categoria.id if isinstance(categoria, Categoria) else categoria
        if categoriaid not in {c.id for c in self.categorie}:
            raise ValueError(f'La categoria {categoriaid} non è tra quelle disponibili')
        operazione = f'Eliminazione categoria {categoriaid}'
        self._scrivi('/vocecassa/deleteCategoria',
                     {'req': self._payload_scrittura(), 'categoriaToDeleteId': categoriaid},
                     operazione, debug, id_atteso=categoriaid)
        self.load_categorie()
        if categoriaid in {c.id for c in self.categorie}:
            raise ToolBilancioResponseError(f'{operazione}: la categoria risulta ancora presente')

    # --- Conti

    def _conti_grezzi(self) -> list[dict]:
        '''Tutti i conti dell'incarico, anche chiusi, esclusi i conti "dummy" che l'app nasconde'''
        payload = {**self._payload_accesso(), 'loadAllByZona': False, 'contoid': 0}
        conti_raw = self._get_json('POST', '/conto/listbyparams', json=payload)
        if not isinstance(conti_raw, list):
            raise ToolBilancioResponseError('Elenco conti: formato della risposta inatteso')
        return [c for c in conti_raw if isinstance(c, dict) and not c.get('isdummy')]

    def list_conti_tutti(self) -> list[ContoCassa]:
        '''Tutti i conti dell'incarico, anche quelli chiusi (client.conti contiene solo gli attivi)'''
        if self.tipi_conto is None:
            self.load_tipi_conto()
        try:
            return [ContoCassa.from_payload(c, self.tipi_conto) for c in self._conti_grezzi()]
        except (KeyError, TypeError, ValueError) as e:
            raise ToolBilancioResponseError(f'Elenco conti: conto non interpretabile ({type(e).__name__})') from e

    def _limite_conti(self) -> Optional[int]:
        '''Numero massimo di conti aperti, come lo controlla l'app web (None se nessun limite)'''
        accesso = self._accesso()
        if accesso.accessoTipo in (1, 2):
            return 16
        if accesso.accessoTipo in (3, 4):
            unita = (self._incarico_grezzo().get('dati') or {}).get('unita') or []
            return 4 * len(unita) if unita else None
        return None

    @staticmethod
    def _data_conto(giorno: Optional[datetime.date]) -> Optional[str]:
        '''Data nel formato che invia l'app web per conti e giroconti (mezzanotte UTC)'''
        if giorno is None:
            return None
        if isinstance(giorno, datetime.datetime):
            giorno = giorno.astimezone(ROME).date() if giorno.tzinfo else giorno.date()
        return f'{giorno.isoformat()}T00:00:00.000Z'

    def save_conto(
        self,
        nome: Optional[str] = None,
        *,
        conto: Union[None, int, ContoCassa] = None,
        descrizione: Optional[str] = None,
        idtipoconto: Optional[int] = None,
        data_inizio: Optional[datetime.date] = None,
        data_fine: Any = INVARIATO,
        debug: bool = False,
    ) -> ContoCassa:
        '''
        Crea un conto (nome, descrizione, idtipoconto e data_inizio obbligatori) oppure modifica
        quello indicato con `conto`, cambiando solo i campi passati. Per chiudere un conto si
        indica data_fine; data_fine=None lo riapre. I tipi sono in client.tipi_conto (es. 1 Cassa,
        2 Banca, 4 Altro Digitale). Ritorna il conto salvato.
        '''
        self._valida_incarico_scrivibile()
        if self.tipi_conto is None:
            self.load_tipi_conto()
        conti_raw = self._conti_grezzi()
        contoid = conto.id if isinstance(conto, ContoCassa) else conto

        if contoid is None:
            if not nome or not descrizione or idtipoconto is None or data_inizio is None:
                raise ValueError('Per un nuovo conto servono nome, descrizione, tipo e data di inizio attività')
            limite = self._limite_conti()
            aperti = [c for c in conti_raw if not c.get('nolongeractive')]
            if limite is not None and data_fine in (INVARIATO, None) and len(aperti) >= limite:
                raise ValueError(f'È stato raggiunto il numero massimo di conti aperti ({limite}): '
                                 'per aprirne uno nuovo bisogna chiuderne un altro')
            dati: dict = {'codiceUnita': None, 'nomeUnita': None, 'data_fine_attivita': None}
        else:
            esistente = next((c for c in conti_raw if c.get('value') == contoid), None)
            if esistente is None:
                raise ValueError(f'Il conto {contoid} non esiste')
            dati = dict(esistente)

        if nome is not None:
            nome = nome.strip()
            if not nome or len(nome) > 100:
                raise ValueError('Il nome del conto è obbligatorio (massimo 100 caratteri)')
            if any(c.get('label', '').strip().lower() == nome.lower() and c.get('value') != contoid
                   for c in conti_raw):
                raise ValueError(f'Esiste già un conto "{nome}"')
            dati['label'] = nome
        if descrizione is not None:
            descrizione = descrizione.strip()
            if not descrizione or len(descrizione) > 250:
                raise ValueError('La descrizione del conto è obbligatoria (massimo 250 caratteri)')
            dati['descrizione'] = descrizione
        if idtipoconto is not None:
            if idtipoconto not in self.tipi_conto:
                raise ValueError(f'Tipo di conto {idtipoconto} inesistente: tipi validi {self.tipi_conto}')
            dati['idtipoconto'] = idtipoconto
            dati['tipoconto'] = self.tipi_conto[idtipoconto]

        inizio = data_inizio
        if inizio is None and dati.get('data_inizio_attivita'):
            inizio = parse_nullable_isoformat_datetime(dati['data_inizio_attivita']).date()
        if data_inizio is not None:
            dati['data_inizio_attivita'] = self._data_conto(data_inizio)
        elif contoid is not None and dati.get('data_inizio_attivita'):
            # Come l'app web: la data viene sempre rimandata nel formato del modulo
            dati['data_inizio_attivita'] = self._data_conto(inizio)
        if data_fine is not INVARIATO:
            if data_fine is not None and inizio is not None and data_fine < inizio:
                raise ValueError("La data di fine attività non può precedere la data di inizio")
            dati['data_fine_attivita'] = self._data_conto(data_fine)
        elif dati.get('data_fine_attivita'):
            dati['data_fine_attivita'] = self._data_conto(
                parse_nullable_isoformat_datetime(dati['data_fine_attivita']).date())

        operazione = 'Salvataggio conto' if contoid is None else f'Modifica conto {contoid}'
        self._scrivi('/conto/save', {'req': self._payload_scrittura(), 'conto': dati}, operazione, debug)
        self.load_conti()
        salvati = self.list_conti_tutti()
        salvato = next((c for c in salvati if (c.id == contoid if contoid is not None else c.label == dati['label'])),
                       None)
        if salvato is None:
            raise ToolBilancioResponseError(f'{operazione}: il conto non risulta salvato')
        return salvato

    def delete_conto(self, conto: Union[int, ContoCassa], debug: bool = False):
        '''
        Elimina un conto senza voci né giroconti (altrimenti va chiuso, con save_conto e data_fine).
        '''
        self._valida_incarico_scrivibile()
        contoid = conto.id if isinstance(conto, ContoCassa) else conto
        if contoid not in {c.get('value') for c in self._conti_grezzi()}:
            raise ValueError(f'Il conto {contoid} non esiste')
        voci = self.list_voci(conto=contoid)
        if voci:
            raise ValueError(f'Il conto {contoid} ha {len(voci)} voci in questo anno: non si può eliminare, '
                             'si può chiudere indicando la data di fine attività')
        if any(contoid in (g.da_conto_id, g.a_conto_id) for g in self.list_giroconti()):
            raise ValueError(f'Il conto {contoid} ha dei giroconti in questo anno: non si può eliminare')
        operazione = f'Eliminazione conto {contoid}'
        self._scrivi('/conto/delete', {'req': self._payload_scrittura(), 'contoToDeleteId': contoid},
                     operazione, debug, id_atteso=contoid)
        self.load_conti()
        if contoid in {c.get('value') for c in self._conti_grezzi()}:
            raise ToolBilancioResponseError(f'{operazione}: il conto risulta ancora presente')

    # --- Giroconti

    def _giroconti_grezzi(self) -> list[dict]:
        payload = self._payload_scrittura(filterbydate=True)
        giroconti_raw = self._get_json('POST', '/conto/girocontibyparams', json=payload)
        if not isinstance(giroconti_raw, list):
            raise ToolBilancioResponseError('Elenco giroconti: formato della risposta inatteso')
        return giroconti_raw

    def list_giroconti(self) -> list[Giroconto]:
        '''Giroconti dell'incarico e dell'anno selezionati, ordinati per data'''
        try:
            giroconti = [Giroconto.from_payload(g) for g in self._giroconti_grezzi()]
        except (KeyError, TypeError, ValueError) as e:
            raise ToolBilancioResponseError(
                f'Elenco giroconti: giroconto non interpretabile ({type(e).__name__}: {e})') from e
        minimo = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
        return sorted(giroconti, key=lambda g: (g.data or minimo, g.id))

    def save_giroconto(
        self,
        da_conto: Union[None, int, ContoCassa] = None,
        a_conto: Union[None, int, ContoCassa] = None,
        importo: Optional[float] = None,
        data: Optional[datetime.date] = None,
        note: Any = INVARIATO,
        *,
        giroconto: Union[None, int, Giroconto] = None,
        solo_verifica: bool = False,
        debug: bool = False,
    ) -> Giroconto:
        '''
        Registra un giroconto tra due conti attivi (da_conto, a_conto, importo positivo e data
        dentro l'anno obbligatori), oppure modifica quello indicato con `giroconto`, cambiando
        solo i campi passati. Ritorna il giroconto salvato; con solo_verifica=True non invia nulla e
        ritorna il giroconto come sarebbe salvato.
        '''
        anno = self._valida_scrittura()
        girocontoid = giroconto.id if isinstance(giroconto, Giroconto) else giroconto
        if girocontoid is None:
            if da_conto is None or a_conto is None or importo is None or data is None:
                raise ValueError('Per un giroconto servono conto di partenza, conto di arrivo, importo e data')
            dati: dict = {'note': None}
        else:
            esistente = next((g for g in self._giroconti_grezzi() if g.get('girocontoId') == girocontoid), None)
            if esistente is None:
                raise ValueError(f'Il giroconto {girocontoid} non è tra quelli di incarico e anno selezionati')
            dati = dict(esistente)

        attivi = {c.id: c for c in self.conti}
        for chiave, valore in (('fromContoId', da_conto), ('toContoId', a_conto)):
            if valore is not None:
                dati[chiave] = valore.id if isinstance(valore, ContoCassa) else valore
            if dati.get(chiave) not in attivi:
                raise ValueError(f'Il conto {dati.get(chiave)} non è tra i conti attivi di incarico e anno selezionati')
        if dati['fromContoId'] == dati['toContoId']:
            raise ValueError('Il conto di partenza e quello di arrivo coincidono')
        dati['fromConto'] = attivi[dati['fromContoId']].label
        dati['toConto'] = attivi[dati['toContoId']].label
        if importo is not None:
            importo = round(float(importo), 2)
            if importo <= 0:
                raise ValueError("L'importo del giroconto deve essere maggiore di zero")
            dati['importo'] = importo
        if data is None:
            data = parse_nullable_isoformat_datetime(dati.get('dataEffettuazione'))
        if data is None:
            raise ValueError('Manca la data del giroconto')
        if isinstance(data, datetime.datetime):
            data = data.astimezone(ROME).date() if data.tzinfo else data.date()
        if not anno.start.astimezone(ROME).date() <= data <= anno.end.astimezone(ROME).date():
            raise ValueError(f"La data {data:%d/%m/%Y} è fuori dall'anno di esercizio {anno.longlabel}")
        dati['dataEffettuazione'] = self._data_conto(data)
        if note is not INVARIATO:
            dati['note'] = (note or '').strip() or None
        if self.is_anno_bloccato():
            raise ValueError(f"L'anno di esercizio {anno.longlabel} è bloccato sul servizio")
        if solo_verifica:
            return Giroconto.from_payload({'girocontoId': girocontoid or 0, **dati})

        prima = {g.get('girocontoId') for g in self._giroconti_grezzi()} if girocontoid is None else set()
        operazione = 'Salvataggio giroconto' if girocontoid is None else f'Modifica giroconto {girocontoid}'
        self._scrivi('/conto/saveGiroconto', {'req': self._payload_scrittura(filterbydate=True), 'giroconto': dati},
                     operazione, debug)
        dopo = self.list_giroconti()
        if girocontoid is None:
            nuovi = [g for g in dopo if g.id not in prima]
            if len(nuovi) != 1:
                raise ToolBilancioResponseError(f'{operazione}: trovati {len(nuovi)} giroconti nuovi invece di 1')
            return nuovi[0]
        salvato = next((g for g in dopo if g.id == girocontoid), None)
        if salvato is None:
            raise ToolBilancioResponseError(f'{operazione}: il giroconto non risulta più presente')
        return salvato

    def delete_giroconto(self, giroconto: Union[int, Giroconto], debug: bool = False):
        '''Elimina un giroconto (id o oggetto) dell'incarico e dell'anno selezionati'''
        anno = self._valida_scrittura()
        girocontoid = giroconto.id if isinstance(giroconto, Giroconto) else giroconto
        if girocontoid not in {g.get('girocontoId') for g in self._giroconti_grezzi()}:
            raise ValueError(f'Il giroconto {girocontoid} non è tra quelli di incarico e anno selezionati')
        if self.is_anno_bloccato():
            raise ValueError(f"L'anno di esercizio {anno.longlabel} è bloccato sul servizio")
        operazione = f'Eliminazione giroconto {girocontoid}'
        self._scrivi('/conto/deleteGiroconto',
                     {'req': self._payload_scrittura(filterbydate=True), 'giroContoToDeleteId': girocontoid},
                     operazione, debug, id_atteso=girocontoid)
        if girocontoid in {g.get('girocontoId') for g in self._giroconti_grezzi()}:
            raise ToolBilancioResponseError(f'{operazione}: il giroconto risulta ancora presente')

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
