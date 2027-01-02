"""The workflow and the action that the device-tests layer gives a repo to run the bot."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from newest_xcode_and_os import commands, issue_for_a_person, markers, pull_request_decision, token_owner

from . import github_expressions

LAYER_GITHUB_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "layers", "device-tests", ".github")
WORKFLOW_PATH = os.path.join(LAYER_GITHUB_FOLDER, "workflows", markers.WORKFLOW_FILE)
WORKFLOW_PATH = os.environ.get("WORKFLOW_FILE_UNDER_TEST", WORKFLOW_PATH)
LOAD_BOT_ACTION = "./.github/actions/load-xcode-and-os-bot"
ACTION_PATH = os.path.join(LAYER_GITHUB_FOLDER, "actions", "load-xcode-and-os-bot", "action.yml")
ACTION_PATH = os.environ.get("ACTION_FILE_UNDER_TEST", ACTION_PATH)

BOT_REPOSITORY_URL = "https://github.com/TheCodeTraveler/dotnet-best-practices"
TOKEN_NAME = markers.TOKEN_SECRET_NAME
DEFAULT_BRANCH_CONDITION = "(github.event_name == 'schedule' || github.ref_name == github.event.repository.default_branch)"
ALLOWED_ACTIONS = {
    "actions/checkout",
    "actions/upload-artifact",
    "actions/download-artifact",
    "peter-evans/create-pull-request",
}
JOB_ORDER = [
    "read-latest-versions",
    "inspect-macos-runner-image",
    "plan-changes",
    "open-or-update-pull-request",
    "update-issue-for-a-person",
]


def read_lines(path: str) -> List[str]:
    with open(path, encoding="utf-8") as file:
        return file.read().split("\n")


def read_workflow_lines() -> List[str]:
    return read_lines(WORKFLOW_PATH)


def find_bounds_of_the_on_block(lines: List[str]) -> Tuple[int, int]:
    start = lines.index("on:") + 1
    end = next(index for index in range(start, len(lines)) if lines[index] and not lines[index].startswith((" ", "#")))
    return start, end


def without_comment(line: str) -> str:
    """Drops a whole-line comment; the workflow has no trailing comment that holds an expression, only the SHA version notes."""
    return "" if line.lstrip().startswith("#") else line


def indentation_of(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def code_lines() -> List[Tuple[int, str]]:
    return [(number, line) for number, line in enumerate(read_workflow_lines(), start=1) if without_comment(line).strip()]


def run_values(lines: Optional[List[str]] = None) -> List[Tuple[int, str]]:
    """Reads every deeper line whatever the first line holds, so no block style hides an expression."""
    lines = read_workflow_lines() if lines is None else lines
    found: List[Tuple[int, str]] = []
    for index, line in enumerate(lines):
        match = re.match(r"^(\s*)(?:-\s+)?run:\s*(.*)$", line)
        if match is None or line.lstrip().startswith("#"):
            continue
        key_indent = indentation_of(line) + (4 if line.lstrip().startswith("-") else 0)
        text = match.group(2)
        following = index + 1
        block: List[str] = []
        while following < len(lines) and (lines[following].strip() == "" or indentation_of(lines[following]) > key_indent):
            block.append(lines[following])
            following += 1
        first_line_is_only_a_block_indicator = re.fullmatch(r"[|>][+-]?[1-9]?[+-]?", text) is not None
        text = "\n".join(block if first_line_is_only_a_block_indicator else [text] + block)
        found.append((index + 1, text))
    return found


def read_jobs() -> Dict[str, Dict[str, Any]]:
    lines = read_workflow_lines()
    jobs_start = lines.index("jobs:")
    jobs: Dict[str, Dict[str, Any]] = {}
    current: Optional[str] = None
    for index in range(jobs_start + 1, len(lines)):
        line = lines[index]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = indentation_of(line)
        if indent == 4 and line.rstrip().endswith(":"):
            current = line.strip()[:-1]
            jobs[current] = {"first_line": index + 1, "last_line": index + 1}
            continue
        if current is None:
            continue
        jobs[current]["last_line"] = index + 1
        if indent == 8:
            field = re.match(r"^(\S[^:]*):\s*(.*)$", line.strip())
            if field is not None:
                key, value = field.group(1), field.group(2)
                if value == ">-":
                    value = folded_value(lines, index)
                jobs[current].setdefault(key, value)
    return jobs


def folded_value(lines: List[str], key_index: int) -> str:
    parts: List[str] = []
    for line in lines[key_index + 1:]:
        if indentation_of(line) <= indentation_of(lines[key_index]):
            break
        parts.append(line.strip())
    return " ".join(parts)


def read_bot_branch_expression() -> str:
    for line in read_workflow_lines():
        if line.startswith("    BOT_BRANCH:"):
            return line.split(":", 1)[1].strip()
    raise AssertionError("BOT_BRANCH is not set under the top-level env")


def step_blocks() -> List[Tuple[int, List[str]]]:
    lines = read_workflow_lines()
    blocks: List[Tuple[int, List[str]]] = []
    current: Optional[List[str]] = None
    start = 0
    for index, line in enumerate(lines):
        starts_step = re.match(r"^            -   ", line) is not None
        ends_step = current is not None and line.strip() and not line.lstrip().startswith("#") and indentation_of(line) <= 8
        if starts_step or ends_step:
            if current is not None:
                blocks.append((start, current))
                current = None
            if starts_step:
                current = [line]
                start = index + 1
                continue
        if current is not None:
            current.append(line)
    if current is not None:
        blocks.append((start, current))
    return blocks


def steps_of(job_name: str) -> List[str]:
    """Each step of the job as one text, without its comments."""
    job = read_jobs()[job_name]
    return ["\n".join(without_comment(line) for line in block)
            for start, block in step_blocks() if job["first_line"] <= start <= job["last_line"]]


def step_with_id(step_id: str) -> List[str]:
    for _, block in step_blocks():
        if any(re.match(r"^\s+id:\s*%s\s*$" % re.escape(step_id), line) for line in block):
            return block
    raise AssertionError("no step with id %s" % step_id)


def list_under(block: List[str], key: str) -> List[str]:
    start = next(index for index, line in enumerate(block) if line.strip() == key + ": |")
    values: List[str] = []
    for line in block[start + 1:]:
        if not line.strip() or indentation_of(line) <= indentation_of(block[start]):
            break
        values.append(line.strip())
    return values


def contexts_for(event_name: str, ref: str, inputs: Dict[str, Any], needs: Dict[str, Any], status: Dict[str, Any],
                 default_branch: str = "main") -> Dict[str, Any]:
    ref_name = ref.split("/", 2)[2]
    # A scheduled run's payload has no repository that can be relied on, so the simulated one has none.
    event = {} if event_name == "schedule" else {"repository": {"default_branch": default_branch}}
    return {
        "github": {"event_name": event_name, "ref": ref, "ref_name": ref_name, "event": event},
        "inputs": inputs,
        "needs": needs,
        "job_status_functions": status,
    }


def needed_by(jobs: Dict[str, Dict[str, Any]], name: str) -> List[str]:
    return re.findall(r"[a-z][a-z-]*", jobs[name].get("needs", ""))


def all_needed_by(jobs: Dict[str, Dict[str, Any]], name: str) -> List[str]:
    found: List[str] = []
    for needed in needed_by(jobs, name):
        found.extend(all_needed_by(jobs, needed) + [needed])
    return found


def simulate_run(event_name: str, ref: str, dry_run: Optional[bool], default_branch: str = "main",
                 macos_labels: str = '["xcode-27"]', cancelled: bool = False) -> Dict[str, bool]:
    """Decides which jobs run: a job's `if` must hold and, unless it uses a status function, every job before it must have succeeded."""
    jobs = read_jobs()
    inputs: Dict[str, Any] = {} if dry_run is None else {"dry-run": dry_run, "reopen-rejected": False}
    results: Dict[str, str] = {}
    ran: Dict[str, bool] = {}
    for name in JOB_ORDER:
        needs_context = {needed: {"result": results[needed], "outputs": {"macos-labels-to-inspect": macos_labels}}
                         for needed in needed_by(jobs, name)}
        earlier_results = [results[needed] for needed in all_needed_by(jobs, name)]
        status = github_expressions.status_functions(cancelled=cancelled, needs_results=earlier_results)
        contexts = contexts_for(event_name, ref, inputs, needs_context, status, default_branch)
        condition = jobs[name].get("if", "${{ success() }}")
        uses_status_function = re.search(r"\b(always|cancelled|failure|success)\(", condition) is not None
        condition_holds = github_expressions.is_truthy(github_expressions.evaluate_template(condition, contexts))
        implicit_success_holds = uses_status_function or (not cancelled and all(result == "success" for result in earlier_results))
        ran[name] = condition_holds and implicit_success_holds
        results[name] = "success" if ran[name] else "skipped"
    return ran


