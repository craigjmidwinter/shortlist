"""Rescore: the generic part, branch weights from profile.preferences.branch_weights.

A branch with no weight in the profile counts 1.0, so with no preferences nothing changes.
"""
from . import ranking


def apply_branch_weight(total, branch, prefs=None):
    """Scale a positive total by the branch weight; a negative total is left as is (a weight must not rescue it)."""
    w = ranking.branch_weight(branch, prefs)
    return total * w if total > 0 else total
