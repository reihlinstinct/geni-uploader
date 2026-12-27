"""Synthetic exact birth dates, no real people or live calls."""
import copy
import json
import urllib.parse

import pytest

from geni_uploader.core import geni_union_child_model as legacy
from geni_uploader.core import primary_union_birth_model as m
from geni_uploader.core.people import Blocked
from geni_uploader.runners import geni_union_child_create as transport
from geni_uploader.runners import one_time_parent_pilot as wire
from geni_uploader.runners import primary_union_child_create as primary
from tests import test_primary_union_child_create as fixture
from tests.test_geni_protected_household import ModelIO
from tests.test_guarded_family_additions import Store


def plan():
    c = fixture.old.plan()
    for e in c['entries']:
        e['payload']['birth'] = {'date': {'year': 2004, 'month': 2, 'day': 29}}
    return c


@pytest.mark.parametrize('birth', [None, {}, {'date': {}}, {'date': {'year': True, 'month': 2, 'day': 1}},
    {'date': {'year': 2003, 'month': 2, 'day': 29}},
    {'date': {'year': 2004, 'month': 2, 'day': 29, 'circa': True}},
    {'date': {'year': 0, 'month': 2, 'day': 1}},
    {'date': {'year': '2004', 'month': 2, 'day': 29}},
    {'date': {'year': 2004, 'month': 2, 'day': 29}, 'location': {}}])
def test_bad_birth_rejected(birth):
    c = plan(); c['entries'][0]['payload']['birth'] = birth
    with pytest.raises(Blocked): m.plan(c)


def test_legacy_remains_rejecting_and_no_date_markers_identical():
    with pytest.raises(Blocked): legacy.plan(plan())
    c = fixture.old.plan()
    assert m.plan(c) == legacy.plan(c)
    assert m.shared_model.marker(c, c['entries'][0]) == legacy.shared_model.marker(c, c['entries'][0])


@pytest.mark.parametrize("bad_birth", [False, True])
def test_actual_primary_wrapper_full_source_birth_wire_and_semantic_proofs(tmp_path, monkeypatch, bad_birth):
    c = plan(); e = fixture.environment(c, tmp_path)
    _, sealed, _, _ = fixture.prepare(monkeypatch, c)
    calls = []; model = ModelIO(c); original_profile = model.get_profile
    def profile(node):
        result = original_profile(node)
        if 'birth' in result:
            date = result['birth']['date']
            if bad_birth: date['day'] = 28
            result['birth'] = {'name': 'ZZ Birth', 'date': dict(date, formatted_date='ZZ display', circa=False)}
        return result
    model.get_profile = profile
    v = transport.ScopedVendor('ZZ-primary-token', c, model=m, fields=transport.FIELDS + ',birth')
    def request(method, route, body=None):
        v.admit_vendor(method, route); calls.append((method, route, copy.deepcopy(body)))
        if method == 'POST':
            encoded = urllib.parse.parse_qs(wire.vendor_create_bytes(body).decode())
            assert encoded['birth[date][year]'] == ['2004']
            assert encoded['birth[date][month]'] == ['2']
            assert encoded['birth[date][day]'] == ['29']
            body = copy.deepcopy(body)
            body['birth']['date'] = {k: int(x) for k, x in body['birth']['date'].items()}
            return model.add(c['anchor'], c['mode'], body)
        node = route.split('/api/')[1].split('?')[0].split('/')[0]
        if '/immediate-family?' in route: return model.get_family(node)
        if '/union-' in route: return model.get_union(node)
        assert ',birth&only_ids=true' in route
        return model.get_profile(node)
    v.request = request
    monkeypatch.setattr(primary, 'ScopedVendor', lambda *_: v)
    assert primary.execute(e, fixture.github, clock=lambda: 200) is (not bad_birth)
    assert len(model.posts) == (1 if bad_birth else 2) and v.pending is bad_birth
    assert json.loads(sealed[-1])['phase'] == ('STOPPED' if bad_birth else 'VERIFIED')


@pytest.mark.parametrize('mutate', [lambda d: d.pop('day'), lambda d: d.update(day=28),
    lambda d: d.update(circa=True), lambda d: d.update(range='before'),
    lambda d: d.update(end_year=2005), lambda d: d.update(year='2004'),
    lambda d: d.update(month=True)])
def test_missing_or_changed_birth_stops_before_second_post(mutate):
    c = plan(); model = ModelIO(c); old = model.get_profile
    def get(node):
        a = old(node)
        if 'birth' in a: mutate(a['birth']['date'])
        return a
    model.get_profile = get
    r = m.execute(c, model, Store(), lambda _: b'ZZ-cipher', lambda: 200)
    assert r['phase'] == 'STOPPED' and len(model.posts) == 1


def test_primary_factory_opt_in_legacy_factory_rejects_and_fields_requested():
    c = plan()
    with pytest.raises(Blocked): transport.ScopedVendor('ZZ-token-123', c)
    v = primary.ScopedVendor('ZZ-token-123', c)
    assert v.model is m and v.fields.endswith(',birth')
