#!/usr/bin/env python3
"""Desired Panel CAS contract model. MOCK ONLY: not evidence of Remnawave support."""
from __future__ import annotations
import copy
import unittest

class RevisionConflict(Exception):
    pass

class ContractAccurateMockPanel:
    def __init__(self, initial):
        self._templates = copy.deepcopy(initial)
        self._revisions = {key: 1 for key in initial}
    def get(self, template_id):
        return copy.deepcopy(self._templates[template_id]), f'"v{self._revisions[template_id]}"'
    def patch_if_match(self, template_id, expected_revision, payload):
        current = f'"v{self._revisions[template_id]}"'
        if expected_revision != current:
            raise RevisionConflict(f'stale revision: expected {expected_revision}, current {current}')
        self._templates[template_id].update(copy.deepcopy(payload))
        self._revisions[template_id] += 1
        return f'"v{self._revisions[template_id]}"'

class PanelConcurrencyContractTests(unittest.TestCase):
    def setUp(self):
        self.panel = ContractAccurateMockPanel({'template-1': {'rules': ['baseline']}})
    def test_two_independent_clients_stale_revision_rejected(self):
        _a, rev_a = self.panel.get('template-1')
        _b, rev_b = self.panel.get('template-1')
        self.assertEqual(rev_a, rev_b)
        rev_2 = self.panel.patch_if_match('template-1', rev_a, {'rules': ['client-a']})
        self.assertNotEqual(rev_2, rev_a)
        with self.assertRaises(RevisionConflict):
            self.panel.patch_if_match('template-1', rev_b, {'rules': ['client-b']})
        observed, current = self.panel.get('template-1')
        self.assertEqual(observed['rules'], ['client-a'])
        self.assertEqual(current, rev_2)
    def test_retry_re_reads_and_replans(self):
        _old, stale = self.panel.get('template-1')
        self.panel.patch_if_match('template-1', stale, {'rules': ['administrator']})
        with self.assertRaises(RevisionConflict):
            self.panel.patch_if_match('template-1', stale, {'rules': ['stale-client']})
        current, fresh = self.panel.get('template-1')
        self.assertEqual(current['rules'], ['administrator'])
        self.panel.patch_if_match('template-1', fresh, {'rules': ['replanned-client']})
        self.assertEqual(self.panel.get('template-1')[0]['rules'], ['replanned-client'])
    def test_recovery_refuses_admin_revision(self):
        _before, revision = self.panel.get('template-1')
        after_revision = self.panel.patch_if_match('template-1', revision, {'rules': ['transaction-after']})
        self.panel.patch_if_match('template-1', after_revision, {'rules': ['administrator-edit']})
        with self.assertRaises(RevisionConflict):
            self.panel.patch_if_match('template-1', after_revision, {'rules': ['transaction-before']})
        self.assertEqual(self.panel.get('template-1')[0]['rules'], ['administrator-edit'])
    def test_compensation_requires_operation_after_revision(self):
        _before, before_revision = self.panel.get('template-1')
        after_revision = self.panel.patch_if_match('template-1', before_revision, {'rules': ['after']})
        self.panel.patch_if_match('template-1', after_revision, {'rules': ['third-party']})
        with self.assertRaises(RevisionConflict):
            self.panel.patch_if_match('template-1', after_revision, {'rules': ['before']})
    def test_multitemplate_per_resource_cas_is_not_atomic(self):
        panel = ContractAccurateMockPanel({'a': {'value': 'a0'}, 'b': {'value': 'b0'}})
        _a, rev_a = panel.get('a')
        _b, rev_b = panel.get('b')
        panel.patch_if_match('a', rev_a, {'value': 'a1'})
        _b2, operator_revision = panel.get('b')
        panel.patch_if_match('b', operator_revision, {'value': 'operator-b'})
        with self.assertRaises(RevisionConflict):
            panel.patch_if_match('b', rev_b, {'value': 'b1'})
        self.assertEqual(panel.get('a')[0]['value'], 'a1')
        self.assertEqual(panel.get('b')[0]['value'], 'operator-b')

if __name__ == '__main__':
    unittest.main(verbosity=2)
