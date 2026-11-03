import base64
import pytest
from tests.plugins.image_gen.test_sunburst_sse import backend, done, p, PNG


def test_done_then_eof_without_response_completed_rejected(backend, tmp_path):
    backend['events'] = [done()]
    result = p.OpenAICodexImageGenProvider().generate('x')
    assert result['success'] is False
    assert not list(tmp_path.rglob('*.png'))


def test_truncated_png_header_rejected_without_save(backend, tmp_path):
    raw = base64.b64decode(PNG)[:24]
    backend['events'] = [done(base64.b64encode(raw).decode()), {'type':'response.completed','response':{'status':'completed'}}]
    result = p.OpenAICodexImageGenProvider().generate('x')
    assert result['success'] is False
    assert not list(tmp_path.rglob('*.png'))


def test_nonfinal_envelope_cannot_supply_image(backend, tmp_path):
    backend['events'] = [{'type':'response.created','response':{'output':[done()['item']]}}, {'type':'response.completed','response':{'status':'completed'}}]
    result = p.OpenAICodexImageGenProvider().generate('x')
    assert result['success'] is False
    assert not list(tmp_path.rglob('*.png'))


@pytest.mark.parametrize('corruption', ['crc', 'missing_iend', 'truncated_idat'])
def test_invalid_complete_png_rejected_before_save(backend, tmp_path, corruption):
    raw = bytearray(base64.b64decode(PNG))
    if corruption == 'crc':
        raw[29] ^= 1  # IHDR CRC, dimensions and signature intact.
    elif corruption == 'missing_iend':
        raw = raw[:-12]
    else:
        raw = raw[:45]  # Inside IDAT, past the full IHDR.
    backend['events'] = [done(base64.b64encode(raw).decode()),
                         {'type': 'response.completed', 'response': {'status': 'completed'}}]
    result = p.OpenAICodexImageGenProvider().generate('x')
    assert result['success'] is False
    assert result['error_type'] == 'io_error'
    assert not list(tmp_path.rglob('*.png'))
