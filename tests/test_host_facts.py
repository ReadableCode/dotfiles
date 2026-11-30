"""Tests for src/host_facts.py."""

import host_facts


def test_memory_snaps_to_the_installed_size():
    # what the OS reports is a little under or exactly the installed size
    assert host_facts.snap_memory_gb(15.6) == 16
    assert host_facts.snap_memory_gb(62.7) == 64
    # Apple silicon sizes that sit between the usual DIMM totals
    assert host_facts.snap_memory_gb(36.0) == 36
    assert host_facts.snap_memory_gb(18.0) == 18