def bot_commands() -> List[List[str]]:
    """The arguments of every call of the bot in the workflow."""
    calls: List[List[str]] = []
    for _, text in run_values():
        words = shlex.split(" ".join(text.split()))
        if "$XCODE_AND_OS_BOT" in words:
            calls.append(words[words.index("$XCODE_AND_OS_BOT") + 1:])
    return calls


class WorkflowStaticChecks(unittest.TestCase):
    def test_the_only_payload_value_read_is_the_default_branch_and_only_after_the_schedule_check(self) -> None:
        # A scheduled run's payload can't be relied on, so it must not decide anything for one.
        offending = [(number, line.strip()) for number, line in code_lines()
                     if "github.event." in line.replace(DEFAULT_BRANCH_CONDITION, "")]
        self.assertEqual([], offending)

    def test_workflow_never_reads_event_inputs_even_in_comments(self) -> None:
        self.assertNotIn("github.event.inputs", "\n".join(read_workflow_lines()))

    def test_no_expression_inside_any_run_value(self) -> None:
        values = run_values()
        self.assertGreaterEqual(len(values), 6, "the reader found too few run values to be trusted")
        offending = [(number, text) for number, text in values if "${{" in text]
        self.assertEqual([], offending)

    def test_run_value_reader_sees_inline_folded_and_literal_blocks(self) -> None:
        by_command = [text for _, text in run_values()]
        self.assertTrue(any("git apply" in text and "if [ -s" in text for text in by_command))
        self.assertTrue(any("read-latest-versions" in text for text in by_command))
        self.assertTrue(any("decide-pull-request-update" in text and "--out" in text for text in by_command))

    def test_run_value_reader_follows_every_block_style_and_plain_multi_line_values(self) -> None:
        samples = ["run: |+\n    echo ${{ github.ref_name }}\n", "run: >+\n    echo ${{ github.ref_name }}\n",
                   "run: |2\n      echo ${{ github.ref_name }}\n", "run: echo hi\n    ${{ github.ref_name }}\n"]
        for sample in samples:
            with self.subTest(sample=sample):
                lines = ("jobs:\n    a:\n        steps:\n            -   name: x\n                "
                         + sample.replace("\n    ", "\n                    ")).split("\n")
                values = run_values(lines)
                self.assertEqual(1, len(values))
                self.assertIn("${{", values[0][1])

    def test_token_appears_only_in_decide_env_and_open_or_update_token(self) -> None:
        decide_block = "\n".join(step_with_id("decide"))
        open_block = "\n".join(step_with_id("open-or-update"))
        mentions = [(number, line.strip()) for number, line in code_lines() if TOKEN_NAME in line]
        in_decide = [line for line in decide_block.split("\n") if TOKEN_NAME in line and not line.lstrip().startswith("#")]
        in_open = [line for line in open_block.split("\n") if TOKEN_NAME in line and not line.lstrip().startswith("#")]
        self.assertEqual(len(mentions), len(in_decide) + len(in_open), "the token appears outside decide and open-or-update: %s" % mentions)
        self.assertEqual(1, len(in_decide))
        self.assertRegex(in_decide[0], r"^\s+%s: \$\{\{ secrets\.%s \}\}$" % (TOKEN_NAME, TOKEN_NAME))
        env_line_index = [line.strip() for line in decide_block.split("\n")].index("env:")
        self.assertLess(env_line_index, decide_block.split("\n").index(in_decide[0]), "the token must sit under env:")
        self.assertEqual(1, len(in_open))
        self.assertRegex(in_open[0], r"^\s+token: \$\{\{ secrets\.%s \}\}$" % TOKEN_NAME)

    def test_only_the_two_allowed_lines_mention_secrets(self) -> None:
        allowed = [r"^\s+%s: \$\{\{ secrets\.%s \}\}$" % (TOKEN_NAME, TOKEN_NAME), r"^\s+token: \$\{\{ secrets\.%s \}\}$" % TOKEN_NAME]
        mentions = [(number, line) for number, line in code_lines() if "secrets" in line.lower()]
        self.assertEqual(2, len(mentions), mentions)
        for number, line in mentions:
            self.assertTrue(any(re.match(pattern, line) for pattern in allowed), "line %d: %s" % (number, line.strip()))

    def test_token_is_never_inside_a_run_value(self) -> None:
        self.assertEqual([], [number for number, text in run_values() if TOKEN_NAME in text])

    def test_every_uses_is_the_local_action_or_one_of_four_actions_pinned_by_a_full_commit_sha(self) -> None:
        # Dependabot moves the SHAs in each repo, so only the action names and the SHA form are pinned here.
        used = set()
        for number, line in code_lines():
            match = re.match(r"^\s*(?:-\s+)?uses:\s*(\S+)", line)
            if match is not None and match.group(1) != LOAD_BOT_ACTION:
                reference = match.group(1)
                name, separator, revision = reference.partition("@")
                self.assertEqual("@", separator, "line %d: %s" % (number, reference))
                self.assertRegex(revision, r"^[0-9a-f]{40}$", "line %d: %s" % (number, reference))
                used.add(name)
        self.assertEqual(ALLOWED_ACTIONS, used)

    def test_top_level_permissions_are_empty(self) -> None:
        self.assertIn("permissions: {}", read_workflow_lines())

    def test_every_job_declares_its_own_permissions_and_timeout(self) -> None:
        for name, job in read_jobs().items():
            with self.subTest(job=name):
                self.assertIn("permissions", job)
                self.assertIn("timeout-minutes", job)

    def read_permissions(self, job_name: str) -> Dict[str, str]:
        job = read_jobs()[job_name]
        lines = read_workflow_lines()
        permissions: Dict[str, str] = {}
        inside = False
        for line in lines[job["first_line"]:job["last_line"]]:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if indentation_of(line) == 8:
                inside = line.strip() == "permissions:"
                continue
            if inside:
                key, value = line.strip().split(":", 1)
                permissions[key] = value.strip()
        return permissions

    def test_each_job_holds_exactly_the_permissions_of_the_design(self) -> None:
        expected = {
            "read-latest-versions": {"contents": "read"},
            "inspect-macos-runner-image": {"contents": "read"},
            "plan-changes": {"contents": "read", "pull-requests": "read", "checks": "read", "statuses": "read"},
            "open-or-update-pull-request": {"contents": "write", "pull-requests": "write", "checks": "read", "statuses": "read",
                                            "issues": "read"},
            "update-issue-for-a-person": {"contents": "read", "issues": "write", "actions": "read"},
        }
        self.assertEqual(list(expected), list(read_jobs()))
        for name, permissions in expected.items():
            with self.subTest(job=name):
                self.assertEqual(permissions, self.read_permissions(name))

    def test_only_the_publish_job_may_write_contents_or_pull_requests_and_only_the_issue_job_may_write_issues(self) -> None:
        for name in read_jobs():
            permissions = self.read_permissions(name)
            writes = {key for key, value in permissions.items() if value == "write"}
            allowed = {"open-or-update-pull-request": {"contents", "pull-requests"}, "update-issue-for-a-person": {"issues"}}.get(name, set())
            self.assertEqual(set(), writes - allowed, name)

    def test_environment_is_declared_only_on_the_open_or_update_job(self) -> None:
        with_environment = [name for name, job in read_jobs().items() if "environment" in job]
        self.assertEqual(["open-or-update-pull-request"], with_environment)
        lines = read_workflow_lines()
        start = lines.index("        environment:")
        mapping = []
        for line in lines[start + 1:]:
            if indentation_of(line) <= 8:
                break
            if without_comment(line).strip():
                mapping.append(line.strip())
        # deployment: false keeps the secret and the branch limit, and records no deployment every night.
        self.assertEqual(["name: %s" % markers.TOKEN_ENVIRONMENT, "deployment: false"], mapping)
        self.assertEqual(1, len([line for _, line in code_lines() if re.match(r"^\s*environment:", line)]))

    def test_workflow_never_merges_with_the_command_line_or_admin_rights(self) -> None:
        text = "\n".join(line for _, line in code_lines())
        self.assertNotIn("gh pr merge", text)
        self.assertNotIn("--admin", text)

    def test_every_checkout_keeps_no_credentials(self) -> None:
        checkouts = [block for _, block in step_blocks() if any("actions/checkout@" in line for line in block)]
        self.assertGreaterEqual(len(checkouts), 5)
        for block in checkouts:
            self.assertIn("persist-credentials: false", "\n".join(block))

    def test_every_artifact_upload_keeps_fourteen_days(self) -> None:
        uploads = [block for _, block in step_blocks() if any("actions/upload-artifact@" in line for line in block)]
        self.assertGreaterEqual(len(uploads), 4)
        for block in uploads:
            self.assertIn("retention-days: 14", "\n".join(block))

    def test_job_names_follow_the_design_and_the_issue_can_find_the_pull_request_job(self) -> None:
        self.assertEqual(JOB_ORDER, list(read_jobs()))
        pull_request_job_name = read_jobs()["open-or-update-pull-request"]["name"]
        self.assertEqual(markers.PULL_REQUEST_JOB_NAME, pull_request_job_name)

    def test_the_job_and_step_names_the_issue_quotes_are_the_ones_in_the_workflow(self) -> None:
        jobs = read_jobs()
        self.assertEqual(sorted(JOB_ORDER[:-1]), sorted(issue_for_a_person.JOB_NAMES))
        for job_id, name in issue_for_a_person.JOB_NAMES.items():
            with self.subTest(job=job_id):
                self.assertEqual(name, jobs[job_id]["name"].replace(" ${{ matrix.label }}", ""))
        for outcome_name, name in issue_for_a_person.STEP_NAMES.items():
            with self.subTest(step=outcome_name):
                block = step_with_id(outcome_name.replace("_", "-"))
                self.assertEqual("            -   name: " + name, block[0].rstrip())

    def test_workflow_name_is_the_display_name_of_the_actions_tab(self) -> None:
        self.assertIn("name: Nightly newest Xcode and OS", read_workflow_lines()[:1])


