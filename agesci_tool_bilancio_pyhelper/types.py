import datetime
from dataclasses import dataclass, asdict, fields
from typing import Any, Optional, Self

from .utils import ROME
from .utils import parse_nullable_isoformat_datetime

# Nomi dei tipi di accesso come li mostra l'app web (campo accessoTipo dell'incarico)
NOMI_ACCESSO_TIPO = {
    0: 'Consultazione dati',
    1: 'Responsabile di zona',
    2: 'Tesoriere di zona',
    3: 'Capo gruppo',
    4: 'Tesoriere di gruppo',
    5: 'Capo unità',
    6: 'Tesoriere di unità',
    11: 'Incarico Segreteria',
    12: 'Incarico Segreteria',
    13: 'Consultazione dati',
    100: 'Gestione dati',
}

# Mappa idtipoconto -> nome, come restituita da /api/conto/tipi_conto (usata se non caricata)
TIPI_CONTO_PREDEFINITI = {
    1: "Cassa",
    2: "Banca",
    3: "Prepagata",
    4: "Altro Digitale",
    5: "Altro Contanti",
}

# Livello delle voci scout per tipoIncarico, come nell'app web: 'z' zona, 'g' gruppo, 'r' regione
LIVELLO_TIPI_PER_TIPO_INCARICO = {1: 'z', 2: 'g', 3: 'g', 100: 'r'}

# Combinazioni per cui l'app web disabilita l'inserimento di voci
ACCESSO_TIPO_SOLA_LETTURA = (11, 12, 13)
TIPO_INCARICO_SOLA_LETTURA = (4, 5)

# L'app web fa scegliere l'unità di una voce solo negli incarichi di gruppo, a capo gruppo e tesoriere
TIPO_INCARICO_GRUPPO = 2
ACCESSO_TIPO_ASSEGNA_UNITA = (3, 4)


@dataclass(slots=True)
class DescrizioneAccesso:
    # Dati utente
    codicesocio: int
    tipoIncaricoMain: int
    # Dati accesso
    tipoIncarico: int
    accessoTipo: int
    codiceUnita: Optional[str]
    # Dati unità
    creg: str
    czona: int
    ord: int
    unita_nome: Any
    gruppozona_nome: str
    nomeRegione: str
    nomeZona: str
    nomeGruppo: str
    # contoid: int
    # loadAllByZona: boolstrstr
    # rendicontoid: Optional[int] = None

    @classmethod
    def from_payload_incarico(
            cls, usercode: str, main: int, incarico_socio: dict):
        # Crea un'istanza della dataclass dai dati dell'incarico
        return cls(
            # Dati utente
            codicesocio=int(usercode),
            tipoIncaricoMain=main,
            # Dati accesso
            tipoIncarico=incarico_socio["tipoIncarico"],
            accessoTipo=incarico_socio["accessoTipo"],
            codiceUnita=incarico_socio.get("codiceUnita") or None,
            # Dati unità
            creg=incarico_socio["dati"].get("creg"),
            czona=incarico_socio["dati"].get("czona"),
            # L'app web invia come gruppozona_nome il campo "nome" dei dati dell'incarico
            gruppozona_nome=incarico_socio["dati"].get("nome") or incarico_socio["dati"].get("gruppozona_nome"),
            nomeRegione=incarico_socio["dati"].get("nomeRegione"),
            nomeZona=incarico_socio["dati"].get("nomeZona"),
            nomeGruppo=incarico_socio["dati"].get("nomeGruppo"),
            ord=incarico_socio["dati"].get("ord"),
            unita_nome=None,
        )

    def to_payload(self):
        # Ritorna il payload sotto forma di dizionario
        return asdict(self)

    @property
    def nome_accesso(self) -> str:
        '''Nome del tipo di accesso come nell'app web, es. "Tesoriere di gruppo"'''
        return NOMI_ACCESSO_TIPO.get(self.accessoTipo, f'Accesso tipo {self.accessoTipo}')

    @property
    def descrizione(self) -> str:
        '''Descrizione leggibile, es. "Capo gruppo - CITTÀ 1"'''
        parti = [self.nome_accesso]
        if self.codiceUnita:
            parti.append(self.codiceUnita)
        nome = self.unita_nome or self.gruppozona_nome or self.nomeGruppo
        if nome:
            parti.append(nome)
        return ' - '.join(parti)

    @property
    def livello_tipi(self) -> Optional[str]:
        '''Livello delle voci scout usabili con questo incarico: 'g' gruppo, 'z' zona, 'r' regione'''
        return LIVELLO_TIPI_PER_TIPO_INCARICO.get(self.tipoIncarico)

    @property
    def sola_lettura(self) -> bool:
        '''True se l'app web non permette di inserire voci con questo incarico'''
        return (self.accessoTipo in ACCESSO_TIPO_SOLA_LETTURA
                or self.tipoIncarico in TIPO_INCARICO_SOLA_LETTURA)

    @property
    def assegna_unita(self) -> bool:
        '''True se con questo incarico l'app web permette di assegnare le voci a un'unità'''
        return self.tipoIncarico == TIPO_INCARICO_GRUPPO and self.accessoTipo in ACCESSO_TIPO_ASSEGNA_UNITA


