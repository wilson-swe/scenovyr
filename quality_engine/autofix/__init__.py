"""Pure, opt-in repair of authored beacon timing on the locked fixture.

The caller selects a trusted adapter for owned inputs. Its ``inspect`` derives
complete Phase 17 v1/v2 evidence, ``light_frame`` reads the authored setting,
and ``set_light_frame`` changes only that setting in new immutable bytes. The
adapter must be deterministic and side-effect-free. Full telemetry comparison
checks reported changes; it cannot authenticate the adapter or detect authored
changes that it does not report. This is not a Blender project repair or a test
of cinematic quality.
"""

import json
from copy import deepcopy
from dataclasses import dataclass, fields
from hashlib import sha256

from benchmarks.phase17.reference import LIGHT
from quality_engine.cinematic import evaluate

__all__ = ['propose', 'apply', 'undo']

_SCHEMA_VERSION = 1
_SETTING = 'light_frame'


@dataclass(frozen=True, slots=True)
class Proposal:
    """A deterministic, preflighted edit; findings are hashes of full findings."""

    schema_version: int
    preview_id: str
    before_hash: str
    after_hash: str
    old_frame: int
    new_frame: int
    findings: tuple[str, ...]
    setting: str
    diff: str
    affected_frames: tuple[int, ...]
    reason: str
    before_evidence_hash: str
    after_evidence_hash: str


@dataclass(frozen=True, slots=True)
class Revision:
    """A verified copy-on-write result; the exact base is retained for undo."""

    schema_version: int
    before: bytes
    after: bytes
    preview_id: str
    before_hash: str
    after_hash: str


def _digest(data):
    return sha256(data).hexdigest()


def _canonical(value):
    # JSON encoding keeps differences such as 1 vs 1.0 visible to approval.
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def _require_bytes(snapshot):
    if type(snapshot) is not bytes:
        raise ValueError('AutoFix requires immutable authored bytes')


def _adapter_call(adapter, operation, *args):
    try:
        return getattr(adapter, operation)(*args)
    except Exception as error:
        raise ValueError(f'AutoFix adapter failed during {operation}') from error


def _inspect(adapter, snapshot):
    report = _adapter_call(adapter, 'inspect', snapshot)
    findings = evaluate(report)['findings']
    # A blocker can mask insufficient evidence in the evaluator's summary status.
    if any(finding['code'] == 'insufficient_evidence' for finding in findings):
        return None
    # Keep the baseline independent of any mutable report objects reused by inspect.
    return deepcopy(report), findings


def _is_beacon_finding(finding):
    return finding['code'] == 'response_timing' and finding['evidence'].get('signal') == 'beacon'


def _verified_candidate(snapshot, adapter, expected_frame, before_report, unrelated):
    candidate = _adapter_call(adapter, 'set_light_frame', snapshot, expected_frame)
    _require_bytes(candidate)
    if candidate == snapshot:
        raise ValueError('AutoFix adapter returned unchanged authored bytes')
    authored_frame = _adapter_call(adapter, 'light_frame', candidate)
    if type(authored_frame) is not int or authored_frame != expected_frame:
        raise ValueError('AutoFix candidate does not match the authored intent')
    inspected = _inspect(adapter, candidate)
    if inspected is None:
        raise ValueError('AutoFix candidate evidence is insufficient or unsupported')
    after_report, after_findings = inspected
    if _canonical(after_findings) != _canonical(unrelated):
        prior_findings = {_canonical(finding) for finding in unrelated}
        new_blockers = sorted({
            finding['code'] for finding in after_findings
            if finding['severity'] == 'blocker' and not _is_beacon_finding(finding)
            and _canonical(finding) not in prior_findings
        })
        if new_blockers:
            raise ValueError('AutoFix candidate introduced blockers: ' + ', '.join(new_blockers))
        raise ValueError('AutoFix candidate did not resolve only the targeted findings')

    # Build the one permitted telemetry delta after inspection; never feed this
    # expected report to the evaluator or return it as derived evidence.
    expected_report = deepcopy(before_report)
    affected_frames = []
    for sample in expected_report['samples']:
        lit = sample['frame'] >= expected_frame
        if sample['lit'] != lit:
            affected_frames.append(sample['frame'])
            sample['lit'] = lit
    expected_report['metrics']['beacon_transitions'] = [expected_frame]
    expected_report['metrics']['beacon_state_mismatch_frames'] = []
    if _canonical(after_report) != _canonical(expected_report):
        raise ValueError('AutoFix candidate evidence disagrees with the permitted beacon change')
    return candidate, after_report, tuple(affected_frames)