class CallsOfTheBot(unittest.TestCase):
    def test_every_job_loads_the_bot_after_its_checkout_and_before_it_calls_it(self) -> None:
        for name in read_jobs():
            with self.subTest(job=name):
                steps = steps_of(name)
                checkout = next(index for index, step in enumerate(steps) if "actions/checkout@" in step)
                load = next(index for index, step in enumerate(steps) if "uses: " + LOAD_BOT_ACTION in step)
                first_call = next(index for index, step in enumerate(steps) if "$XCODE_AND_OS_BOT" in step)
                self.assertTrue(checkout < load < first_call, (checkout, load, first_call))

    def test_a_partial_checkout_brings_the_record_and_the_action(self) -> None:
        sparse = [line.strip() for _, line in code_lines() if "sparse-checkout:" in line]
        self.assertEqual(["sparse-checkout: .github"] * len(sparse), sparse)

    def test_python_runs_only_the_bot_and_always_isolated(self) -> None:
        for number, text in run_values():
            if "python" in text:
                with self.subTest(line=number):
                    self.assertRegex(" ".join(text.split()), r'^python3 -I "\$XCODE_AND_OS_BOT" ')

    def test_the_bot_accepts_every_call_of_the_workflow_and_each_command_is_called(self) -> None:
        parser = commands._build_parser({"GITHUB_REPOSITORY": "owner/name"})
        called = []
        for call in bot_commands():
            with self.subTest(command=call[0]):
                arguments = ["false" if word == "$REOPEN_REJECTED" else "1" if word.startswith("$") else word for word in call]
                called.append(parser.parse_args(arguments).command)
        self.assertEqual(sorted(commands._COMMANDS), sorted(called))

    def test_every_output_read_from_the_decide_step_is_one_that_it_writes(self) -> None:
        read = set(re.findall(r"steps\.decide\.outputs\.([a-z-]+)", "\n".join(line for _, line in code_lines())))
        token = token_owner.TokenStatus(usable=True, reason="")
        decision = pull_request_decision.Decision(status="", token=token, action="", open_or_update=True)
        self.assertEqual(set(pull_request_decision.step_outputs(decision, {})), read)

    def test_the_outcomes_of_the_publishing_steps_are_recorded_under_the_names_the_bot_reads(self) -> None:
        recorded = dict(re.findall(r"([A-Z_]+)_OUTCOME: \$\{\{ steps\.([a-z-]+)\.outcome \}\}",
                                   "\n".join(line for _, line in code_lines())))
        expected = {name.upper(): name.replace("_", "-") for name in commands.STEP_OUTCOME_NAMES}
        self.assertEqual(expected, recorded)


