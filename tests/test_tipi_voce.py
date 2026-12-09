import pytest

from agesci_tool_bilancio_pyhelper import ToolBilancioClient
from agesci_tool_bilancio_pyhelper.main import API_BASE_URL

from .conftest import CODICE_SOCIO, PASSWORD, tipi_entrata_payload, tipi_uscita_payload


@pytest.fixture
def client(api_base):
    api_base.get(f'{API_BASE_URL}/vocecassa/tipi_entrata', json=tipi_entrata_payload())
    api_base.get(f'{API_BASE_URL}/vocecassa/tipi_uscita', json=tipi_uscita_payload())
    c = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
    c.login_and_load()
    return c


def ids(tipi):
    return sorted(t.id for t in tipi)


def test_livello_per_incarico(client):
    capo_gruppo, tesoriere_zona, _ = client.accessi_incarichi
    assert capo_gruppo.livello_tipi == 'g'
    assert tesoriere_zona.livello_tipi == 'z'


def test_tipi_gruppo(client):
    # Incarico predefinito: capo gruppo -> voci ministero + voci scout di gruppo
    assert ids(client.get_tipi_voce('entrata')) == [1, 4, 242]
    assert ids(client.get_tipi_voce('uscita')) == [2, 300]


def test_tipi_zona(client):
    client.select_incarico(1, reload=False)
    assert ids(client.get_tipi_voce('entrata')) == [1, 4, 249]
    assert ids(client.get_tipi_voce('uscita')) == [2, 323]


def test_filtro_scout_ministero(client):
    assert ids(client.get_tipi_voce('entrata', scout=False)) == [1, 4]
    assert ids(client.get_tipi_voce('entrata', scout=True)) == [242]
    assert ids(client.get_tipi_voce()) == [1, 2, 4, 242, 300]


def test_campi_tipo(client):
    t = next(t for t in client.get_tipi_voce('entrata') if t.id == 249 or t.id == 242)
    assert t.verso == 'entrata'
    assert t.codice == 'A.1'
    assert t.voce_ministero_id == 1
    assert not t.is_ministero


def test_parametri_richiesta_e_cache(client, api_base):
    client.get_tipi_voce('entrata')
    client.get_tipi_voce('uscita')
    chiamate = [c for c in api_base.calls if '/vocecassa/tipi_' in c.request.url]
    assert len(chiamate) == 2
    assert all('all=false' in c.request.url and 'rendicontoId=6' in c.request.url for c in chiamate)


def test_cambio_anno_ricarica_tipi(client, api_base):
    client.get_tipi_voce('entrata')
    client.select_anno_esercizio(5)
    client.get_tipi_voce('entrata')
    chiamate = [c.request.url for c in api_base.calls if '/vocecassa/tipi_entrata' in c.request.url]
    assert len(chiamate) == 2 and 'rendicontoId=5' in chiamate[-1]


def test_verso_non_valido(client):
    with pytest.raises(ValueError):
        client.get_tipi_voce('altro')