@dataclass(slots=True)
class AnnoEsercizio():
    id: int
    start: datetime.datetime
    end: datetime.datetime
    edit_until: datetime.datetime
    longlabel: str

    def __repr__(self) -> str:
        return f'AnnoRendiconto(id={self.id}:{self.longlabel})'

    @classmethod
    def from_payload_item(cls, raw_payload: dict):
        return cls(
            id=raw_payload['value'],
            start=parse_nullable_isoformat_datetime(raw_payload['start']),
            end=parse_nullable_isoformat_datetime(raw_payload['end']),
            edit_until=parse_nullable_isoformat_datetime(raw_payload['lastDateForEdit']),
            longlabel=raw_payload['sstart'] + '-' + raw_payload['send'],
        )

    def to_payload(self):
        return {
            'rendicontoid': self.id,
        }

    @property
    def in_corso(self) -> bool:
        '''True se oggi è compreso tra inizio e fine dell'anno di esercizio'''
        return self.start <= datetime.datetime.now(ROME) <= self.end

    @property
    def modificabile(self) -> bool:
        '''True se l'anno è già iniziato e la data limite per le modifiche non è passata'''
        now = datetime.datetime.now(ROME)
        return self.start <= now and (self.edit_until is None or now <= self.edit_until)


@dataclass(slots=True)
class ContoCassa:
    id: int
    '''id conto, campo `value` nella risposta a listbyparams'''
    label: str
    idtipoconto: int
    '''Sembra uno dei valori ritornati da /api/conto/tipi_conto'''
    tipoconto_str: str
    '''Stringa associata a idtipoconto usando i valori di /api/conto/tipi_conto'''
    idcategoria: None
    '''Sempre `null`'''
    tipoconto: str
    '''Forse sempre uguale a tipoconto_str, non capisco'''
    descrizione: str
    contanti: Optional[int]
    nomeRegione: str
    cReg: str
    nomeZona: str
    cZona: int
    ordinale: int
    nomeGruppo: str
    codiceUnita: str
    nomeUnita: str
    nomeUnitaEsteso: str
    idcontoparent: Optional[int]
    isdummy: bool
    nolongeractive: bool = False
    canbedeleted: Optional[bool] = None
    # cassa: Optional[int]
    # banca: Optional[int]
    idrendiconto: Optional[int] = None
    '''id anno di esercizio'''
    # hasVociCassa: Optional[bool] = None
    data_inizio_attivita: Optional[datetime.datetime] = None
    data_fine_attivita: Optional[datetime.datetime] = None

    def __str__(self) -> str:
        return (
            f'ContoCassa({self.id}, {self.label}, '
            f'tipo=({self.idtipoconto},{self.tipoconto_str}) '
            f'unità=({self.codiceUnita},{self.nomeUnita}))')

    @classmethod
    def from_payload(cls, data: dict, tipi_conto: Optional[dict[int, str]] = None):
        '''`tipi_conto`: mappa id -> nome da /conto/tipi_conto; se assente si usa quella predefinita'''
        data_inizio_attivita = parse_nullable_isoformat_datetime(data.get("data_inizio_attivita"))
        data_fine_attivita = parse_nullable_isoformat_datetime(data.get("data_fine_attivita"))

        tipo_conto_str_by_integer_map = tipi_conto or TIPI_CONTO_PREDEFINITI

        # Restituisce un'istanza della dataclass
        return cls(
            id=data["value"],
            label=data["label"],
            idtipoconto=data["idtipoconto"],
            tipoconto_str=tipo_conto_str_by_integer_map.get(data["idtipoconto"], "???"),
            idcategoria=data.get("idcategoria"),
            tipoconto=data["tipoconto"],
            descrizione=data["descrizione"],
            contanti=data.get("contanti"),
            nomeRegione=data["nomeRegione"],
            cReg=data["cReg"],
            nomeZona=data["nomeZona"],
            cZona=data["cZona"],
            ordinale=data["ordinale"],
            nomeGruppo=data["nomeGruppo"],
            codiceUnita=data["codiceUnita"],
            nomeUnita=data["nomeUnita"],
            nomeUnitaEsteso=data["nomeUnitaEsteso"],
            data_inizio_attivita=data_inizio_attivita,
            data_fine_attivita=data_fine_attivita,
            idcontoparent=data.get("idcontoparent"),
            isdummy=data["isdummy"],
            nolongeractive=data["nolongeractive"],
            canbedeleted=data.get("canbedeleted"),
            # cassa=data.get("cassa"),
            # banca=data.get("banca"),
            idrendiconto=data.get("idrendiconto"),
            # hasVociCassa=data.get("hasVociCassa")
        )

    def is_active_by_time(self) -> bool:
        now = datetime.datetime.now(ROME)
        if self.data_inizio_attivita is not None and (now < self.data_inizio_attivita):
            return False
        if self.data_fine_attivita is not None and (now > self.data_fine_attivita):
            return False

        return True

    def is_active(self, id_esercizio: int) -> bool:
        if (self.idrendiconto is not None) and (self.idrendiconto != id_esercizio):
            return False
        if self.nolongeractive:
            return False
        if not self.is_active_by_time():
            return False
        return True