class PublishStepConditions(unittest.TestCase):
    """The token is used by create-pull-request, so its `if:` and the steps around it decide whether anything is pushed."""

    def step_condition_holds(self, step_id: str, decide_open_or_update: Optional[str], created_outcome: str = "success",
                             operation: str = "created", number: str = "12", earlier_steps: str = "success", cancelled: bool = False) -> bool:
        condition = next(line.split("if:", 1)[1] for line in step_with_id(step_id) if line.strip().startswith("if:"))
        decide_outputs = {} if decide_open_or_update is None else {"open-or-update": decide_open_or_update}
        contexts = {"steps": {
            "decide": {"outputs": decide_outputs, "outcome": "success"},
            "open-or-update": {"outcome": created_outcome, "outputs": {"pull-request-number": number, "pull-request-operation": operation}},
        }, "job_status_functions": github_expressions.status_functions(cancelled=cancelled, needs_results=[earlier_steps])}
        holds = github_expressions.is_truthy(github_expressions.evaluate_template(condition.strip(), contexts))
        names_a_status_function = re.search(r"\b(always|cancelled|failure|success)\(", condition) is not None
        # GitHub adds success() to a step condition that names no status function.
        implicitly_successful = names_a_status_function or (earlier_steps == "success" and not cancelled)
        return holds and implicitly_successful

    def test_apply_and_open_or_update_run_only_when_decide_says_true(self) -> None:
        for step_id in ("apply", "open-or-update"):
            for decided, runs in (("true", True), ("false", False), ("", False), (None, False)):
                with self.subTest(step=step_id, decided=decided):
                    self.assertEqual(runs, self.step_condition_holds(step_id, decided))

    def test_apply_and_open_or_update_never_run_after_a_failed_step_or_a_cancelled_run(self) -> None:
        for step_id in ("apply", "open-or-update"):
            for earlier_steps, cancelled in (("failure", False), ("success", True), ("failure", True)):
                with self.subTest(step=step_id, decided="missing", earlier_steps=earlier_steps, cancelled=cancelled):
                    self.assertFalse(self.step_condition_holds(step_id, None, earlier_steps=earlier_steps, cancelled=cancelled))
                with self.subTest(step=step_id, decided="true", earlier_steps=earlier_steps, cancelled=cancelled):
                    self.assertFalse(self.step_condition_holds(step_id, "true", earlier_steps=earlier_steps, cancelled=cancelled))

    def test_create_pull_request_may_stage_only_the_files_the_bot_may_edit(self) -> None:
        paths = list_under(step_with_id("open-or-update"), "add-paths")
        self.assertEqual(sorted(markers.PIN_FILES), sorted(paths))

    def test_approve_runs_only_for_a_pull_request_that_was_created_updated_or_left_alone(self) -> None:
        for operation in ("created", "updated", "none"):
            with self.subTest(operation=operation):
                self.assertTrue(self.step_condition_holds("approve", "true", operation=operation))
        for outcome, operation, number in (("success", "closed", "12"), ("failure", "created", "12"), ("skipped", "created", "12"),
                                           ("success", "created", ""), ("cancelled", "updated", "12")):
            with self.subTest(outcome=outcome, operation=operation, number=number):
                self.assertFalse(self.step_condition_holds("approve", "true", outcome, operation, number))


