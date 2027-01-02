# Agent instructions

This repo holds best practices that other repos copy in with `apply.ps1`. A change here reaches every repo that updates.

These instructions are about changing this repo. The files under `layers/` are the rules for the other repos.

## Layout

* `layers/<layer>/<path>`: each file sits at the path it has in the repo that takes it.
* `bots/<layer>/`: code that a workflow of that layer runs. It isn't copied: the workflow fetches it at the commit in the repo's record. `bots/device-tests/` is the bot for newer Xcode and OS versions, and its tests read the layer's own files.
* `apply.ps1`: applies and updates layers.
* `tests/apply.tests.ps1`: tests of the script and of the layers' layout.
* `tests/sample.ps1`: applies every layer to an empty folder, then builds, tests and formats new projects in it.
* `.github/workflows/ci.yml`: runs both on Windows, macOS and Linux, tests the bot, and checks the workflows with actionlint.
* `tests/device-tests.ps1`: applies the `device-tests` layer to an empty folder and runs its tests on one platform, with the library and test cases in `tests/device-tests/`. `.github/workflows/device-tests-layer.yml` runs it on all four.
* `README.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `THIRD-PARTY-NOTICES.md` and `.github/`: this repo's own community files. They are not copied into other repos.

## Before you commit

* `pwsh tests/apply.tests.ps1`
* After a change to a config, MSBuild or package file, to `build.yml`, to a script in `eng/` or to the generator samples: `pwsh tests/sample.ps1`
* After a change to the `device-tests` layer, to an MSBuild file of the `dotnet` or `maui` layer, or to `tests/device-tests*`: `pwsh tests/device-tests.ps1 -Platform <android|ios|maccatalyst|windows>`, on each platform that your computer can run
* After a change to `bots/device-tests/`, or to a workflow, an action or `shared.env` of the `device-tests` layer: `python3 -I -m unittest discover -s bots/device-tests -t bots/device-tests`
* After a change to a workflow, also in a layer: `actionlint .github/workflows/*.yml layers/*/.github/workflows/*.yml`
* A change to `apply.ps1` comes with a test that fails without it.

## Pull requests

* The title says what changes for the repositories that update.
* Start it with "Stricter:" when a build that passed can fail.

## Changing the layers

* Never rename a layer: every repo's record holds the layer names.
* One place per rule. Don't repeat a rule in a second file; point to it.
* One file belongs to one layer. To add MSBuild parts from another layer, add `eng/<layer>.layer.props` or `eng/<layer>.layer.targets`. The `dotnet` layer imports them.
* Never rewrite the history of `main`. Every repo's `.github/best-practices.json` points at a commit in it.
* Change no line without need. A repo that changed the same line gets a conflict on its next update.
* Pin GitHub Actions by full commit SHA, with the version in a comment.
* Don't move a package or action version in a layer only because a newer one exists. Each repo's Dependabot does that. Move it when a new repo wouldn't build with the old one, or when the old one is vulnerable.
* Leave the versions that the bot moves as they are (`shared.env`, and the `api-level` and `runs-on` values in `device-tests.yml`), unless the layer needs newer ones. A new value conflicts in each repo whose bot has moved on.
* `AGENTS.md` of the `every-repo` layer stays under 200 lines and 20 KB. Details go in `.github/instructions/`.

## Adding a rule

Write it in one file of one layer, like this:

```markdown
### The rule in a few words
<!-- since 2026-11-07 -->

The rule. Lead with what to do.

Why: the reason. Leave this out when you don't know it.

Example: only when it helps.

Checked by: the build (CS4014). Leave this out when only people and reviews check it.
```

A rule that is already there needs no "Checked by" line until you change it.

* Generic wording only: a rule that fits one product stays in that product's repo.
* Nothing private: no names, email addresses, local paths, host names, tokens or costs.
* Plain words and short sentences.

## Code

* PowerShell 7. No modules or packages beyond git, PowerShell and the .NET SDK. The exception is `bots/`: Python 3 without packages.
* Comments say why, never what.
