"""Proposals only: reuse existing discovery validation/CLI, never execute browsing."""
from copy import deepcopy

from asset_discovery import AUDIO, validate, text


def discovery_proposal(request, *, contact=None, browser=False):
    """Prepare an opt-in metadata-only invocation of existing asset_discovery.

    This does not run it. API refusals remain terminal in that implementation;
    audio browser fallback needs explicit contact and API-first remaining budget.
    No page ID, download option, automatic fallback or acquisition is exposed.
    """
    if (not validate(request) or request['download_budget'] != 0 or type(browser) is not bool
            or contact is not None and not text(contact)):
        raise ValueError('invalid metadata-only discovery proposal')
    if browser and request['asset_type'] in AUDIO and (not contact or request['search_budget'] < 3):
        raise ValueError('audio browser proposal requires contact and API-first budget')
    args = []
    if contact:
        args.extend(['--contact', contact])
    if browser:
        args.append('--browser')
    return dict(executor='asset_discovery', request=deepcopy(request), args=args,
                candidate_validation='untrusted_until_independently_validated',
                requires_authorization=True, executed=False)