class ExpressionEvaluatorChecks(unittest.TestCase):
    def evaluate(self, expression: str, **contexts: Any) -> Any:
        contexts.setdefault("job_status_functions", github_expressions.status_functions())
        return github_expressions.evaluate(expression, contexts)

    def test_and_or_return_an_operand_like_github(self) -> None:
        self.assertEqual("b", self.evaluate("'' || 'b'"))
        self.assertEqual("", self.evaluate("'' && 'b'"))
        self.assertEqual("b", self.evaluate("'a' && 'b'"))
        self.assertEqual("a", self.evaluate("'a' || 'b'"))

    def test_falsy_values_are_false_zero_empty_string_and_null(self) -> None:
        for expression in ("false", "0", "''", "null"):
            self.assertFalse(github_expressions.is_truthy(self.evaluate(expression)), expression)
        self.assertTrue(github_expressions.is_truthy(self.evaluate("'false'")))

    def test_string_equality_ignores_case(self) -> None:
        self.assertTrue(self.evaluate("'Owner/Name' == 'owner/name'"))

    def test_turkish_dotted_and_dotless_i_do_not_change_equality(self) -> None:
        self.assertTrue(self.evaluate("'TITLE' == 'title'"))
        self.assertFalse(self.evaluate("'TITLE' == 't\u0131tle'"))

    def test_missing_property_is_null_and_null_equals_empty_string(self) -> None:
        self.assertIsNone(self.evaluate("inputs.dry-run", inputs={}))
        self.assertTrue(self.evaluate("inputs.dry-run == ''", inputs={}))
        self.assertTrue(self.evaluate("!inputs.dry-run", inputs={}))

    def test_from_json_and_status_functions(self) -> None:
        self.assertEqual(["a", "b"], self.evaluate("fromJSON('[\"a\",\"b\"]')"))
        self.assertTrue(self.evaluate("always()"))
        self.assertFalse(self.evaluate("cancelled()"))

    def test_unsupported_constructs_raise(self) -> None:
        for expression in ("1 < 2", "github['ref']", "startsWith('a', 'a')", "hashFiles('x')", "github.*"):
            with self.subTest(expression=expression), self.assertRaises(github_expressions.UnsupportedExpressionError):
                self.evaluate(expression, github={"ref": "x"})

    def test_template_with_text_and_expressions_becomes_a_string(self) -> None:
        contexts = {"github": {"server_url": "https://github.com", "repository": "a/b", "run_id": 7}, "job_status_functions": {}}
        self.assertEqual(
            "https://github.com/a/b/actions/runs/7",
            github_expressions.evaluate_template("${{ github.server_url }}/${{ github.repository }}/actions/runs/${{ github.run_id }}", contexts),
        )


