import importlib.util
from unittest.mock import Mock,patch
from pathlib import Path
import pytest

@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setenv('LAKE_BUCKET','test-bucket')
    # Deployed ZIP places helper modules next to the handler.
    monkeypatch.syspath_prepend(str(Path('deploy').resolve()))
    spec=importlib.util.spec_from_file_location('cloud_runtime',Path('deploy/cloud_runtime.py'))
    module=importlib.util.module_from_spec(spec)
    with patch('boto3.client',return_value=Mock()):spec.loader.exec_module(module)
    return module

def test_only_owner_targets(cloud):
    with pytest.raises(ValueError):cloud.probe('other.example','run')

def test_private_resolution_never_connects(cloud):
    with patch.object(cloud.socket,'getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]),patch.object(cloud.socket,'socket') as connect:
        row=cloud.probe('oscarbahamonde.com','run')
    assert row['status']=='error' and row['end_to_end_ms'] is None
    connect.assert_not_called()

def test_literal_escaping_and_bounds(cloud):
    assert cloud.literal("a'b",'target')=="'a''b'"
    for hours in (-1,169,True,'1; DROP'):
        with pytest.raises(ValueError):cloud.tool({'hours':hours},None)

def test_completed_http_timing(cloud):
    sock=Mock();secured=Mock();ctx=Mock();ctx.wrap_socket.return_value=secured
    response=Mock(status=200);response.read.return_value=b'fine'
    with patch.object(cloud.socket,'getaddrinfo',return_value=[(2,1,6,'',('8.8.8.8',443))]),patch.object(cloud.socket,'socket',return_value=sock),patch.object(cloud.ssl,'create_default_context',return_value=ctx),patch.object(cloud.http.client,'HTTPResponse',return_value=response),patch.object(cloud.time,'perf_counter',side_effect=[10,10.02,10.025,10.055,10.1,10.2,10.3]):
        row=cloud.probe('oscarbahamonde.com','run')
    assert row['status']=='ok'
    assert row['dns_ms']==pytest.approx(20)
    assert row['end_to_end_ms']==pytest.approx(300)
    assert row['total_ms']==pytest.approx(275)
    assert row['post_tls_ttfb_ms']==pytest.approx(100)
    ctx.wrap_socket.assert_called_once_with(sock,server_hostname='oscarbahamonde.com')
