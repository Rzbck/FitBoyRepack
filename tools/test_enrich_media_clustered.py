#!/usr/bin/env python3
from datetime import datetime, timedelta, timezone
from enrich_media_clustered import is_candidate, has_public_content, retry_due, MEDIA_VERSION, DETAILS_VERSION

now = datetime(2026, 12, 24, tzinfo=timezone.utc)
def example(**kwargs):
    row = {
        'id': 'example', 'source_url': 'https://example.test/game',
        'media_version': MEDIA_VERSION, 'details_version': DETAILS_VERSION,
        'media': [], 'details': {'description': '', 'game_features': [], 'repack_features': []},
        'details_checked_at': (now - timedelta(days=30)).isoformat(),
    }
    row.update(kwargs)
    return row

assert is_candidate(example(), now), 'old empty result must be retried'
assert not is_candidate(example(details_checked_at=now.isoformat()), now), 'recent empty must cool down'
assert not is_candidate(example(details={'description': 'Valid description', 'game_features': [], 'repack_features': []}), now), 'filled result should not be retried'
assert not is_candidate(example(media=[{'url': 'https://example.test/media.jpg', 'type': 'image'}]), now), 'media count as content'
assert is_candidate(example(media_version=6), now), 'old parser version must be refreshed'
assert is_candidate(example(source_url='https://example.test/game'), now, refresh=True), 'explicit refresh overrides cooldown'
assert not is_candidate(example(source_url=''), now, refresh=True), 'no source URL cannot be visited'
assert is_candidate(example(details_checked_at='not a date'), now), 'invalid date should be retried'
assert not retry_due(example(enrichment_empty_checked_at=now.isoformat()), now), 'empty state cooldown must take precedence'
assert has_public_content(example(details={'description': '', 'game_features': ['feature'], 'repack_features': []})), 'feature list counts as content'
print('Media candidate selection and retry safety: 10 assertions OK')
