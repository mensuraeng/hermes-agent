import base64
import importlib
import json
import httpx
import pytest
from io import BytesIO
from PIL import Image

p = importlib.import_module('plugins.image_gen.openai-codex')
_png = BytesIO()
Image.new('RGB', (1, 1)).save(_png, format='PNG')
PNG = base64.b64encode(_png.getvalue()).decode()

@pytest.fixture
def backend(monkeypatch, tmp_path):
    monkeypatch.setenv('HERMES_HOME', str(tmp_path))
    monkeypatch.setenv('OPENAI_IMAGE_MODEL', 'gpt-image-2.5-sunburst')
    monkeypatch.setattr(p, '_read_codex_credential', lambda: ('fixture', 'https://bound.example.test/codex'))
    state = {'events': [], 'requests': [], 'status': 200}
    real = httpx.Client
    def handler(request):
        state['requests'].append(request)
        data = ''.join('data: '+json.dumps(event)+'\n\n' for event in state['events'])
        return httpx.Response(state['status'], text=data, request=request,
                              headers={'x-request-id': 'fixture-request-id'})
    monkeypatch.setattr(httpx, 'Client', lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return state

def done(result=PNG):
    return {'type': 'response.output_item.done', 'item': {'type': 'image_generation_call', 'status': 'completed', 'id': 'ig_fixture', 'result': result}}

@pytest.mark.parametrize('edit', [False, True])
def test_exact_responses_route_and_final(backend, edit):
    backend['events'] = [done(), {'type':'response.completed','response':{'id':'resp_fixture'}}]
    result = p.OpenAICodexImageGenProvider().generate('x', **({'image_url': 'data:image/png;base64,'+PNG} if edit else {}))
    assert result['success'] is True, result
    assert result['model'] == result['requested_api_model'] == 'gpt-image-2.5-sunburst'
    assert result['quality'] == 'high'
    assert result['image_source'] == 'final'
    assert result['route'] == 'responses'
    assert result['response_id'] == 'resp_fixture'
    assert result['backend_internal_model_verified'] is False
    assert len(backend['requests']) == 1
    request = backend['requests'][0]
    assert str(request.url) == 'https://bound.example.test/codex/responses'
    assert request.headers['Authorization'] == 'Bearer fixture'
    body = json.loads(request.content)
    assert body['tools'][0]['model'] == 'gpt-image-2.5-sunburst'
    assert body['tools'][0]['partial_images'] == 0
    assert 'tool_choice' not in body
    assert len(body['input'][0]['content']) == (2 if edit else 1)

@pytest.mark.parametrize('events,status', [
    ([], 200),
    ([{'type':'response.image_generation_call.partial_image','partial_image_b64':PNG}], 200),
    ([done(), {'type':'response.failed'}], 200),
    ([{'type':'response.incomplete'}], 200),
    ([{'type':'error'}], 200),
    ([], 404),
    ([done('not-base64')], 200),
    ([done(base64.b64encode(b'not a PNG').decode())], 200),
])
def test_fail_closed_no_retry_downgrade_or_save(backend, events, status, tmp_path):
    backend.update(events=events, status=status)
    result = p.OpenAICodexImageGenProvider().generate('x')
    assert result['success'] is False
    assert len(backend['requests']) == 1
    assert backend['requests'][0].url.path.endswith('/responses')
    assert not list(tmp_path.rglob('*.png'))

def test_completed_envelope_result(backend):
    backend['events'] = [{'type':'response.completed','response':{'id':'resp_fixture','output':[done()['item']]}}]
    assert p.OpenAICodexImageGenProvider().generate('x')['success'] is True

@pytest.mark.parametrize('model,quality', [('unknown','high'),('gpt-image-2','high'),('gpt-image-2.5-sunburst','medium')])
def test_responses_allowlist(model, quality):
    with pytest.raises(ValueError):
        p._build_responses_payload(prompt='x', size='1024x1024', quality=quality, api_model=model)

def test_sse_multiline_and_trailing_event():
    response = httpx.Response(200, text='event: response.completed\ndata: {"response":\ndata: {"id":"resp_fixture"}}')
    assert list(p._iter_sse_json(response)) == [{'type':'response.completed', 'response':{'id':'resp_fixture'}}]

def test_scoped_and_top_level_config(monkeypatch):
    import plugins.image_gen._common as common
    monkeypatch.delenv('OPENAI_IMAGE_MODEL', raising=False)
    for config in [{'model':'gpt-image-2.5-sunburst'}, {'openai-codex':{'model':'gpt-image-2.5-sunburst'}}]:
        monkeypatch.setattr(common, 'load_image_gen_config', lambda: config)
        name, meta = p._resolve_model()
        assert name == meta['api_model'] == 'gpt-image-2.5-sunburst'

def test_reported_downgrade_rejected(backend):
    event = done()
    event['item']['model'] = 'gpt-image-2'
    backend['events'] = [event]
    result = p.OpenAICodexImageGenProvider().generate('x')
    assert result['success'] is False
    assert 'different image model' in result['error']
    assert len(backend['requests']) == 1
