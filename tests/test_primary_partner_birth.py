"""Synthetic partner birth dates, no real people, credentials or network."""
import copy
import json
import urllib.parse

import pytest

from geni_uploader.core import geni_protected_household_model as legacy
from geni_uploader.core import primary_partner_birth_model as model
from geni_uploader.core.people import Blocked
from geni_uploader.runners import geni_protected_household_create as transport
from geni_uploader.runners import one_time_parent_pilot as wire
from geni_uploader.runners import primary_household_create as primary
from tests import test_primary_household_create as fixture
from tests.test_geni_protected_household import ModelIO


def plan():
    c = fixture.old.plan('partner')
    c['entries'][0]['payload']['birth'] = {'date': {'year': 2004, 'month': 2, 'day': 29}}
    return c


@pytest.mark.parametrize('birth', [None, {}, {'date': {}},
    {'date': {'year': True, 'month': 2, 'day': 1}},
    {'date': {'year': 2003, 'month': 2, 'day': 29}},
    {'date': {'year': 2004, 'month': 2, 'day': 29, 'circa': True}},
    {'date': {'year': 0, 'month': 2, 'day': 1}},
    {'date': {'year': '2004', 'month': 2, 'day': 29}},
    {'date': {'year': 2004, 'month': 2, 'day': 29}, 'location': {}}])
def test_bad_birth_rejected(birth):
    c = plan(); c['entries'][0]['payload']['birth'] = birth
    with pytest.raises(Blocked): model.plan(c)


def test_legacy_and_child_defaults_remain_date_rejecting():
    with pytest.raises(Blocked): legacy.plan(plan())
    with pytest.raises(Blocked): transport.ScopedVendor('ZZ-token-123', plan())
    c = fixture.old.plan('child'); c['entries'][0]['payload']['birth'] = plan()['entries'][0]['payload']['birth']
    with pytest.raises(Blocked): model.plan(c)
    for mode in ('child', 'partner'):
        c = fixture.old.plan(mode)
        assert model.plan(c) == legacy.plan(c)
        assert model.marker(c, c['entries'][0]) == legacy.marker(c, c['entries'][0])
        assert primary.ScopedVendor('ZZ-token-123', c).fields == transport.FIELDS


@pytest.mark.parametrize('mutate', [None, lambda d: d.pop('day'), lambda d: d.update(day=28),
    lambda d: d.update(circa=True), lambda d: d.update(range='before'),
    lambda d: d.update(end_year=2005), lambda d: d.update(year='2004'),
    lambda d: d.update(month=True)])
def test_actual_primary_partner_wire_raw_ack_and_semantic_proofs(tmp_path, monkeypatch, mutate):
    c = plan(); env = fixture.environment(c, tmp_path)
    factory = primary.ScopedVendor
    _, sealed, _, stores = fixture.prepare(monkeypatch, c)
    calls = []; fake = ModelIO(c); original_profile = fake.get_profile
    def profile(node):
        actual = original_profile(node)
        if 'birth' in actual:
            date = actual['birth']['date']
            if mutate: mutate(date)
            actual['birth'] = {'name': 'ZZ Birth', 'date': dict(date, formatted_date='ZZ display')}
        return actual
    fake.get_profile = profile
    vendor = factory('ZZ-primary-token', c)
    def request(method, route, body=None):
        vendor.admit_vendor(method, route); calls.append((method, route, copy.deepcopy(body)))
        if method == 'POST':
            encoded = urllib.parse.parse_qs(wire.vendor_create_bytes(body).decode())
            assert encoded['birth[date][year]'] == ['2004']
            assert encoded['birth[date][month]'] == ['2']
            assert encoded['birth[date][day]'] == ['29']
            assert route == '/api/' + c['anchor'] + '/add-partner'
            body = copy.deepcopy(body)
            body['birth']['date'] = {k: int(v) for k, v in body['birth']['date'].items()}
            return fake.add(c['anchor'], 'partner', body)
        node = route.split('/api/')[1].split('?')[0].split('/')[0]
        if '/immediate-family?' in route: return fake.get_family(node)
        if '/union-' in route: return fake.get_union(node)
        assert ',birth&only_ids=true' in route
        return fake.get_profile(node)
    vendor.request = request
    monkeypatch.setattr(primary, 'ScopedVendor', lambda *_: vendor)
    assert primary.execute(env, fixture.github, clock=lambda: 200) is (mutate is None)
    assert len(fake.posts) == 1 and vendor.pending is (mutate is not None)
    evidence = [json.loads(x) for x in sealed if x.startswith(b'{')]
    assert any(x['phase'] == 'ACK_RAW_UNINTERPRETED' for x in evidence)
    assert evidence[-1]['phase'] == ('VERIFIED' if mutate is None else 'STOPPED')
    if mutate is None:
        assert stores[0].events == ['before', 'consume', 'ack', 'final']
        assert vendor.target == fake.target and vendor.target not in c['family']
        assert not vendor.pending


def test_raw_ack_saved_before_invalid_id_interpretation(monkeypatch):
    c = plan(); monkeypatch.setattr(transport.time, 'time', lambda: 200)
    vendor = primary.ScopedVendor('ZZ-token-123', c)
    events = []
    def request(method, route, body=None):
        vendor.admit_vendor(method, route)
        return {'id': 'union-980004', 'birth': {'date': {'year': 2004}}}
    vendor.request = request
    io = transport.IO(vendor, evidence=events.append)
    with pytest.raises(Blocked): io.add(c['anchor'], 'partner', model.vendor_payload(c['entries'][0]['payload']))
    assert events[0]['phase'] == 'ACK_RAW_UNINTERPRETED'
    assert events[0]['value']['id'] == 'union-980004'
    assert vendor.pending and vendor.post_count == 1 and not vendor.created