def _plan(snapshot, adapter, expected_frame):
    if type(expected_frame) is not int or expected_frame != LIGHT:
        return None
    inspected = _inspect(adapter, snapshot)
    if inspected is None:
        return None
    before_report, findings = inspected
    targeted = [finding for finding in findings if _is_beacon_finding(finding)]
    if not any(finding['severity'] == 'blocker' for finding in targeted):
        return None
    old_frame = _adapter_call(adapter, 'light_frame', snapshot)
    samples = before_report['samples']
    if (type(old_frame) is not int or old_frame == expected_frame
            or any(sample['lit'] != (sample['frame'] >= old_frame) for sample in samples)):
        return None  # The evidence must agree with the authored timing throughout.

    unrelated = [finding for finding in findings if not _is_beacon_finding(finding)]
    candidate, after_report, affected_frames = _verified_candidate(
        snapshot, adapter, expected_frame, before_report, unrelated,
    )
    payload = dict(
        schema_version=_SCHEMA_VERSION,
        before_hash=_digest(snapshot),
        after_hash=_digest(candidate),
        old_frame=old_frame,
        new_frame=expected_frame,
        findings=tuple(_digest(_canonical(finding)) for finding in targeted),
        setting=_SETTING,
        diff=f'-{_SETTING} = {old_frame}\n+{_SETTING} = {expected_frame}\n',
        affected_frames=affected_frames,
        reason='Restore the explicitly declared beacon response frame.',
        before_evidence_hash=_digest(_canonical(before_report)),
        after_evidence_hash=_digest(_canonical(after_report)),
    )
    return Proposal(preview_id=_digest(_canonical(payload)), **payload), candidate


def _same_field(actual, expected):
    if type(actual) is not type(expected):
        return False
    if type(expected) is tuple:
        return len(actual) == len(expected) and all(_same_field(a, b) for a, b in zip(actual, expected))
    return actual == expected


def propose(snapshot, adapter, *, expected_frame):
    """Preview the supported blocker repair, or return None when it is not applicable.

    Raises ValueError if the adapter fails or emits an unverifiable candidate.
    Do not infer intent from the report; the caller must explicitly supply frame 95.
    """
    _require_bytes(snapshot)
    planned = _plan(snapshot, adapter, expected_frame)
    return None if planned is None else planned[0]


def apply(snapshot, proposal, adapter, *, approved_preview_id):
    """Recompute and verify the exact approved preview; refuse mismatch with ValueError."""
    _require_bytes(snapshot)
    if (type(proposal) is not Proposal or type(approved_preview_id) is not str
            or type(proposal.preview_id) is not str or approved_preview_id != proposal.preview_id):
        raise ValueError('AutoFix requires explicit approval of the exact preview ID')
    if type(proposal.before_hash) is not str or proposal.before_hash != _digest(snapshot):
        raise ValueError('AutoFix preview does not match the source snapshot')
    planned = _plan(snapshot, adapter, proposal.new_frame)
    if planned is None:
        raise ValueError('AutoFix preview is no longer applicable')
    verified, candidate = planned
    if not all(_same_field(getattr(proposal, field.name), getattr(verified, field.name))
               for field in fields(Proposal)):
        raise ValueError('AutoFix preview differs from the recomputed edit or evidence')
    return Revision(_SCHEMA_VERSION, snapshot, candidate,
                    verified.preview_id, verified.before_hash, verified.after_hash)


def undo(current, revision):
    """Return exact base bytes if current still matches the issued revision."""
    _require_bytes(current)
    if (type(revision) is not Revision or type(revision.schema_version) is not int
            or revision.schema_version != _SCHEMA_VERSION):
        raise ValueError('AutoFix undo requires a supported revision')
    _require_bytes(revision.before)
    _require_bytes(revision.after)
    if (type(revision.before_hash) is not str or type(revision.after_hash) is not str
            or _digest(revision.before) != revision.before_hash or current != revision.after
            or _digest(current) != revision.after_hash):
        raise ValueError('AutoFix undo refused a changed base or revision')
    return revision.before
