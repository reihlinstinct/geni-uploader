"""Primary-only opt-in exact birth dates. Legacy models stay date-rejecting."""
from geni_uploader.core import geni_union_child_model as base

shared_model = base.shared_model
shared = base.shared
union_check = base.union_check


def plan(value):
    return base.plan(value, allow_birth=True, allow_deceased=True)


def vendor_payload(value):
    return base.vendor_payload(value, allow_birth=True, allow_deceased=True)


def profile_check(actual, expected, target, allow_unknown, *, created=False):
    return base.profile_check(actual, expected, target, allow_unknown,
                              created=created, allow_birth=True, allow_deceased=True)


def execute(value, io, store, save, clock):
    return base.execute(value, io, store, save, clock, allow_birth=True, allow_deceased=True)
