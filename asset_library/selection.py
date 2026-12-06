"""Exact opt-in selection, extending Catalog; never executes a generator or discovery."""
import copy
import hashlib
import io
import math
import wave

from . import CATEGORIES, read_bytes, text
from .discovery import discovery_proposal
from scripts.free_audio_library import requests_music

FIELDS = {'category', 'subcategory', 'actions', 'tags', 'scene_types', 'technical'}
TYPES = dict(sound_effect='sound_effect', model='model_3d', material='pbr_texture',
             hdri='hdri', image='visual_reference', animation='asset_metadata')
TEXT_TECHNICAL = {'format', 'engine', 'units', 'rig', 'root_motion'}
NUMBER_TECHNICAL = {'sample_rate', 'channels', 'fps', 'scale'}
MISSING = 'No exact compatible resource; no substitution or acquisition performed'


def normalize_need(need):
    if not isinstance(need, dict) or set(need) != FIELDS:
        raise ValueError('invalid selection need')
    value = copy.deepcopy(need)
    if not isinstance(value['category'], str) or value['category'] not in CATEGORIES:
        raise ValueError('invalid selection category')
    value['subcategory'] = text(value['subcategory']).casefold()
    for key in ('actions', 'tags', 'scene_types'):
        if not isinstance(value[key], list) or len(value[key]) > 64:
            raise ValueError('invalid selection terms')
        value[key] = sorted({text(term).casefold() for term in value[key]})
    technical = value['technical']
    if not isinstance(technical, dict) or set(technical) - TEXT_TECHNICAL - NUMBER_TECHNICAL:
        raise ValueError('invalid technical requirements')
    for key, item in technical.items():
        if key in TEXT_TECHNICAL:
            technical[key] = text(item).casefold()
        elif type(item) not in (int, float) or not math.isfinite(item) or item <= 0:
            raise ValueError('invalid technical requirement')
    return value


def matches_semantics(asset, need):
    return (asset['category'] == need['category']
            and asset['subcategory'].casefold() == need['subcategory']
            and set(need['actions']).issubset(asset.get('narrative_actions', []))
            and set(need['tags']).issubset(asset['tags'])
            and set(need['scene_types']).issubset(asset['scene_types']))


def matches_technical(facts, need):
    # Absent facts NEVER satisfy a requirement; manifest compatibility is claims only.
    return all(key in facts and facts[key] == value for key, value in need['technical'].items())


def local_facts(catalog, asset):
    data = read_bytes(catalog._path(asset['path']))
    if hashlib.sha256(data).hexdigest() != asset['sha256']:
        raise ValueError('cached digest mismatch')
    facts = {'format': asset['format']}
    if asset['validation']['technical'] == 'valid_wav':
        with wave.open(io.BytesIO(data), 'rb') as stream:
            facts.update(sample_rate=stream.getframerate(), channels=stream.getnchannels())
    return facts


def procedural(need):
    # Only the existing exact material recipe API is supported. In particular do
    # not reuse its downstream wood->aged_surface or generic plastic fallbacks.
    if (need['category'] != 'material' or any(need[key] for key in ('actions', 'tags', 'scene_types'))
            or not matches_technical({'engine': 'blender', 'units': 'metres'}, need)):
        return None
    from phase12b.realism import material_recipe
    try:
        recipe = material_recipe(need['subcategory'])
    except KeyError:
        return None
    return dict(executor='phase12b.realism.material_recipe', args=[need['subcategory']],
                recipe=recipe, executed=False, validation='recipe_only_not_blender_validated')


def select(catalog, need, *, discovery=None, limit=5):
    """Validated local -> exact existing recipe -> opt-in discovery proposal -> missing.

    A procedural or discovery result is NOT a validated asset or production import
    authority. Discovery is a request for later authorization, not an operation.
    """
    need = normalize_need(need)
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('invalid selection limit')
    result = dict(status='missing', assets=[], procedural=None, discovery=None, missing=MISSING)
    if requests_music(need['subcategory'], *need['actions'], *need['tags'], *need['scene_types']):
        return result
    proposal = None
    if discovery is not None:
        proposal = discovery_proposal(discovery)  # canonical existing schema/music/budget rules
        keywords = {word.casefold() for word in proposal['request']['keywords']}
        required = {need['subcategory'], *need['actions'], *need['tags'], *need['scene_types']}
        if (proposal['request']['asset_type'] != TYPES[need['category']] or keywords != required
                or 'format' in need['technical'] and
                proposal['request']['target_format'] != need['technical']['format']):
            raise ValueError('discovery does not describe selection need')
    ranked = []
    for original in catalog.document()['assets']:
        if (not matches_semantics(original, need) or requests_music(
                original['name'], original['subcategory'], *original['tags'], *original['keywords'],
                *original.get('narrative_actions', []))):
            continue
        try:
            asset = catalog._eligible(original)
            if asset is None or not matches_technical(local_facts(catalog, asset), need):
                continue
        except (ValueError, OSError, KeyError, TypeError, wave.Error, EOFError):
            continue
        ranked.append(((asset['performance_cost'], asset['size'], asset['id']), asset))
    if ranked:
        result.update(status='available', assets=[a for _, a in sorted(ranked)[:limit]], missing=None)
        return result
    recipe = procedural(need)
    if recipe:
        result.update(status='procedural', procedural=recipe, missing=None)
    elif proposal:
        # Carry technical constraints through for the future validator; discovery
        # metadata never establishes that these requirements have been satisfied.
        proposal['selection_need'] = copy.deepcopy(need)
        result.update(status='discovery_proposed', discovery=proposal, missing=None)
    return result
