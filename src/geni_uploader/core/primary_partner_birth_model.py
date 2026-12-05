"""Primary-only exact partner birth dates. Legacy and child defaults stay date-rejecting."""
from geni_uploader.core import geni_protected_household_model as base

shared = base.shared
union_check = base.union_check
marker = base.marker


def plan(value):
    partner = value.get('mode') == 'partner'
    return base.plan(value, allow_birth=partner, allow_deceased=partner)


def vendor_payload(value):
    return base.vendor_payload(value, allow_birth=True, allow_deceased=True)


def profile_check(actual, expected, target, allow_unknown, *, created=False):
    return base.profile_check(actual, expected, target, allow_unknown,
                              created=created, allow_birth=True, allow_deceased=True)


def execute(value, io, store, save, clock):
    partner = value.get('mode') == 'partner'
    return base.execute(value, io, store, save, clock,
                        allow_birth=partner, allow_deceased=partner)
