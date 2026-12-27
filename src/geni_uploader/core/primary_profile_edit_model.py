"""Primary profile edit + parent-pair model. Injected effects only, no transport."""
import copy
import datetime
import re
import unicodedata

import geni_uploader.core.geni_protected_household_model as household
import geni_uploader.runners.bounded_parent_addition as shared
from geni_uploader.core.people import exact, require, text
from geni_uploader.runners.one_time_parent_pilot import merge_clear

EDIT_FIELDS = ('about_me', 'birth', 'death')
LOCATION_KEYS = ('place_name', 'city', 'county', 'state', 'country')
OPS = ('update_basics', 'add_parent')


def about_text(value):
    """One bilingual multiline about_me string; control characters except newline stay out."""
    require(type(value) is str and 10 <= len(value) <= 4000
            and unicodedata.normalize('NFC', value) == value
            and not any(unicodedata.category(c).startswith('C') and c != '\n' for c in value)
            and re.search('[א-ת]', value) and re.search('[A-Za-z]', value))
    return value


def event(value):
    """Exact date (year-only or full Gregorian) and/or a small text location. No circa/range."""
    require(type(value) is dict and 1 <= len(value) <= 2 and set(value) <= {'date', 'location'})
    if 'date' in value:
        date = value['date']
        require(type(date) is dict and set(date) in ({'year'}, {'day', 'month', 'year'}))
        require(all(type(leaf) is int for leaf in date.values()))
        if set(date) == {'year'}:
            require(1 <= date['year'] <= 9999)
        else:
            try:
                datetime.date(date['year'], date['month'], date['day'])
            except (ValueError, OverflowError):
                require(False)
    if 'location' in value:
        location = value['location']
        require(type(location) is dict and 1 <= len(location) <= len(LOCATION_KEYS)
                and set(location) <= set(LOCATION_KEYS))
        for leaf in location.values():
            text(leaf)
    return copy.deepcopy(value)


def edit_payload(value):
    """A non-empty subset of about_me/birth/death for one existing private profile."""
    require(type(value) is dict and 1 <= len(value) <= len(EDIT_FIELDS)
            and set(value) <= set(EDIT_FIELDS))
    if 'about_me' in value:
        about_text(value['about_me'])
    for key in ('birth', 'death'):
        if key in value:
            event(value[key])
    return copy.deepcopy(value)


def graph_spec(value):
    require(type(value) is dict and len(value) <= 4)
    for union, members in value.items():
        shared.union_id(union)
        require(type(members) is dict and 1 <= len(members) <= 20)
        for node, role in members.items():
            shared.profile_id(node)
            require(role in ('child', 'partner'))
        require(1 <= list(members.values()).count('partner') <= 2)
    return copy.deepcopy(value)