class Row(NamedTuple):
    event: str
    ref: str
    default_branch: str
    dry_run: Optional[bool]
    publishes_and_reports: bool


ROWS = [
    Row("schedule", "refs/heads/main", "main", None, True),
    Row("workflow_dispatch", "refs/heads/main", "main", False, True),
    Row("workflow_dispatch", "refs/heads/main", "main", True, False),
    Row("workflow_dispatch", "refs/heads/some-branch", "main", False, False),
    Row("workflow_dispatch", "refs/heads/some-branch", "main", True, False),
    Row("workflow_dispatch", "refs/heads/develop", "develop", False, True),
    Row("workflow_dispatch", "refs/heads/main", "develop", False, False),
]


class ConditionTable(unittest.TestCase):
    def test_each_run_reads_and_plans_but_only_some_publish_and_report(self) -> None:
        for event, ref, default_branch, dry_run, publishes_and_reports in ROWS:
            with self.subTest(event=event, ref=ref, default_branch=default_branch, dry_run=dry_run):
                ran = simulate_run(event, ref, dry_run, default_branch)
                for name in ("read-latest-versions", "inspect-macos-runner-image", "plan-changes"):
                    self.assertTrue(ran[name], name)
                self.assertEqual(publishes_and_reports, ran["open-or-update-pull-request"], "open-or-update-pull-request")
                self.assertEqual(publishes_and_reports, ran["update-issue-for-a-person"], "update-issue-for-a-person")

    def test_a_repo_without_a_mac_to_look_at_still_plans_publishes_and_reports(self) -> None:
        ran = simulate_run("schedule", "refs/heads/main", None, macos_labels="[]")
        self.assertEqual({name: name != "inspect-macos-runner-image" for name in JOB_ORDER}, ran)

    def test_a_cancelled_run_publishes_nothing(self) -> None:
        self.assertFalse(simulate_run("schedule", "refs/heads/main", None, cancelled=True)["open-or-update-pull-request"])

    def test_the_bot_branch_is_named_after_the_base_branch(self) -> None:
        contexts = contexts_for("schedule", "refs/heads/release/9", {}, {}, github_expressions.status_functions())
        self.assertEqual("automation/newest-xcode-and-os/release/9",
                         github_expressions.evaluate_template(read_bot_branch_expression(), contexts))

    def test_issue_job_runs_after_a_failed_planning_job(self) -> None:
        jobs = read_jobs()
        needs = {name: {"result": "success", "outputs": {}} for name in JOB_ORDER[:-1]}
        needs["plan-changes"]["result"] = "failure"
        status = github_expressions.status_functions(needs_results=[item["result"] for item in needs.values()])
        contexts = contexts_for("schedule", "refs/heads/main", {}, needs, status)
        self.assertTrue(github_expressions.is_truthy(github_expressions.evaluate_template(jobs["update-issue-for-a-person"]["if"], contexts)))
        self.assertFalse(github_expressions.is_truthy(github_expressions.evaluate_template(jobs["open-or-update-pull-request"]["if"], {
            **contexts, "needs": {"plan-changes": {"result": "failure"}}})))

    def test_inspect_job_is_skipped_when_no_label_is_listed(self) -> None:
        jobs = read_jobs()
        for listed in ("", "[]"):
            with self.subTest(listed=listed):
                needs = {"read-latest-versions": {"result": "success", "outputs": {"macos-labels-to-inspect": listed}}}
                contexts = contexts_for("schedule", "refs/heads/main", {}, needs, github_expressions.status_functions(needs_results=["success"]))
                self.assertFalse(github_expressions.is_truthy(github_expressions.evaluate_template(jobs["inspect-macos-runner-image"]["if"], contexts)))

    def test_plan_job_still_runs_when_a_runner_list_job_failed(self) -> None:
        jobs = read_jobs()
        needs = {"read-latest-versions": {"result": "success"}, "inspect-macos-runner-image": {"result": "failure"}}
        contexts = contexts_for("schedule", "refs/heads/main", {}, needs, github_expressions.status_functions(needs_results=["success", "failure"]))
        self.assertTrue(github_expressions.is_truthy(github_expressions.evaluate_template(jobs["plan-changes"]["if"], contexts)))

    def test_plan_job_does_not_run_when_reading_failed(self) -> None:
        jobs = read_jobs()
        needs = {"read-latest-versions": {"result": "failure"}, "inspect-macos-runner-image": {"result": "skipped"}}
        contexts = contexts_for("schedule", "refs/heads/main", {}, needs, github_expressions.status_functions(needs_results=["failure", "skipped"]))
        self.assertFalse(github_expressions.is_truthy(github_expressions.evaluate_template(jobs["plan-changes"]["if"], contexts)))

    def test_matrix_labels_come_from_the_json_output(self) -> None:
        contexts = {"needs": {"read-latest-versions": {"outputs": {"macos-labels-to-inspect": json.dumps(["xcode-27", "xcode-28"])}}}}
        self.assertEqual(
            ["xcode-27", "xcode-28"],
            github_expressions.evaluate("fromJSON(needs.read-latest-versions.outputs.macos-labels-to-inspect)", contexts),
        )


