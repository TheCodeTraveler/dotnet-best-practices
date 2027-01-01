"""Reads which checks the base branch requires, and what it asks of an approval."""
from __future__ import annotations

import urllib.parse
from typing import Any, Dict, List

from .errors import GitHubApiError


def read_branch_rules(github: Any, base: str) -> Dict[str, Any]:
    path = '/repos/%s/rules/branches/%s' % (github.repo, urllib.parse.quote(base, safe=''))
    try:
        rules = github.paginate(path)
    except GitHubApiError as error:
        return {'status': 'error', 'error': str(error), 'base': base, 'required_checks': [],
                'require_last_push_approval': False, 'required_approving_review_count': 0}
    required_checks: List[str] = []
    require_last_push_approval = False
    required_approving_review_count = 0
    for rule in rules:
        parameters = rule.get('parameters') or {}
        if rule.get('type') == 'required_status_checks':
            for check in parameters.get('required_status_checks') or []:
                context = check.get('context')
                if context and context not in required_checks:
                    required_checks.append(context)
        elif rule.get('type') == 'pull_request':
            require_last_push_approval = require_last_push_approval or bool(parameters.get('require_last_push_approval'))
            required_approving_review_count = max(required_approving_review_count,
                                                  int(parameters.get('required_approving_review_count') or 0))
    return {'status': 'ok', 'base': base, 'required_checks': required_checks,
            'require_last_push_approval': require_last_push_approval,
            'required_approving_review_count': required_approving_review_count}