@dataclass(slots=True)
class TipoVoce:
    '''
    Tipo (codice ministeriale) di una entrata o di una uscita, da /vocecassa/tipi_entrata e tipi_uscita.

    Ci sono due specie di tipi: le voci del ministero (voce_ministero_id nullo), uguali per tutti,
    e le voci scout, più dettagliate, che fanno capo a una voce del ministero e sono specifiche
    di un livello (gruppo_zona: 'g' gruppo, 'z' zona, 'r' regione).
    Gli id cambiano da un anno di esercizio all'altro.
    '''
    id: int
    label: str
    verso: str
    '''"entrata" o "uscita"'''
    codice: Optional[str] = None
    nome: Optional[str] = None
    voce_ministero_id: Optional[int] = None
    voce_ministero: Optional[str] = None
    codice_voce_ministero: Optional[str] = None
    gruppo_zona: Optional[str] = None
    selezionabile: Optional[bool] = None
    disabled: Optional[bool] = None
    idrendiconto: Optional[int] = None

    @classmethod
    def from_payload(cls, raw_payload: dict):
        return cls(
            id=raw_payload['value'],
            label=raw_payload['label'],
            verso={'i': 'entrata', 'o': 'uscita'}.get(raw_payload.get('i_o'), str(raw_payload.get('i_o'))),
            codice=raw_payload.get('codice'),
            nome=raw_payload.get('nome'),
            voce_ministero_id=raw_payload.get('voceMinisteroId'),
            voce_ministero=raw_payload.get('voceMinistero'),
            codice_voce_ministero=raw_payload.get('codiceVoceMinistero'),
            gruppo_zona=raw_payload.get('gruppoZona'),
            selezionabile=raw_payload.get('selezionabile'),
            disabled=raw_payload.get('disabled'),
            idrendiconto=raw_payload.get('idrendiconto'),
        )

    @property
    def is_ministero(self) -> bool:
        return self.voce_ministero_id is None

    @property
    def utilizzabile(self) -> bool:
        return self.selezionabile is not False and not self.disabled


