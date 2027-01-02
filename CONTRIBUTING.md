# Contributing

Thank you for helping. New rules, better wording, questions and disagreement are all welcome. Please follow the [code of conduct](CODE_OF_CONDUCT.md).

## Propose a rule

Open an issue with the "Suggest a rule" form, or go straight to a pull request. Say:

* the rule, in one or two sentences,
* why: what went wrong or goes better,
* an example, when it helps,
* how it is enforced: a build error, a test, a workflow, or people and reviews,
* which layer it belongs to, if you know it.

These rules are opinionated, and the maintainer decides what goes in. A rule that fits only one repository stays in that repository.

## Make a change

1. Fork and create a branch.
2. Change one rule per pull request. [AGENTS.md](AGENTS.md#adding-a-rule) shows the form of a rule.
3. Run `pwsh tests/apply.tests.ps1`. After a change to a config, MSBuild or package file, to `build.yml`, to a script in `eng/` or to the generator samples, also run `pwsh tests/sample.ps1`. After a change to the device tests, also run [tests/device-tests.ps1](AGENTS.md#before-you-commit). After a change to the bot in `bots/` or to a file of a layer that it reads, also run [its tests](AGENTS.md#before-you-commit).
4. To try a rule in a real repo, commit it on your branch and run `apply.ps1 -Ref <your branch>` there, on a branch that you throw away.
5. Open a pull request and fill in the template.

## Questions

Use the "Question or disagree with a rule" form, or start a discussion.
