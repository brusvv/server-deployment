# Routing list inputs

This directory is intentionally not populated with guessed or reduced data.

The profile templates reference service lists, RU domain/IP datasets, manually
reviewed RU exceptions and the exact curated router list. These must be migrated
from the reviewed source archive or generated from a pinned, validated upstream
dataset in a later Routing & Protection increment.

A profile cannot pass strict validation until all referenced files exist,
contain valid entries and are non-empty. This fail-closed behavior is deliberate.