def test_date_changes_marker_but_no_date_marker_stays_same():
    c = plan(); changed = copy.deepcopy(c)
    changed['entries'][0]['payload']['birth']['date']['day'] = 28
    assert model.marker(c, c['entries'][0]) != model.marker(changed, changed['entries'][0])


def test_deceased_only_in_primary_models():
    c = plan(); c['entries'][0]['payload']['is_alive'] = False
    with pytest.raises(Blocked): legacy.plan(c)
    assert model.plan(c)['entries'][0]['payload']['is_alive'] is False
    assert model.vendor_payload(c['entries'][0]['payload'])['is_alive'] is False


def test_deceased_never_public_and_must_be_bool():
    for bad in ({'is_alive': None}, {'is_alive': 0}, {'public': True, 'is_alive': False}):
        c = plan(); c['entries'][0]['payload'].update(bad)
        with pytest.raises(Blocked): model.plan(c)


def test_deceased_rejected_in_child_mode_of_partner_model():
    c = fixture.old.plan('child'); c['entries'][0]['payload']['is_alive'] = False
    with pytest.raises(Blocked): model.plan(c)
    with pytest.raises(Blocked): primary.core.plan(c)


def death_plan():
    c = plan()
    c['entries'][0]['payload']['is_alive'] = False
    c['entries'][0]['payload']['death'] = {'date': {'year': 2012, 'month': 5, 'day': 15}}
    return c


@pytest.mark.parametrize('death', [None, {}, {'date': {}},
    {'date': {'year': True, 'month': 5, 'day': 15}},
    {'date': {'year': 2011, 'month': 2, 'day': 29}},
    {'date': {'year': 2012, 'month': 5, 'day': 15, 'circa': True}},
    {'date': {'year': 0, 'month': 5, 'day': 15}},
    {'date': {'year': '2012', 'month': 5, 'day': 15}},
    {'date': {'year': 2012, 'month': 5, 'day': 15}, 'location': {}}])
def test_bad_death_rejected(death):
    c = death_plan(); c['entries'][0]['payload']['death'] = death
    with pytest.raises(Blocked): model.plan(c)


def test_legacy_and_child_defaults_remain_death_rejecting():
    with pytest.raises(Blocked): legacy.plan(death_plan())
    with pytest.raises(Blocked): transport.ScopedVendor('ZZ-token-123', death_plan())
    c = fixture.old.plan('child'); c['entries'][0]['payload']['death'] = death_plan()['entries'][0]['payload']['death']
    with pytest.raises(Blocked): model.plan(c)


@pytest.mark.parametrize('mutate', [None, lambda d: d.pop('day'), lambda d: d.update(day=16),
    lambda d: d.update(circa=True), lambda d: d.update(range='after'),
    lambda d: d.update(end_year=2013), lambda d: d.update(year='2012'),
    lambda d: d.update(month=True)])
def test_actual_primary_partner_death_wire_and_semantic_proofs(tmp_path, monkeypatch, mutate):
    c = death_plan(); env = fixture.environment(c, tmp_path)
    factory = primary.ScopedVendor
    _, sealed, _, stores = fixture.prepare(monkeypatch, c)
    calls = []; fake = ModelIO(c); original_profile = fake.get_profile
    def profile(node):
        actual = original_profile(node)
        if 'death' in actual:
            date = actual['death']['date']
            if mutate: mutate(date)
            actual['death'] = {'name': 'ZZ Death', 'date': dict(date, formatted_date='ZZ display')}
        return actual
    fake.get_profile = profile
    vendor = factory('ZZ-primary-token', c)
    assert vendor.fields.endswith(',death')
    def request(method, route, body=None):
        vendor.admit_vendor(method, route); calls.append((method, route, copy.deepcopy(body)))
        if method == 'POST':
            encoded = urllib.parse.parse_qs(wire.vendor_create_bytes(body).decode())
            assert encoded['death[date][year]'] == ['2012']
            assert encoded['death[date][month]'] == ['5']
            assert encoded['death[date][day]'] == ['15']
            assert encoded['birth[date][year]'] == ['2004']
            assert route == '/api/' + c['anchor'] + '/add-partner'
            body = copy.deepcopy(body)
            for event in ('birth', 'death'):
                body[event]['date'] = {k: int(v) for k, v in body[event]['date'].items()}
            return fake.add(c['anchor'], 'partner', body)
        node = route.split('/api/')[1].split('?')[0].split('/')[0]
        if '/immediate-family?' in route: return fake.get_family(node)
        if '/union-' in route: return fake.get_union(node)
        assert ',death&only_ids=true' in route
        return fake.get_profile(node)
    vendor.request = request
    monkeypatch.setattr(primary, 'ScopedVendor', lambda *_: vendor)
    assert primary.execute(env, fixture.github, clock=lambda: 200) is (mutate is None)
    assert len(fake.posts) == 1 and vendor.pending is (mutate is not None)
    evidence = [json.loads(x) for x in sealed if x.startswith(b'{')]
    assert evidence[-1]['phase'] == ('VERIFIED' if mutate is None else 'STOPPED')
    if mutate is None:
        assert stores[0].events == ['before', 'consume', 'ack', 'final']


def test_death_changes_marker_but_living_payload_marker_stays_same():
    c = death_plan(); changed = copy.deepcopy(c)
    changed['entries'][0]['payload']['death']['date']['day'] = 16
    assert model.marker(c, c['entries'][0]) != model.marker(changed, changed['entries'][0])
    living = copy.deepcopy(c); living['entries'][0]['payload'].pop('death')
    living['entries'][0]['payload']['is_alive'] = True
    assert model.marker(living, living['entries'][0]) == model.marker(plan(), plan()['entries'][0])