@dataclass(slots=True)
class Categoria:
    id: int
    label: str
    nomeUnita: Any = None  # Qui hanno cambiato della logica, mi sono un po' perso, mettere null funziona

    @classmethod
    def from_payload(cls, raw_payload: dict):
        return cls(
            id=raw_payload['value'],
            label=raw_payload['label'],
            nomeUnita=raw_payload.get('nomeUnita'),
        )


@dataclass(slots=True)
class Unita:
    '''Unità del gruppo a cui si può assegnare una voce, dai dati dell'incarico restituiti dal login'''
    codice: str
    '''Lettera della branca e progressivo, es. "L1"; il gruppo stesso è "G1"'''
    branca: str
    nome: Optional[str] = None

    @classmethod
    def from_payload(cls, raw_payload: dict) -> Optional['Unita']:
        '''None per le righe senza progressivo, che l'app web non propone'''
        cun, prog = raw_payload.get('cun'), raw_payload.get('prog')
        if not cun or not prog:
            return None
        # Il nome si tiene com'è (per il gruppo è ''): l'app web lo invia così come unita_nome
        return cls(codice=f'{cun}{prog}', branca=cun, nome=raw_payload.get('nome'))

    @property
    def is_gruppo(self) -> bool:
        return self.branca == 'G'

    @property
    def label(self) -> str:
        '''Come nell'elenco dell'app web: "Gruppo G1" oppure "L1 - NOME"'''
        if self.is_gruppo:
            return f'Gruppo {self.codice}'
        return f'{self.codice} - {self.nome}' if self.nome else self.codice


@dataclass(slots=True)
class Giroconto:
    '''Spostamento di denaro tra due conti dello stesso incarico, da /conto/girocontibyparams'''
    id: int
    data: Optional[datetime.datetime]
    importo: float
    da_conto_id: int
    a_conto_id: int
    da_conto: Optional[str] = None
    a_conto: Optional[str] = None
    note: Optional[str] = None
    da_voce_id: Optional[int] = None
    '''Voce di prima nota (uscita) che il servizio crea sul conto di partenza'''
    a_voce_id: Optional[int] = None
    '''Voce di prima nota (entrata) che il servizio crea sul conto di arrivo'''

    @classmethod
    def from_payload(cls, raw_payload: dict):
        return cls(
            id=raw_payload['girocontoId'],
            data=parse_nullable_isoformat_datetime(raw_payload.get('dataEffettuazione')),
            importo=raw_payload['importo'],
            da_conto_id=raw_payload['fromContoId'],
            a_conto_id=raw_payload['toContoId'],
            da_conto=raw_payload.get('fromConto'),
            a_conto=raw_payload.get('toConto'),
            note=raw_payload.get('note'),
            da_voce_id=raw_payload.get('fromVoceCassaId'),
            a_voce_id=raw_payload.get('toVoceCassaId'),
        )