def action_script() -> str:
    lines = read_lines(ACTION_PATH)
    start = next(index for index, line in enumerate(lines) if line.strip() == "run: |")
    block = []
    for line in lines[start + 1:]:
        if line.strip() and indentation_of(line) <= indentation_of(lines[start]):
            break
        block.append(line)
    indent = indentation_of(block[0])
    return "\n".join(line[indent:] for line in block)


class LoadBotAction(unittest.TestCase):
    """Runs the action's script as a runner does, with a local repository in place of the one on GitHub."""

    def setUp(self) -> None:
        if os.name == "nt":
            self.skipTest("the action runs on Linux and macOS runners only")
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        self.source, self.checkout, self.runner_temp = (os.path.join(folder, name) for name in ("source", "checkout", "runner-temp"))
        self.environment_file = os.path.join(folder, "github-env")
        for path in (self.source, self.checkout, self.runner_temp):
            os.makedirs(path)
        self.write(self.environment_file, "")
        self.environment = dict(
            os.environ, HOME=folder, RUNNER_TEMP=self.runner_temp, GITHUB_ENV=self.environment_file,
            GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
            # Only local repositories, so a changed address fails here instead of reaching the network.
            GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0="url.file://%s.insteadOf" % self.source, GIT_CONFIG_VALUE_0=BOT_REPOSITORY_URL)
        self.git("init", "--quiet", "--initial-branch", "main")
        # As on GitHub: a commit can be fetched by its id, whatever ref holds it.
        self.git("config", "uploadpack.allowReachableSHA1InWant", "true")
        self.recorded_commit = self.commit_bot("recorded")
        self.commit_bot("newer")

    def write(self, path: str, text: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as file:
            file.write(text)

    def git(self, *arguments: str) -> str:
        identity = ("-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")
        return subprocess.run(["git", *identity, *arguments], cwd=self.source, env=self.environment, check=True,
                              capture_output=True, encoding="utf-8").stdout.strip()

    def commit_bot(self, version: str) -> str:
        self.write(os.path.join(self.source, "bots", "device-tests", "run.py"), version)
        self.write(os.path.join(self.source, "outside-the-bot.txt"), version)
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", version)
        return self.git("rev-parse", "HEAD")

    def commit_bot_on_another_branch(self, branch: str) -> str:
        self.git("checkout", "--quiet", "-b", branch)
        commit = self.commit_bot("not merged")
        self.git("checkout", "--quiet", "main")
        return commit

    def run_action(self, record: Optional[str], script: Optional[str] = None) -> "subprocess.CompletedProcess[str]":
        if record is not None:
            self.write(os.path.join(self.checkout, ".github", "best-practices.json"), record)
        # The options that GitHub gives a step with `shell: bash`.
        return subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script or action_script()], cwd=self.checkout,
                              env=self.environment, capture_output=True, encoding="utf-8", errors="replace")

    def files_below(self, folder: str) -> List[str]:
        return sorted(os.path.relpath(os.path.join(parent, name), folder)
                      for parent, folders, names in os.walk(folder) for name in names if ".git" not in parent.split(os.sep))

    def environment_lines(self) -> List[str]:
        return [line for line in read_lines(self.environment_file) if line]

    def test_the_workflow_uses_the_action_where_the_layer_has_it(self) -> None:
        self.assertTrue(os.path.isfile(os.path.join(LAYER_GITHUB_FOLDER, "..", LOAD_BOT_ACTION, "action.yml")))

    def test_the_bot_of_the_recorded_commit_is_fetched_outside_the_checkout(self) -> None:
        result = self.run_action(json.dumps({"commit": self.recorded_commit, "layers": ["device-tests"]}))
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(1, len(self.environment_lines()))
        name, _, entry_file = self.environment_lines()[0].partition("=")
        self.assertEqual("XCODE_AND_OS_BOT", name)
        self.assertEqual(["recorded"], read_lines(entry_file))
        self.assertTrue(entry_file.startswith(self.runner_temp + "/"), entry_file)
        self.assertNotIn("outside-the-bot.txt", " ".join(self.files_below(self.runner_temp)))
        self.assertEqual([os.path.join(".github", "best-practices.json")], self.files_below(self.checkout))

    def test_a_missing_record_stops_with_an_error(self) -> None:
        result = self.run_action(None)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("::error::.github/best-practices.json is missing", result.stdout)
        self.assertEqual([], self.environment_lines())

    def test_anything_but_a_full_commit_id_stops_with_an_error_before_git_runs(self) -> None:
        commit = self.recorded_commit
        for value in (None, "", "main", "HEAD", commit[:12], commit[:39], commit + "0", commit.upper(),
                      "--upload-pack=touch x", commit + "\nmain"):
            with self.subTest(commit=value):
                result = self.run_action(json.dumps({} if value is None else {"commit": value}))
                self.assertNotEqual(0, result.returncode)
                self.assertIn("isn't 40 hexadecimal digits", result.stdout)
                self.assertEqual([], os.listdir(self.runner_temp))
                self.assertEqual([], self.environment_lines())

    def test_a_record_that_is_not_json_stops_the_step(self) -> None:
        result = self.run_action("<<<<<<< ours")
        self.assertNotEqual(0, result.returncode)
        self.assertEqual([], self.environment_lines())

    def assert_refused(self, commit: str) -> None:
        # Act
        result = self.run_action(json.dumps({"commit": commit}))

        # Assert
        self.assertNotEqual(0, result.returncode)
        self.assertIn("::error::The commit %s in .github/best-practices.json isn't on the branch main of " % commit, result.stdout)
        self.assertEqual([], self.environment_lines())

    def test_a_commit_that_only_a_pull_request_holds_stops_the_step(self) -> None:
        commit = self.commit_bot_on_another_branch("from-a-fork")
        self.git("update-ref", "refs/pull/1/head", commit)
        self.git("branch", "--quiet", "-D", "from-a-fork")
        self.assert_refused(commit)

    def test_a_commit_on_a_branch_that_is_not_merged_stops_the_step(self) -> None:
        self.assert_refused(self.commit_bot_on_another_branch("open-pull-request"))

    def test_a_repo_can_name_another_branch_or_a_fork_in_the_action(self) -> None:
        # Arrange
        commit = self.commit_bot_on_another_branch("try-a-rule")
        script = action_script()
        for line, own_line in (("branch=main\n", "branch=try-a-rule\n"),
                               ("repository=TheCodeTraveler/dotnet-best-practices\n", "repository=someone/a-fork\n")):
            self.assertEqual(1, script.count(line))
            script = script.replace(line, own_line)
        self.environment["GIT_CONFIG_VALUE_0"] = "https://github.com/someone/a-fork"

        # Act
        result = self.run_action(json.dumps({"commit": commit}), script)

        # Assert
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(["not merged"], read_lines(self.environment_lines()[0].partition("=")[2]))

    def test_a_commit_that_the_repository_does_not_have_stops_the_step(self) -> None:
        result = self.run_action(json.dumps({"commit": "0" * 40}))
        self.assertNotEqual(0, result.returncode)
        self.assertEqual([], self.environment_lines())


if __name__ == "__main__":
    unittest.main()