def plan(value):
    exact(value, ('schema', 'owner', 'expect_name', 'profiles', 'family', 'external_edges',
                  'entries', 'expires_at', 'allow_unknown_merge', 'accept_hidden_duplicate_risk',
                  'accept_private_create_risk', 'accept_union_selection_risk'))
    require(type(value['schema']) is int and value['schema'] == 1)
    shared.profile_id(value['owner'])
    require(type(value['expect_name']) is str and 2 <= len(value['expect_name'].split()) <= 8)
    require(type(value['expires_at']) is int and 0 < value['expires_at'] < 2**40)
    require(type(value['allow_unknown_merge']) is bool)
    for key in ('accept_hidden_duplicate_risk', 'accept_private_create_risk',
                'accept_union_selection_risk'):
        require(value[key] is True)
    family = graph_spec(value['family'])
    members = {node for m in family.values() for node in m}
    entries = value['entries']
    require(type(entries) is list and 1 <= len(entries) <= 6)
    keys, targets, parents, roots = set(), set(), {}, set()
    for entry in entries:
        require(type(entry) is dict and type(entry.get('key')) is str
                and re.fullmatch(r'[a-z][a-z0-9-]{1,48}', entry['key']) is not None
                and entry['key'] not in keys)
        keys.add(entry['key'])
        if entry.get('op') == 'update_basics':
            exact(entry, ('key', 'op', 'target', 'payload'))
            shared.profile_id(entry['target'])
            edit_payload(entry['payload'])
            targets.add(entry['target'])
        else:
            require(entry.get('op') == 'add_parent')
            exact(entry, ('key', 'op', 'anchor', 'payload', 'parent_union'))
            shared.profile_id(entry['anchor'])
            require(entry['anchor'] in members and entry['anchor'] != value['owner'])
            body = shared.parent_payload(entry['payload'])
            # Unknown life status stays out of primary creates.
            require(type(body['is_alive']) is bool)
            link = entry['parent_union']
            if link is None:
                require(entry['anchor'] not in roots)
                roots.add(entry['anchor'])
                # A root parent pair starts only when no parent union exists yet.
                require(not any(m.get(entry['anchor']) == 'child' for m in family.values()))
            else:
                exact(link, ('from_entry',))
                require(type(link['from_entry']) is str and link['from_entry'] in parents
                        and parents[link['from_entry']]['anchor'] == entry['anchor']
                        and parents[link['from_entry']]['parent_union'] is None
                        and parents[link['from_entry']]['payload']['gender'] != body['gender'])
            parents[entry['key']] = entry
    require(value['owner'] not in targets)
    require(type(value['profiles']) is dict
            and set(value['profiles']) == members | targets | {value['owner']}
            and len(value['profiles']) <= 24)
    for node, body in value['profiles'].items():
        shared.profile_id(node)
        household.existing_payload(body)
    anchors = {entry['anchor'] for entry in parents.values()}
    require(type(value['external_edges']) is dict
            and set(value['external_edges']) <= members - anchors)
    for edges in value['external_edges'].values():
        require(type(edges) is dict and len(edges) <= 4)
        for union, role in edges.items():
            shared.union_id(union)
            require(union not in family and role in ('child', 'partner'))
    return copy.deepcopy(value)


def marker(c, entry):
    """Stable across windows and package revisions; a consumed operation stays consumed."""
    return 'primary-profile-edit-consumed-v1-' + shared.digest({
        'owner': c['owner'], 'op': entry['op'], 'key': entry['key'],
        'target': entry.get('target') or entry.get('anchor'), 'payload': entry['payload']})


def vendor_edit_payload(value):
    return edit_payload(value)


def vendor_parent_payload(value):
    return shared.vendor_parent_payload(value)


def check_event(actual, expected):
    """Strict readback: exact sent values, no approximation or range qualifiers."""
    require(type(actual) is dict and 'error' not in actual)
    if 'date' in expected:
        date = actual.get('date')
        require(type(date) is dict)
        for key, leaf in expected['date'].items():
            require(type(date.get(key)) is int and date[key] == leaf)
        require(date.get('circa', False) is False and date.get('range', '') == ''
                and not any(k in date for k in ('end_day', 'end_month', 'end_year', 'end_circa')))
    else:
        require(actual.get('date') in (None, {}))
    if 'location' in expected:
        location = actual.get('location')
        require(type(location) is dict)
        for key, leaf in expected['location'].items():
            require(location.get(key) == leaf)
    else:
        require(actual.get('location') in (None, {}))


def update_check(actual, expected, target, allow_unknown):
    require(type(actual) is dict and actual.get('id') == target and 'error' not in actual)
    merge_clear(actual, allow_unknown)
    require(actual.get('public') is False and actual.get('claimed') is False)
    leaf = edit_payload(expected)
    if 'about_me' in leaf:
        require(actual.get('about_me') == leaf['about_me'])
    for key in ('birth', 'death'):
        if key in leaf:
            check_event(actual.get(key), leaf[key])


