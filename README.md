# dotnet-best-practices

Rules, settings and workflows for .NET and .NET MAUI repos. Copy them into a new or an existing repo, and update them later.

It is for people who start .NET projects, or look after them, and want the same good defaults for people and AI agents. It is opinionated: see [the choices](#the-opinionated-choices) and change what you don't like.

## The layers

Pick the layers a repo needs. You don't have to take them all. Start with `every-repo`.

| Layer | For | What it adds |
|---|---|---|
| `every-repo` | every repo | `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`, Copilot instructions, `.gitignore`, `.gitattributes` |
| `github` | repos on GitHub | pull request and issue templates, security policy, Dependabot and its auto-merge, pull request and CI rules |
| `dotnet` | .NET code | `.editorconfig`, shared MSBuild and package files, `global.json`, a build and test workflow, C# rules |
| `library` | libraries shipped as packages | trimming and NativeAOT checks, library rules |
| `maui-app` | .NET MAUI apps | platform file suffixes, XAML errors, MAUI, memory leak and sample page rules |
| `generators` | source generators | source generator rules |
| `docs` | repos with written docs | documentation rules |
| `ai-agents` | repos where AI agents work | rules for AI agents |

`library`, `maui-app` and `generators` build on `dotnet`. It imports their MSBuild parts (`eng/*.layer.props` and `eng/*.layer.targets`).

## What you need

* git
* [PowerShell 7](https://learn.microsoft.com/powershell/scripting/install/installing-powershell) or later
* For the `dotnet` layer, the .NET SDK named in its [global.json](layers/dotnet/global.json) or a newer one of the same major version
* A clone of this repo. The examples have it next to your repo:

```shell
git clone https://github.com/TheCodeTraveler/dotnet-best-practices
```

## Apply to a new repo

```shell
mkdir MyRepo
cd MyRepo
git init
pwsh ../dotnet-best-practices/apply.ps1 -Layers every-repo,github,dotnet
```

Then [fill in the placeholders](#fill-in-the-placeholders), review with `git diff --cached` and commit.

## Add projects

With the `dotnet` layer, create projects in a folder such as `src/`:

```shell
dotnet new classlib -o src/MyApp
dotnet new nunit -o src/MyApp.UnitTests
dotnet new sln -n MyApp
dotnet sln add src/MyApp src/MyApp.UnitTests
```

The templates don't follow these rules yet. The `nunit` template reports a restore error (NU1008) until you have done step 1.

1. Replace `src/MyApp.UnitTests/MyApp.UnitTests.csproj` with the test project file in [tests.instructions.md](layers/dotnet/.github/instructions/tests.instructions.md#setting-up-and-running-tests).
2. In every other project, move each package version into `Directory.Packages.props`. A `PackageReference` has no `Version`:

   ```xml
   <PackageVersion Include="Some.Package" Version="1.2.3" />
   ```

   A version that is a property, such as `$(MauiVersion)`, moves there as it is.
3. With the `library` layer, every public type and member needs XML docs. Document `Class1`, or delete it.
4. Format the code. Templates use spaces and braces differently:

   ```shell
   dotnet format --exclude-diagnostics CS0612 CS0618 CS0672 CS1062 CS1064
   ```

5. Build and test:

   ```shell
   dotnet build -c Release
   dotnet test -c Release
   ```

For a .NET MAUI app, use `dotnet new maui -o src/MyApp`. In the root of the repo, the template refuses to replace `.gitignore`. When the solution has a MAUI app, run tests with `dotnet test --project src/MyApp.UnitTests`.

## Apply to an existing repo

1. Run the same command from the root of the repo, on a clean working tree.
2. Merge what the script lists. It never overwrites a file that the repo already has, and shows how to see the new version:

   ```text
   AGENTS.md  (this repo has its own. See the new one: git show 1a2b3c4d5e6f:layers/every-repo/AGENTS.md)
   ```

   An AI agent can do the merge. Review what it did.
3. With the `dotnet` layer, do these before the first build:
   * Move every package version into `Directory.Packages.props`, and remove `Version` from each `PackageReference`.
   * Merge your `Directory.Build.props` and `Directory.Build.targets` with the new ones, and keep your own settings. The files under `eng/` do nothing until these import them.
   * Remove a `StyleCop.Analyzers` reference, or its ordering rules warn in every build.
4. Delete the issue templates and CI workflows that the new ones replace.
5. [Fill in the placeholders](#fill-in-the-placeholders).
6. Build, then commit.

The record says the repo is up to date, so later updates bring only later changes.

A rule that is new to old code can report many findings. Start those as warnings, and keep that as an exception (below) until the code is clean. A plain `dotnet format --verify-no-changes` still fails on those warnings. Add `--severity error` to the check until then.

## Fill in the placeholders

| Layer | File | Fill in |
|---|---|---|
| `every-repo` | `AGENTS.md` | `__REPO_NAME__` and the "About this repository" section |
| `every-repo` | `CONTRIBUTING.md` | `__REPO_NAME__`, `<private contact>` and the table of projects |
| `github` | `.github/SECURITY.md` | `<private contact>` |
| `ai-agents` | `.github/instructions/ai-agents.instructions.md` | `<owner>` |

## Set up GitHub

With the `github` layer:

* Create the labels that the forms and rules use. `bug` is there already.

  ```shell
  gh label create unverified
  gh label create new
  gh label create proposal
  gh label create "breaking change"
  ```

* Under **Settings**, **General**, **Pull Requests**, set the default commit message of squash merges to the pull request title.
* For the Dependabot auto-merge: allow auto-merge, let GitHub Actions approve pull requests, and add a ruleset that requires status checks on the default branch.
* Turn on private vulnerability reporting, which `SECURITY.md` uses.

With the `dotnet` layer:

* A test project's name ends in `.UnitTests`.
* The build workflow expects one solution file. Set `SOLUTION` in it when there are more.
* The build workflow runs on Linux. To use another runner, set the repository variable `BUILD_RUNNER`. A .NET MAUI app needs one that can build its platforms.

## Update

```shell
git -C ../dotnet-best-practices pull
pwsh ../dotnet-best-practices/apply.ps1
```

The script merges what changed here into your files. It stages the changes and never commits.

| Exit code | Meaning |
|---|---|
| 0 | Done. Review and commit. |
| 1 | A person has something to merge. The script lists it. |
| 2 | It didn't run. The message says why. |

To add a layer later, run it with `-Layers`, for example `-Layers maui-app`. The layers the repo already has are updated too.

The record is `.github/best-practices.json`: the layers, and the commit they came from. Commit it.

## Keep your own exceptions

Edit the file. Updates keep your changes. Write the reason in a comment next to the change, so the next person can settle a conflict:

```ini
# Warning until the old code is renamed.
dotnet_diagnostic.IDE1006.severity = warning
```

* A file you delete stays deleted.
* When you and this repo change the same lines, git marks a conflict. Edit the file, then `git add` it.
* To stop updates for a layer, remove it from `.github/best-practices.json`. Its files stay.

## The opinionated choices

| Choice | How to change it |
|---|---|
| Tabs in C# files, spaces elsewhere | `indent_style` under `[*.{cs,csx,vb,vbx}]` in `.editorconfig` |
| No line break at the end of a file | `insert_final_newline` in `.editorconfig` |
| No `private` keyword | `dotnet_style_require_accessibility_modifiers` in `.editorconfig`, and the rule in `naming.instructions.md` |
| Naming rules fail the build, with no `_` prefix on fields | `dotnet_diagnostic.IDE1006.severity` and the `dotnet_naming_` lines in `.editorconfig` |
| Braces are required | `dotnet_diagnostic.IDE0011.severity` in `.editorconfig` |
| NUnit for unit tests | the packages in `Directory.Packages.props`, and `tests.instructions.md` |
| A fixed member order | `csharp-style.instructions.md` |
| Package versions in one file | `ManagePackageVersionsCentrally` in `Directory.Packages.props` |

## Suggest or change a rule

See [CONTRIBUTING.md](CONTRIBUTING.md). A rule that fits only one repo stays in that repo.

## Related skills

* [publish-a-release-skill](https://github.com/TheCodeTraveler/publish-a-release-skill): write release notes and publish releases.
* [copilot-max-review-skill](https://github.com/TheCodeTraveler/copilot-max-review-skill): review a pull request in depth.
* Planned: a skill that helps AI agents use fewer tokens.

## Credit and license

Many files here started in the .NET MAUI Community Toolkit and the .NET MAUI Markup Community Toolkit. Thank you to their contributors. See [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

[MIT](LICENSE)