@dataclass(slots=True)
class DettagliVoce:
    importo: float
    idtipo: Optional[int] = None
    codicetipo: Optional[str] = None
    descrizionetipo: Optional[str] = None
    tipo_ministero_id: Optional[int] = None

    @classmethod
    def to_prefixed_dict(cls, prefix, dettagli_voce: Optional[Self]) -> dict:
        base_keys = (f.name for f in fields(cls) if f.name != 'tipo_ministero_id')
        if dettagli_voce is None:
            return {f'{prefix}_{key}': None for key in base_keys}
        else:
            return {
                f'{prefix}_{key}': getattr(dettagli_voce, key, None)
                for key in base_keys
            }

    @classmethod
    def from_voce_payload(cls, prefix: str, raw_payload: dict) -> Optional[Self]:
        if prefix == 'e':
            if raw_payload.get('e_importo') is None:
                return None
            return cls(
                importo=raw_payload['e_importo'],
                idtipo=raw_payload['e_idtipo'],
                codicetipo=raw_payload.get('e_codicetipo'),
                descrizionetipo=raw_payload.get('e_descrizionetipo'),
                tipo_ministero_id=raw_payload.get('tipoEntrataMinisteroId')
            )
        if prefix == 'u':
            if raw_payload.get('u_importo') is None:
                return None
            return cls(
                importo=raw_payload['u_importo'],
                idtipo=raw_payload['u_idtipo'],
                codicetipo=raw_payload.get('u_codicetipo'),
                descrizionetipo=raw_payload.get('u_descrizionetipo'),
                tipo_ministero_id=raw_payload.get('tipoUscitaMinisteroId')
            )
        raise ValueError()