def execute(value, io, store, save, clock):
    """Sequential exact ops. One pending send at a time; no retry or repair."""
    c = plan(value)
    graph = copy.deepcopy(c['family'])
    resolved_unions, resolved_parents = {}, {}
    known = set(c['profiles'])
    r = {'schema': 1, 'mode': 'primary_profile_edit', 'phase': 'STOPPED', 'stage': 'preflight',
         'items': [], 'responses': [], 'retry_allowed': False,
         'full_visibility': 'UNPROVED', 'merges': False}

    def now():
        require(clock() < c['expires_at'])

    def read(kind, node):
        now()
        r['stage'] = 'read_' + kind
        actual = getattr(io, 'get_' + kind)(node)
        r['responses'].append({'kind': kind, 'target': node, 'value': actual})
        save(copy.deepcopy(r))
        return actual

    try:
        owner = read('profile', 'profile')
        require(owner.get('id') == c['owner'])
        merge_clear(owner, c['allow_unknown_merge'])
        name = ' '.join(owner.get(k, '') for k in ('first_name', 'middle_name', 'last_name'))
        require(all(w.casefold() in name.casefold().split() for w in c['expect_name'].split()))
        for node, body in c['profiles'].items():
            household.profile_check(read('profile', node), body, node, c['allow_unknown_merge'])
        anchors = []
        for entry in c['entries']:
            if entry['op'] == 'add_parent' and entry['anchor'] not in anchors:
                anchors.append(entry['anchor'])
        for anchor in anchors:
            shared.graph_check(read('family', anchor), anchor, graph,
                               external_edges=c['external_edges'])
        for union in graph:
            household.union_check(read('union', union), union, graph[union], False)
        for entry in c['entries']:
            if entry['op'] == 'update_basics':
                # Never overwrite: every field to be written must still be empty.
                actual = read('profile', entry['target'])
                require(all(not actual.get(field) for field in entry['payload']))
            else:
                # Recheck the anchor graph immediately before consumption/send.
                shared.graph_check(read('family', entry['anchor']), entry['anchor'], graph,
                                   external_edges=c['external_edges'])
            item = {'key': entry['key'], 'op': entry['op'], 'marker': marker(c, entry),
                    'phase': 'NOT_SENT'}
            r['items'].append(item)
            now(); r['stage'] = 'before'
            store.receipt(item['marker'], 'before', save(copy.deepcopy(r)))
            now(); r['stage'] = 'consume'
            store.consume(item['marker'])
            now(); r['stage'], item['phase'] = 'send', 'UNCERTAIN'
            if entry['op'] == 'update_basics':
                actual = io.update_basics(entry['target'], vendor_edit_payload(entry['payload']))
                item['update_response'] = actual
                require(type(actual) is dict and 'error' not in actual)
                if 'id' in actual:
                    require(actual['id'] == entry['target'])
                affected = entry['target']
            else:
                actual = io.add_parent(entry['anchor'], vendor_parent_payload(entry['payload']))
                item['create_response'] = actual
                require(type(actual) is dict and 'error' not in actual)
                affected = actual.get('id')
                shared.profile_id(affected)
                require(affected not in known)
            item.update(id=affected, phase='ACKNOWLEDGED_NOT_VERIFIED')
            now(); r['stage'] = 'ack'
            store.receipt(item['marker'], 'ack', save(copy.deepcopy(r)))
            if entry['op'] == 'update_basics':
                update_check(read('profile', affected), entry['payload'], affected,
                             c['allow_unknown_merge'])
            else:
                shared.profile_check(read('profile', affected), entry['payload'], affected,
                                     c['allow_unknown_merge'], new_parent=True)
                family = read('family', entry['anchor'])
                link = entry['parent_union']
                view = {'family': graph, 'anchor': entry['anchor'],
                        'parent_union': None if link is None else resolved_unions[link['from_entry']],
                        'existing_parent': (None if link is None
                                            else resolved_parents[link['from_entry']]),
                        'external_edges': c['external_edges']}
                target_union, members = shared.parent_union_after(family, view, affected)
                graph[target_union] = members
                resolved_unions[entry['key']] = target_union
                resolved_parents[entry['key']] = affected
                boundary = shared.boundary_edges(
                    {'family': graph, 'external_edges': c['external_edges']}, target_union, members)
                shared.graph_check(read('family', affected), affected, {target_union: members},
                                   external_edges=boundary)
                household.union_check(read('union', target_union), target_union, members, False)
                item['union_id'] = target_union
                known.add(affected)
            # Exact proofs happen before the transport opens another send latch.
            io.verified(entry, affected)
            now(); r['stage'], item['phase'] = 'final', 'VERIFIED'
            store.receipt(item['marker'], 'final', save(copy.deepcopy(r)))
        now(); r.update(phase='VERIFIED', stage='complete')
        save(copy.deepcopy(r))
    except Exception as exc:  # noqa: BLE001 - uncertain effect/storage is terminal, no repair
        r['phase'] = 'STOPPED'
        r['error'] = household.error_class(exc)
        save(copy.deepcopy(r))
    return r
