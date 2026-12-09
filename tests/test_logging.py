import logging

from agesci_tool_bilancio_pyhelper import ToolBilancioClient

from .conftest import CODICE_SOCIO, PASSWORD


def test_log_senza_password_ne_token(api_base, caplog, capsys):
    with caplog.at_level(logging.DEBUG):
        client = ToolBilancioClient(CODICE_SOCIO, PASSWORD)
        client.login_and_load()

    testo = caplog.text
    assert 'Login riuscito' in testo
    assert PASSWORD not in testo
    assert client.token not in testo

    # Il modulo non scrive più direttamente su stdout/stderr
    out = capsys.readouterr()
    assert out.out == '' and out.err == ''
