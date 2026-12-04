"""An unreadable captured attachment refuses its own admission instead of parking the FIFO.

A capture interrupted mid-download (the Telegram API timing out, say) commits an admission whose
``native-inputs/<sha256>/`` directory stays empty. Every later claim re-reads those bytes, fails
the same way, and before this fix ``storage_unavailable`` went straight to ``_pause``: the queued
followers were saved but never answered, and since the ingress notice goes out once per episode
the chat simply fell silent. One such attachment silenced a Telegram DM for hours.

The permanent case is told from the transient one by ``AuthorityRefusal.field`` — the wire code
is unchanged, so clients and the HTTP mapping keep seeing ``storage_unavailable``.
"""
import pytest

from persistence.core.errors import AuthorityRefusal
from gateway.session_contract import SessionRef
from tests.gateway.test_native_media_budget import _authority, _staged, _submit


def _rows(db):
    return {r.admission_id: (r.status, r.outcome)
            for r in db.admissions.list(session_id='s', pending_only=False)}


@pytest.mark.asyncio
@pytest.mark.parametrize('field, head_end, ran', [
    # Unreadable bytes: the head is cancelled and the follower behind it still runs.
    ('media', ('terminal', 'cancelled'), ['follower']),
    # A writer-patience / full-disk refusal IS transient: the FIFO pauses with both rows saved,
    # so the message is never lost over a momentary storage hiccup.
    (None, ('queued', None), []),
])
async def test_permanent_media_refusal_frees_the_queue_while_transient_storage_pauses(
        tmp_path, monkeypatch, field, head_end, ran):
    db, authority = _authority(tmp_path, monkeypatch)
    ref = SessionRef('owned', 's')
    head = await _submit(authority, 'poisoned', [_staged(tmp_path, 'lost.png', 64)])
    follower = await _submit(authority, 'follower', None)
    assert _rows(db)[head.admission_id][0] == 'queued'

    # The claim of THIS head always fails the same way: its bytes cannot come back.
    claim_next = authority._claim_next
    attempts = []

    async def poisoned_claim(ref_, live):
        if _rows(db).get(head.admission_id, ('', None))[0] == 'queued':
            attempts.append(1)
            raise AuthorityRefusal('storage_unavailable', field=field,
                                    detail='FileNotFoundError')
        return await claim_next(ref_, live)

    monkeypatch.setattr(authority, '_claim_next', poisoned_claim)
    executed = []
    from gateway import session_finite
    monkeypatch.setattr(session_finite, 'execute_finite_admission',
                        lambda authority_, ref_, row: executed.append(row['request_id']) or 'done')

    await authority._drain(ref)

    assert _rows(db)[head.admission_id] == head_end
    assert executed == ran
    # Refused only on the SECOND failing read of the same head: a claim that fails once and
    # then succeeds keeps its row, which is what protects a genuinely transient error.
    assert len(attempts) == (2 if field == 'media' else 1), attempts
    if field is None:
        assert _rows(db)[follower.admission_id] == ('queued', None)


def test_missing_captured_bytes_are_tagged_permanent(tmp_path, monkeypatch):
    """The tag the drain reads is set where the bytes are verified, not guessed at the claim."""
    from pathlib import Path
    from gateway import session_ingress_media as media
    _db, _auth = _authority(tmp_path, monkeypatch)
    captured = media.capture_native_media([Path(_staged(tmp_path, 'gone.png', 64)['path'])])
    assert media.restore_native_media(captured)  # readable while the bytes are there
    Path(captured[0]['path']).unlink()
    with pytest.raises(AuthorityRefusal) as caught:
        media.restore_native_media(captured)
    assert (caught.value.reason, caught.value.field) == ('storage_unavailable', 'media')
