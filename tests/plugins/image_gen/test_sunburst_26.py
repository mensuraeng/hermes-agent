"""GPT Image 2.6 Sunburst becomes the Sunburst default; 2.5 stays selectable for rollback."""
import json

import pytest

from tests.plugins.image_gen.test_sunburst_sse import backend, done, p, PNG  # noqa: F401

MODELS = ['gpt-image-2.6-sunburst', 'gpt-image-2.5-sunburst']


def test_26_is_the_sunburst_default_and_25_is_legacy():
    assert p._SUNBURST_API_MODEL == 'gpt-image-2.6-sunburst'
    assert p._SUNBURST_LEGACY_API_MODEL == 'gpt-image-2.5-sunburst'
    assert p._MODELS['gpt-image-2.6-sunburst']['display'] == 'GPT Image 2.6 Sunburst (High)'


@pytest.mark.parametrize('model', MODELS)
def test_resolves_exactly(monkeypatch, model):
    monkeypatch.setenv('OPENAI_IMAGE_MODEL', model)
    name, meta = p._resolve_model()
    assert name == meta['api_model'] == model
    assert meta['quality'] == 'high'


@pytest.mark.parametrize('model', MODELS)
@pytest.mark.parametrize('edit', [False, True])
def test_responses_route_exact_model(backend, monkeypatch, model, edit):
    monkeypatch.setenv('OPENAI_IMAGE_MODEL', model)
    backend['events'] = [done(), {'type': 'response.completed', 'response': {'id': 'resp_fixture'}}]
    kwargs = {'image_url': 'data:image/png;base64,' + PNG} if edit else {}
    result = p.OpenAICodexImageGenProvider().generate('x', **kwargs)
    assert result['success'] is True, result
    assert result['model'] == result['requested_api_model'] == model
    assert result['route'] == 'responses'
    assert result['image_source'] == 'final'
    body = json.loads(backend['requests'][0].content)
    assert body['tools'][0]['model'] == model


@pytest.mark.parametrize('model', MODELS)
def test_medium_quality_rejected(model):
    with pytest.raises(ValueError):
        p._build_responses_payload(prompt='x', size='1024x1024', quality='medium', api_model=model)


def test_unknown_sunburst_rejected():
    with pytest.raises(ValueError):
        p._build_responses_payload(prompt='x', size='1024x1024', quality='high', api_model='gpt-image-2.7-sunburst')


@pytest.mark.parametrize('where', ['env', 'scoped', 'top'])
def test_unknown_sunburst_never_downgrades_via_generate(backend, monkeypatch, where):
    """Public path: an unknown Sunburst id must fail closed, not fall through to gpt-image-2."""
    monkeypatch.delenv('OPENAI_IMAGE_MODEL', raising=False)
    cfg = {}
    if where == 'env':
        monkeypatch.setenv('OPENAI_IMAGE_MODEL', 'gpt-image-2.7-sunburst')
    elif where == 'scoped':
        cfg = {'openai-codex': {'model': 'gpt-image-2.7-sunburst'}}
    else:
        cfg = {'model': 'gpt-image-2.7-sunburst'}
    import plugins.image_gen._common as common
    monkeypatch.setattr(common, 'load_image_gen_config', lambda sub=None: cfg)
    backend['events'] = [done(), {'type': 'response.completed', 'response': {'id': 'resp_fixture'}}]
    result = p.OpenAICodexImageGenProvider().generate('x')
    assert result['success'] is False, result
    assert result.get('error_type') == 'unsupported_model', result
    assert backend['requests'] == []


@pytest.mark.parametrize('env,scoped,top,expected', [
    ('gpt-image-2-high', 'gpt-image-2.7-sunburst', None, 'gpt-image-2-high'),
    ('gpt-image-2.6-sunburst', 'gpt-image-2.7-sunburst', 'gpt-image-2.7-sunburst', 'gpt-image-2.6-sunburst'),
    (None, 'gpt-image-2.5-sunburst', 'gpt-image-2.7-sunburst', 'gpt-image-2.5-sunburst'),
    (None, None, 'gpt-image-2.6-sunburst', 'gpt-image-2.6-sunburst'),
    ('something-else', 'gpt-image-2.6-sunburst', None, 'gpt-image-2.6-sunburst'),
])
def test_known_higher_precedence_wins_over_stale_unknown(monkeypatch, env, scoped, top, expected):
    """Only the effective candidate is judged: a stale unknown lower-priority value never blocks."""
    if env is None:
        monkeypatch.delenv('OPENAI_IMAGE_MODEL', raising=False)
    else:
        monkeypatch.setenv('OPENAI_IMAGE_MODEL', env)
    cfg = {}
    if scoped:
        cfg['openai-codex'] = {'model': scoped}
    if top:
        cfg['model'] = top
    import plugins.image_gen._common as common
    monkeypatch.setattr(common, 'load_image_gen_config', lambda sub=None: cfg)
    name, _meta = p._resolve_model()
    assert name == expected


@pytest.mark.parametrize('where', ['env', 'scoped'])
def test_whitespace_wrapped_sunburst_fails_closed(monkeypatch, where):
    """resolve_static_model matches exactly; a padded id would silently downgrade, so refuse it."""
    monkeypatch.delenv('OPENAI_IMAGE_MODEL', raising=False)
    cfg = {}
    if where == 'env':
        monkeypatch.setenv('OPENAI_IMAGE_MODEL', ' gpt-image-2.6-sunburst ')
    else:
        cfg = {'openai-codex': {'model': ' gpt-image-2.6-sunburst '}}
    import plugins.image_gen._common as common
    monkeypatch.setattr(common, 'load_image_gen_config', lambda sub=None: cfg)
    with pytest.raises(ValueError):
        p._resolve_model()
