# Best practices

Rules, settings and workflows for .NET and .NET MAUI repos, ready to copy into a new or an existing repo and to update later.

## The layers

Pick the layers a repo needs. Start with `every-repo`.

| Layer | For | What it adds |
|---|---|---|
| `every-repo` | every repo | `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`, Copilot instructions, `.gitignore`, `.gitattributes` |
| `github` | repos on GitHub | pull request and issue templates, security policy, Dependabot |
| `dotnet` | .NET code | `.editorconfig`, shared MSBuild and package files, `global.json`, a build and test workflow, C# rules |
| `library` | libraries shipped as packages | trimming and NativeAOT checks, library rules |
| `maui-app` | .NET MAUI apps | platform file suffixes, MAUI, memory leak and sample page rules |
| `generators` | source generators | source generator rules |
| `docs` | repos with written docs | documentation rules |
| `ai-agents` | repos where AI agents work | rules for AI agents |

`library`, `maui-app` and `generators` build on `dotnet`. It imports their MSBuild parts (`eng/*.layer.props` and `eng/*.layer.targets`).

## What you need

* git
* [PowerShell 7](https://learn.microsoft.com/powershell/scripting/install/installing-powershell) or later
* A clone of this repo. The examples below have it next to your repo, in `../best-practices`.

## Apply to a new repo

```shell
mkdir MyRepo
cd MyRepo
git init
pwsh ../best-practices/apply.ps1 -Layers every-repo,github,dotnet
```

Then:

1. Fill in the "About this repository" section of `AGENTS.md`, and every other place marked with a `__NAME__` placeholder.
2. Review the changes with `git diff --cached` and commit.

## Apply to an existing repo

Run the same command from the root of the repo, on a clean working tree.

The script never overwrites a file the repo already has. It lists each one, with the command that shows the new version:

```text
AGENTS.md  (this repo has its own. See the new one: git show 1a2b3c4d5e6f:layers/every-repo/AGENTS.md)
```

Merge those by hand before you commit. An AI agent can do the merge; review what it did. The record says the repo is up to date, so later updates bring only later changes.

Then build. A rule that is new to old code can report many findings. Start those as warnings, and keep that as an exception (below) until the code is clean.

## Update

```shell
git -C ../best-practices pull
pwsh ../best-practices/apply.ps1
```

The script merges what changed here into your files. It stages the changes and never commits.

| Exit code | Meaning |
|---|---|
| 0 | Done. Review and commit. |
| 1 | A person has something to merge. The script lists it. |
| 2 | It didn't run. The message says why. |

To add a layer later, run it with `-Layers`, for example `-Layers maui-app`. The layers the repo already has are updated too.

The record is `.github/best-practices.json`: the layers, and the commit they came from. Commit it.

## Keep an exception

Edit the file. Updates keep your changes. Write the reason in a comment next to the change, so the next person can settle a conflict:

```ini
# Warning until the old code is renamed.
dotnet_diagnostic.IDE1006.severity = warning
```

* A file you delete stays deleted.
* When you and this repo change the same lines, git marks a conflict. Edit the file, then `git add` it.
* To stop updates for a layer, remove it from `.github/best-practices.json`. Its files stay.

## Add or change a rule

1. Change it under `layers/`, in one place. [AGENTS.md](AGENTS.md#adding-a-rule) shows the form of a rule.
2. Run `pwsh tests/apply.tests.ps1`.
3. Commit to `main`. Each repo gets the change at its next update.

A rule that fits only one repo stays in that repo.

## Related skills

* [publish-a-release-skill](https://github.com/TheCodeTraveler/publish-a-release-skill): write release notes and publish releases.
* [copilot-max-review-skill](https://github.com/TheCodeTraveler/copilot-max-review-skill): review a pull request in depth.

## License

[MIT](LICENSE)
