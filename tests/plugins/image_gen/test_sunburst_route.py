import importlib, json
import pytest
p = importlib.import_module('plugins.image_gen.openai-codex')


def test_sunburst_resolves_exactly(monkeypatch):
    monkeypatch.setenv('OPENAI_IMAGE_MODEL', 'gpt-image-2.5-sunburst')
    name, meta = p._resolve_model()
    assert name == 'gpt-image-2.5-sunburst'
    assert meta['quality'] == 'high'
    assert meta['api_model'] == name


@pytest.mark.parametrize('edit', [False, True])
def test_builder_exact_wire_model(edit):
    endpoint, body = p._build_image_request(prompt='internal smoke', size='1024x1024', quality='high', api_model='gpt-image-2.5-sunburst', input_images=[{'image_url':'fixture'}] if edit else None)
    assert body['model'] == 'gpt-image-2.5-sunburst'
    assert endpoint == ('images/edits' if edit else 'images/generations')


def test_unknown_wire_rejected():
    with pytest.raises(ValueError):
        p._build_image_request(prompt='x', size='1024x1024', quality='high', api_model='unknown')


@pytest.mark.parametrize('tier', ['low','medium','high'])
def test_legacy_unchanged(monkeypatch, tier):
    monkeypatch.setenv('OPENAI_IMAGE_MODEL', 'gpt-image-2-'+tier)
    name, meta = p._resolve_model()
    assert name == 'gpt-image-2-'+tier
    assert meta['quality'] == tier
    assert p._build_image_request(prompt='x', size='1024x1024', quality=tier)[1]['model']=='gpt-image-2'


def test_generate_propagates_model(monkeypatch):
    monkeypatch.setenv('OPENAI_IMAGE_MODEL','gpt-image-2.5-sunburst')
    monkeypatch.setattr(p, '_read_codex_credential', lambda: ('fixture', 'https://example.test/codex'))
    calls=[]
    def post(*args, **kw):
        calls.append(kw)
        return {'data':[]}
    monkeypatch.setattr(p, '_post_image_request', post)
    result=p.OpenAICodexImageGenProvider().generate('x')
    assert result['success'] is False
    assert len(calls)==1
    assert calls[0]['api_model']=='gpt-image-2.5-sunburst'
    assert calls[0]['quality']=='high'


def test_post_propagates_model(monkeypatch):
    import httpx
    real=httpx.Client
    calls=[]
    def handler(request):
        calls.append(json.loads(request.content))
        events = [{'type':'response.output_item.done','item':{'type':'image_generation_call','status':'completed','result':'fixture'}}, {'type':'response.completed','response':{'status':'completed'}}]
        return httpx.Response(200,text=''.join('data: '+json.dumps(event)+'\n\n' for event in events),request=request)
    monkeypatch.setattr(httpx,'Client',lambda **kwargs: real(transport=httpx.MockTransport(handler),**kwargs))
    p._post_image_request('fixture',prompt='x',size='1024x1024',quality='high',api_model='gpt-image-2.5-sunburst',base_url='https://example.test/codex')
    assert calls[0]['tools'][0]['model']=='gpt-image-2.5-sunburst'