@dataclass(slots=True)
class VoceBilancio:
    id: Optional[int] = None
    descrizione: str = ''
    conto: Optional[ContoCassa] = None
    categoria: Optional[Categoria] = None
    data_operazione: Optional[datetime.datetime] = None
    data_inserimento: Optional[datetime.datetime] = None
    dati_entrata: Optional[DettagliVoce] = None
    dati_uscita: Optional[DettagliVoce] = None
    saldo: Optional[float] = None
    is_saldoiniziale: Optional[bool] = None
    is_saldoiniziale_manuale: Optional[bool] = None
    note: Optional[str] = None
    # Dati unità
    unita_codice: Optional[str] = None
    unita_nome: Optional[str] = None
    unita_full_name: Optional[str] = None
    # Raccolte fondi occasionali: si gestiscono in una sezione a parte dell'app web, ma i loro
    # movimenti compaiono nell'elenco delle voci (con loadMovimentiGroupedRF) e contano nei saldi
    id_raccolta_fondi: Optional[Any] = None
    descrizione_rf: Optional[Any] = None
    denominazione_evento_rf: Optional[Any] = None
    data_inizio_rf: Optional[Any] = None
    data_fine_rf: Optional[Any] = None
    raccolta_fondi_url: Optional[Any] = None
    is_raccolta_fondi: Optional[Any] = None
    is_movimento_rf: Optional[Any] = None
    id_conto_movimento: Optional[Any] = None
    conto_movimento: Optional[Any] = None
    # I campi seguenti sono prensenti nel payload ma non ho capito a che servano
    isdummy: Optional[bool] = None
    consolidata: Optional[bool] = None
    contanti: Optional[bool] = None
    cassa: Optional[float] = None
    banca: Optional[float] = None
    data_fine_attivita_conto: Optional[Any] = None
    conto_no_longer_active: Optional[Any] = None

    @classmethod
    def from_payload(
            cls, raw_payload: dict, lista_conti: list[ContoCassa], lista_categorie: list[Categoria]):

        # Costruiamo i dati di entrata e uscita, se presenti
        dati_entrata = DettagliVoce.from_voce_payload('e', raw_payload)
        dati_uscita = DettagliVoce.from_voce_payload('u', raw_payload)

        idconto = raw_payload['idconto']
        idcategoria = raw_payload.get('idcategoria')

        conto = next((conto for conto in lista_conti if conto.id == idconto), None)
        categoria = next((cat for cat in lista_categorie if cat.id == idcategoria), None)

        return cls(
            id=raw_payload['id'],
            descrizione=raw_payload['descrizione'],
            conto=conto,
            categoria=categoria,
            data_operazione=parse_nullable_isoformat_datetime(raw_payload['data_operazione']),
            data_inserimento=parse_nullable_isoformat_datetime(raw_payload['data_inserimento']),
            dati_entrata=dati_entrata,
            dati_uscita=dati_uscita,
            saldo=raw_payload.get('saldo'),
            is_saldoiniziale=raw_payload.get('is_saldoiniziale'),
            is_saldoiniziale_manuale=raw_payload.get('is_saldoiniziale_manuale'),
            isdummy=raw_payload.get('isdummy'),
            consolidata=raw_payload.get('consolidata'),
            contanti=raw_payload.get('contanti'),
            cassa=raw_payload.get('cassa'),
            banca=raw_payload.get('banca'),
            unita_codice=raw_payload.get('unita_codice'),
            unita_nome=raw_payload.get('unita_nome'),
            unita_full_name=raw_payload.get('unitaFullName'),
            note=raw_payload.get('note'),
            id_raccolta_fondi=raw_payload.get('idRaccoltaFondi'),
            descrizione_rf=raw_payload.get('descrizioneRF'),
            denominazione_evento_rf=raw_payload.get('denominazioneEventoRF'),
            data_inizio_rf=raw_payload.get('data_inizioRF'),
            data_fine_rf=raw_payload.get('data_fineRF'),
            raccolta_fondi_url=raw_payload.get('raccoltaFondiURL'),
            is_raccolta_fondi=raw_payload.get('is_raccolta_fondi'),
            is_movimento_rf=raw_payload.get('is_movimento_rf'),
            id_conto_movimento=raw_payload.get('idconto_movimento'),
            conto_movimento=raw_payload.get('conto_movimento'),
            data_fine_attivita_conto=raw_payload.get('data_fine_attivita_conto'),
            conto_no_longer_active=raw_payload.get('conto_no_longer_active'),
        )

    @property
    def is_movimento_raccolta_fondi(self) -> bool:
        '''Movimento di una raccolta fondi occasionale: si modifica solo dalla sezione Raccolte fondi'''
        return bool(self.is_raccolta_fondi or self.is_movimento_rf or self.id_raccolta_fondi)

    @property
    def is_saldo_calcolato(self) -> bool:
        '''Riga "Saldo Iniziale Calcolato" generata dal servizio (id 0): non è una voce vera'''
        return self.id == 0 and not self.is_movimento_raccolta_fondi

    @property
    def is_entrata(self) -> bool:
        return self.dati_entrata is not None and bool(self.dati_entrata.importo)

    @property
    def is_uscita(self) -> bool:
        return self.dati_uscita is not None and bool(self.dati_uscita.importo)

    @property
    def importo(self) -> float:
        '''Importo con segno: positivo per le entrate, negativo per le uscite'''
        entrata = self.dati_entrata.importo if self.dati_entrata and self.dati_entrata.importo else 0
        uscita = self.dati_uscita.importo if self.dati_uscita and self.dati_uscita.importo else 0
        return entrata - uscita

    def payload_for_post(self) -> dict:
        payload_entrata = DettagliVoce.to_prefixed_dict('e', self.dati_entrata)
        payload_uscita = DettagliVoce.to_prefixed_dict('u', self.dati_uscita)

        return {
            "idconto": self.conto.id,
            "conto": self.conto.label,
            "descrizione": self.descrizione,
            "idcategoria": self.categoria.id if self.categoria else None,
            "data_operazione": self.data_operazione.isoformat(),
            "unita_codice": self.unita_codice,
            "unita_nome": self.unita_nome,
            "note": self.note,
            **payload_entrata,
            **payload_uscita,
        }
