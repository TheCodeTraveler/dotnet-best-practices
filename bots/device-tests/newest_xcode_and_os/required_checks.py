"""Reads which checks the base branch requires, and what it asks of an approval and a merge."""
from __future__ import annotations

import urllib.parse
from typing import Any, Dict, List

from .errors import GitHubApiError


def read_branch_rules(github: Any, base: str) -> Dict[str, Any]:
    path = '/repos/%s/rules/branches/%s' % (github.repo, urllib.parse.quote(base, safe=''))
    try:
        rules = github.paginate(path)
    except GitHubApiError as error:
        return {'status': 'error', 'error': str(error), 'base': base}
    required_checks: List[str] = []
    require_last_push_approval = False
    dismiss_stale_reviews_on_push = False
    require_code_owner_review = False
    names_reviewers = False
    required_approving_review_count = 0
    allows_squash_merges = True
    for rule in rules:
        parameters = rule.get('parameters') or {}
        if rule.get('type') == 'required_status_checks':
            for check in parameters.get('required_status_checks') or []:
                context = check.get('context')
                if context and context not in required_checks:
                    required_checks.append(context)
        elif rule.get('type') == 'pull_request':
            require_last_push_approval = require_last_push_approval or bool(parameters.get('require_last_push_approval'))
            dismiss_stale_reviews_on_push = dismiss_stale_reviews_on_push or bool(parameters.get('dismiss_stale_reviews_on_push'))
            require_code_owner_review = require_code_owner_review or bool(parameters.get('require_code_owner_review'))
            names_reviewers = names_reviewers or bool(parameters.get('required_reviewers'))
            allows_squash_merges = allows_squash_merges and 'squash' in (parameters.get('allowed_merge_methods') or ['squash'])
            required_approving_review_count = max(required_approving_review_count,
                                                  int(parameters.get('required_approving_review_count') or 0))
    return {'status': 'ok', 'base': base, 'required_checks': required_checks,
            'require_last_push_approval': require_last_push_approval,
            'dismiss_stale_reviews_on_push': dismiss_stale_reviews_on_push,
            'require_code_owner_review': require_code_owner_review,
            'names_reviewers': names_reviewers,
            'required_approving_review_count': required_approving_review_count,
            'allows_squash_merges': allows_squash_merges}


def asks_for_an_approval(rules: Dict[str, Any]) -> bool:
    return rules['required_approving_review_count'] >= 1 or rules['require_last_push_approval']


def asks_for_a_persons_approval(rules: Dict[str, Any]) -> bool:
    """GitHub Actions gives one approval, and it is never a code owner or in a team."""
    return rules['required_approving_review_count'] >= 2 or rules['require_code_owner_review'] or rules['names_reviewers']


def drops_approvals_after_a_push(rules: Dict[str, Any]) -> bool:
    return rules['require_last_push_approval'] or rules['dismiss_stale_reviews_on_push']
