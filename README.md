# dotnet-best-practices

Rules, settings and workflows for .NET and .NET MAUI repos. Copy them into a new or an existing repo, and update them later.

It is for people who start .NET projects, or look after them, and want the same good defaults for people and AI agents. It is opinionated: see [the choices](#the-opinionated-choices) and change what you don't like.

## The layers

Pick the layers a repo needs. You don't have to take them all. Start with `every-repo`.

| Layer | For | What it adds |
|---|---|---|
| `every-repo` | every repo | `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`, Copilot instructions, `.gitignore`, `.gitattributes` |
| `github` | repos on GitHub | pull request and issue templates, security policy, Dependabot and its auto-merge, pull request and CI rules, and a weekly [update pull request](#updates-by-pull-request) |
| `dotnet` | .NET code | `.editorconfig`, shared MSBuild and package files, `global.json`, a build and test workflow that shows code coverage, bots that format the code and build with the newest .NET every night, C# rules |
| `library` | libraries shipped as packages | XML docs, trimming and NativeAOT checks in every build and with a published app, library rules |
| `maui` | .NET MAUI apps, controls and libraries | platform file suffixes, XAML errors, [16 KB page checks](layers/maui/.github/instructions/maui.instructions.md#android-apps-work-with-16-kb-memory-pages) for Android apps, MAUI, memory leak and sample page rules |
| `generators` | source generators, analyzers and code fixes | source generator rules |
| `device-tests` | code that needs a device, such as MAUI handlers and platform APIs | a test app for Android, iOS, Mac Catalyst and Windows, the scripts and CI workflow that run it, a [nightly bot for newer Xcode and OS versions](#newest-xcode-and-os-versions), device test rules |
| `docs` | repos with written docs | documentation rules |
| `ai-agents` | repos where AI agents work | rules for AI agents |

`library`, `maui`, `generators` and `device-tests` need `dotnet`. It imports their MSBuild parts (`eng/*.layer.props` and `eng/*.layer.targets`). `device-tests` needs `maui` too.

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
git init -b main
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

   Also replace `net11.0` with `$(NetVersion)` in its target framework, for example `$(NetVersion)` or `$(NetVersion)-android`, so that a .NET upgrade changes one line.
3. With the `library` layer, every public type and member needs XML docs. Document `Class1`, or delete it. A class library that you don't ship as a package sets `<IsPackable>false</IsPackable>` instead.
4. Format the code. Templates use spaces and braces differently. [Why the exclusions](layers/dotnet/.github/instructions/csharp-style.instructions.md#formatting):

   ```shell
   dotnet format --exclude-diagnostics CS0612 CS0618 CS0672 CS1062 CS1064
   ```

5. Build and test:

   ```shell
   dotnet build -c Release
   dotnet test -c Release
   ```

### A .NET MAUI app

Add the `maui` layer. Create the app with `dotnet new maui -o src/MyApp`: in the root of the repo, the template refuses to replace `.gitignore`.

A unit test project can't reference the app, because the app targets only platforms. Put the code to test in a class library, and create the projects with these commands instead of the ones above:

```shell
dotnet new classlib -o src/MyApp.Core
dotnet new nunit -o src/MyApp.Core.UnitTests
dotnet new sln -n MyApp
dotnet sln add src/MyApp src/MyApp.Core src/MyApp.Core.UnitTests
dotnet add src/MyApp reference src/MyApp.Core
```

Then do the steps above. In the test project file, reference `..\MyApp.Core\MyApp.Core.csproj`. Run the tests with `dotnet test --project src/MyApp.Core.UnitTests`.

### Test on devices

A unit test can't check a handler, a native view or a platform API. The `device-tests` layer adds a test app in `tests/DeviceTests` that runs such tests on Android, the iOS simulator, Mac Catalyst and Windows. `dotnet test` doesn't run them:

```shell
pwsh ../dotnet-best-practices/apply.ps1 -Layers every-repo,github,dotnet,maui,device-tests
```

Commit, then [set up the tests](layers/device-tests/tests/DeviceTests/README.md#set-up). Its steps add the projects to your solution and run the example tests, and say what Visual Studio needs.

## Apply to an existing repo

1. Run the same command from the root of the repo, on a clean working tree.
2. Look at what the script lists. It never overwrites a file that the repo already has. It adds that file to `ownFiles` in the record, and shows how to see the new version:

   ```text
   AGENTS.md  (this repo has its own, now listed under ownFiles. See the new one: git show 1a2b3c4d5e6f:layers/every-repo/AGENTS.md)
   ```

   Updates leave a file in `ownFiles` alone, and tell you when ours changed. To get our changes into your file, merge it and remove it from the list. An AI agent can do the merge. Review what it did.
3. With the `dotnet` layer, do these before the first build:
   * Move every package version into `Directory.Packages.props`, and remove `Version` from each `PackageReference`.
   * Merge your `Directory.Build.props` and `Directory.Build.targets` with the new ones, and keep your own settings. The files named `eng/*.layer.*` do nothing until these import them, and the script lists the ones that aren't imported.
   * MSBuild reads only the nearest `Directory.Build.props` and `Directory.Build.targets`. One in a subfolder switches the root one off for the projects there. Delete it when it only repeats the root one. Otherwise import the root one in its first line, here for the targets file:

     ```xml
     <Import Project="$([MSBuild]::GetPathOfFileAbove('Directory.Build.targets', '$(MSBuildThisFileDirectory)../'))" />
     ```

   * Add our `test` section to your `global.json`. A repo on an older .NET keeps its own SDK version, 10 or later, and its own `NetVersion`.
   * If you already have a `Directory.Packages.props`, copy our "Tests" group into it unchanged and delete your own entries for those packages. Later updates then don't conflict with your packages.
     * From NUnit 4, this moves you to NUnit 5. A test then has to `await` each `Assert.ThrowsAsync`, so it becomes `async Task`. To do that later, keep your own versions of `NUnit` and `NUnit.Analyzers`, and take the other three.
   * Remove a `StyleCop.Analyzers` reference, or its ordering rules warn in every build.
   * `NuGet.config` allows only nuget.org. Add each other package feed there, with a pattern for its packages.
   * With the `device-tests` layer, a `NuGet.config` of your own needs a [`packageSourceMapping`](https://learn.microsoft.com/nuget/consume-packages/package-source-mapping) with patterns for your sources, such as `*` for nuget.org. Without it, the restore of the device test projects fails with `NU1100`.
   * If you already have a `.config/dotnet-tools.json`, add our `dotnet-reportgenerator-globaltool` entry to it. The code coverage report needs it.
   * Rename each unit test project so that its name ends in `.UnitTests`. The build workflow runs only those, and fails when it finds only others.
   * Every test project has to run on Microsoft.Testing.Platform, because `global.json` selects it ([how](https://aka.ms/dotnet-test/mtp)).
     * NUnit projects do, once `Directory.Build.props` is merged.
     * MSTest projects need `EnableMSTestRunner` set to `true`.
     * Move xUnit v2 projects to xUnit v3, with the package `xunit.v3.mtp-v2`.
     * NUnit and xUnit projects also need the packages `Microsoft.Testing.Extensions.CodeCoverage` and `Microsoft.Testing.Extensions.TrxReport`, because the test commands in `build.yml` use their options.
     * To wait with all that, remove the `test` section from `global.json`, set `EnableNUnitRunner` to `false` in `Directory.Build.props`, and change both test commands in `build.yml` and `nightly-newest-dotnet.yml` to `dotnet test "$SOLUTION" -c Release`.
4. Delete your old issue templates (such as `bug_report.md`) and CI workflows that the new ones replace. The script doesn't list them. First move over what only your workflow does, such as a second runner or a step that selects Xcode.
5. [Fill in the placeholders](#fill-in-the-placeholders).
6. Build and test, then commit.

A rule that is new to old code can report many findings. Start those as warnings, and keep that as an exception (below) until the code is clean. A plain `dotnet format --verify-no-changes` still fails on those warnings. Add `--severity error` to the check until then. Wrong whitespace and unsorted `using` lines fail it either way. Fix them once with `dotnet format --severity error --exclude-diagnostics CS0612 CS0618 CS0672 CS1062 CS1064`.

## Fill in the placeholders

| Layer | File | Fill in |
|---|---|---|
| `every-repo` | `AGENTS.md` | `__REPO_NAME__` and the "About this repository" section |
| `every-repo` | `CONTRIBUTING.md` | `__REPO_NAME__`, `<private contact>` and the table of projects |
| `github` | `.github/SECURITY.md` | `<private contact>` |
| `ai-agents` | `.github/instructions/ai-agents.instructions.md` | `<owner>` |
| `device-tests` | `tests/DeviceTests/MyApp.DeviceTests/` | `MyApp` and `com.example.myapp.devicetests`, [when you like](layers/device-tests/tests/DeviceTests/README.md#set-up): the app runs as it is |

## Set up GitHub

With the `github` layer:

* Create the labels that the forms and rules use, here with the [GitHub CLI](https://cli.github.com). `bug` is there already.

  ```shell
  gh label create unverified
  gh label create new
  gh label create proposal
  gh label create "breaking change"
  ```

* Under **Settings**, **General**, **Pull Requests**, set the default commit message of squash merges to the pull request title.
* For the Dependabot auto-merge: allow auto-merge, let GitHub Actions approve pull requests, and add a ruleset that requires status checks on the default branch, such as `Build and Test` from the `dotnet` layer. If the ruleset also requires a review, turn on "Dismiss stale pull request approvals when new commits are pushed". In a private repository, rulesets and auto-merge need a paid GitHub plan.
* For the weekly update pull request: [store a token](#updates-by-pull-request).
* Turn on private vulnerability reporting, which `SECURITY.md` uses.
* If the repo has outside contributors, turn on Discussions: `gh repo edit --enable-discussions`. Questions and new features start there.

With the `device-tests` layer:

* In your ruleset, require the check `Device Tests`. Its [workflow](layers/device-tests/.github/workflows/device-tests.yml) runs on every pull request.
* For the nightly pull request with newer Xcode and OS versions: [set up its bot](#newest-xcode-and-os-versions).
* Each run has five jobs that build and test an app, two of them on macOS. A public repository pays nothing for GitHub's standard runners. A private one pays for the minutes, and [macOS minutes cost far more than Linux ones](https://docs.github.com/billing/reference/actions-runner-pricing).

With the `dotnet` layer:

* A unit test project's name ends in `.UnitTests`.
* The build workflow expects one solution file. Set `SOLUTION` in it when there are more.
* Each run of the build workflow shows the code coverage of the unit tests in its summary, and [your computer can too](layers/dotnet/.github/instructions/tests.instructions.md#setting-up-and-running-tests). It never fails a build. The report tool's version is in `.config/dotnet-tools.json`, where the `github` layer's Dependabot offers newer ones.
* The build workflow runs on Linux. To use another runner, change `runs-on` in `build.yml`. A .NET MAUI app needs macOS for iOS and Mac Catalyst, and Windows for its Windows target. For both, use a matrix:

  ```yaml
      strategy:
        matrix:
          os: [ xcode-27, windows-latest ]
      runs-on: ${{ matrix.os }}
  ```

  Each job of a matrix is a check of its own. In your ruleset, require `Build and Test (xcode-27)` and `Build and Test (windows-latest)`: a check named only `Build and Test` never reports then.

  `xcode-27` is GitHub's macOS runner with Xcode 27. Select the version that your iOS workload needs in a step before "Install workloads". `nightly-format.yml` and `nightly-newest-dotnet.yml` need that step too. GitHub [lists the Xcode versions of each runner](https://github.com/actions/runner-images).

  ```yaml
        - name: Select Xcode
          if: runner.os == 'macOS'
          run: sudo xcode-select -s /Applications/Xcode_27.1.app
  ```

  A runner doesn't have your signing certificates. If your app project sets `CodesignProvision`, add `Condition="'$(GITHUB_ACTIONS)' != 'true'"` to it, or its iOS build fails there.

* With the `maui` layer, the build workflow and the newest .NET bot also check each `-Signed.apk` and `-Signed.aab` that the build made for [16 KB memory pages](layers/maui/.github/instructions/maui.instructions.md#android-apps-work-with-16-kb-memory-pages). A repo without an Android app has nothing to check.
* With the `library` layer, the build workflow also runs [eng/trim-audit.ps1](layers/library/eng/trim-audit.ps1), which publishes an app with NativeAOT that uses your packages and fails on each trim or AOT warning. NativeAOT [needs a C compiler](https://learn.microsoft.com/dotnet/core/deploying/native-aot/#prerequisites), which GitHub's runners have.
  * It checks each plain .NET target from .NET 8 on. A library with only platform targets, such as most .NET MAUI controls, isn't checked. When no library can be checked, the script fails, so delete it there. Updates don't bring it back.
* The build workflow runs for pull requests, and for pushes to `main`. If your default branch has another name, change it in `build.yml`.
* For the [nightly formatting bot](layers/dotnet/.github/workflows/nightly-format.yml): under **Settings**, **Actions**, **General**, **Workflow permissions**, turn on "Allow GitHub Actions to create and approve pull requests". An organization may have to allow it first.
  * Its pull request starts no CI until someone approves the workflow runs. To start CI by itself, store a personal access token that may write contents and pull requests as the secret `FORMAT_TOKEN`: `gh secret set FORMAT_TOKEN`. The pull request then belongs to the token's owner, who can't approve it. If your ruleset requires a review, someone else has to.
  * To let the bot approve and merge its pull request when CI passes, set the variable `FORMAT_AUTO_MERGE`: `gh variable set FORMAT_AUTO_MERGE --body true`. It's off by default, and it needs three things first:
    * the secret `FORMAT_TOKEN` from above, because GitHub Actions can't approve a pull request that it opened itself. Close a pull request that the bot opened without the token.
    * auto-merge, turned on under **Settings**, **General**.
    * a ruleset on the default branch that requires status checks, such as `Build and Test`. Without required checks, GitHub merges the pull request before CI has finished.
  * Set `SOLUTION` in `nightly-format.yml` as in `build.yml`. With a project file there, the bot formats only that project.
  * Set `runs-on` there to one runner that can build it, never to a matrix. The second job couldn't upload its changes under the same name, and no pull request would open.
  * The first pull request can be big. Ordering members only moves lines, and `dotnet format` fixes whitespace and style. Open pull requests that change the same files can get conflicts.
* The [newest .NET bot](layers/dotnet/.github/workflows/nightly-newest-dotnet.yml) builds and tests every night with the newest released .NET SDK of your major version and, if the repo needs them, the newest workloads. Package versions stay as you pinned them. While it fails, it keeps one issue open. It needs no secret, only Issues turned on.
  * Set `SOLUTION` and `runs-on` in `nightly-newest-dotnet.yml` as in `build.yml`. Add there any other step that your build needs.
  * To stop it, delete `nightly-newest-dotnet.yml`. Updates don't bring it back.
* In a public repository, GitHub [turns off scheduled workflows](https://docs.github.com/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows), such as these two bots, after 60 days without activity. Turn them on again on the **Actions** tab.

## Update

```shell
git -C ../dotnet-best-practices pull
pwsh ../dotnet-best-practices/apply.ps1
```

The script merges what changed here into your files, and keeps [what you changed](#keep-your-own-exceptions). It stages the changes and never commits.

It names the commit that it took and its date, and lists the commits since your last update that touched your layers or their bots. An old date means that your clone needs a `git pull`.

When it adds a workflow, set its `SOLUTION`, `runs-on` and extra steps as in [Set up GitHub](#set-up-github) before you commit.

* To undo a run before you commit, use `git reset --hard`.
* To go back later, `git revert` the update commit. The record goes back with it.
* To stop at a version before the newest one, add `-Ref` with the full commit id. `git -C ../dotnet-best-practices rev-parse <short id>` shows it.

| Exit code | Meaning |
|---|---|
| 0 | Done. Review and commit. |
| 1 | A person has something to merge or fix. The script lists it. |
| 2 | It stopped. The message says why. |

To add a layer later, run it with `-Layers`, for example `-Layers maui`. The layers the repo already has are updated too.

The record is `.github/best-practices.json`: the layers, the commit they came from, and your own files (`ownFiles`). Commit it.

## Updates by pull request

With the `github` layer, [a weekly bot](layers/github/.github/workflows/best-practices-updates.yml) runs the update for you. It opens one pull request with the result, and updates it until you merge it.

Store a token. Without one, the bot does only part of its job:

1. Create a [fine-grained personal access token](https://github.com/settings/personal-access-tokens/new?name=BEST_PRACTICES_TOKEN&expires_in=366&contents=write&pull_requests=write&workflows=write) for this repository only. The link fills in what it needs: write access to **Contents**, **Pull requests** and **Workflows**. Store it: `gh secret set BEST_PRACTICES_TOKEN`. When it expires, the run fails with `The process '/usr/bin/git' failed with exit code 128`. Create a new one then and store it again.
2. Without a token: under **Settings**, **Actions**, **General**, **Workflow permissions**, turn on "Allow GitHub Actions to create and approve pull requests". An organization may have to allow it first.

Without the token, the pull request starts no CI until someone approves the workflow runs. An update that changes a workflow file makes the run fail and name the files, because GitHub's own token can't push them.

With the token, the pull request belongs to the token's owner, who can't approve it. If your ruleset requires a review, someone else has to.

What the pull request shows:

* It holds what `apply.ps1` said.
* It is a draft when the script exits with 1. Finish it first: a file with a conflict is committed with its markers.
* Once a person commits to its branch, the bot leaves it alone until you merge or close it.
* If you close it without merging, the next run opens a new one.

When the script exits with 2, the run fails and its summary says why.

What you trust:

* The bot runs `apply.ps1` from the `main` branch of this repo, in a job that can read your code but can't write to your repo and doesn't get the token.
* The next job puts the files that the script changed into the pull request. With the token, the workflows in that pull request run before you merge, with your secrets. So a harmful commit here could reach them.

To stop the bot, disable it (`gh workflow disable best-practices-updates.yml`) or delete the file. Updates don't bring a deleted file back. In a public repo without activity for 60 days, GitHub turns the schedule off. Turn it on again with `gh workflow enable best-practices-updates.yml`.

## Newest Xcode and OS versions

With the `device-tests` layer, [a nightly bot](layers/device-tests/.github/workflows/nightly-newest-xcode-and-os.yml) keeps the tests current. It moves:

* the .NET workload set, together with the Xcode that it needs
* the Xcode runner image, such as `xcode-27` to `xcode-28`
* the highest Android API level that you test
* the Ubuntu and Windows runner images of the test jobs

Its changes go into one pull request, which edits only `shared.env` and `device-tests.yml`. What it can't do goes into one issue, which says what to do. It takes releases only: no beta, release candidate or preview, and no runner image that GitHub marks as preview or deprecated. A new .NET major, package versions and the workload set in `global.json` stay yours.

### Set up the bot

The bot needs Issues turned on, and a token. Without the token it opens no pull request, and the issue has the patch.

1. Create a [fine-grained personal access token](https://github.com/settings/personal-access-tokens/new?name=XCODE_AND_OS_TOKEN&expires_in=366&contents=write&pull_requests=write&workflows=write) for this repository only. The link fills in write access to **Contents**, **Pull requests** and **Workflows**. GitHub's own token can't push workflow files, and its pull requests start no CI.
2. Store the token in an environment that only your default branch may use. Run these in your repo, with the name of your default branch in place of `main`. The last one asks for the token:

   ```shell
   gh api -X PUT "repos/{owner}/{repo}/environments/xcode-and-os" -F "deployment_branch_policy[protected_branches]=false" -F "deployment_branch_policy[custom_branch_policies]=true"
   gh api -X POST "repos/{owner}/{repo}/environments/xcode-and-os/deployment-branch-policies" -f name=main
   gh secret set XCODE_AND_OS_TOKEN --env xcode-and-os
   ```

Why not `BEST_PRACTICES_TOKEN`: a workflow on any branch can read a repository secret. Only one job of this bot gets its token, to check it and to open the pull request. Approving and merging use GitHub's own token, so your ruleset still counts.

### Let its pull request merge by itself

It merges when the required checks pass, if the repo has:

* a ruleset on the default branch that requires the check `Device Tests`. The bot can't read classic branch protection.
* auto-merge and squash merging, both turned on under **Settings**, **General**.
* only if the ruleset requires a review: one required approval, with "Require approval of the most recent reviewable push" or "Dismiss stale pull request approvals when new commits are pushed". Also turn on "Allow GitHub Actions to create and approve pull requests" under **Settings**, **Actions**, **General**.

Otherwise the pull request waits for you, and the issue says why. If a rule asks for more (two approvals, a code owner, a certain team, or a review in classic branch protection), a person has to approve too, and it can't be the token's owner.

### Day to day

* Close the pull request to reject its versions. Only newer ones come after that. To get the rejected ones back: `gh workflow run nightly-newest-xcode-and-os.yml -f reopen-rejected=true`.
* If an update conflicts on a version that the bot moves, keep the newer one. That is usually yours.
* Once a person commits to its branch, the bot leaves the pull request to you. Auto-merge stays on, so if your ruleset asks for no review, your commit merges too once the checks pass.
* Closing the issue hides what it lists. A problem that turns the run red comes back while it lasts.
* To see what the bot would do, run `gh workflow run nightly-newest-xcode-and-os.yml -f dry-run=true` and read the run summary. It changes nothing.
* Two weeks before the token expires, the issue warns you. Create a new one and store it with the last command above.
* To stop the bot, disable it (`gh workflow disable nightly-newest-xcode-and-os.yml`) or delete the file. Updates don't bring a deleted file back. In a public repo without activity for 60 days, GitHub turns the schedule off. Turn it on again with `gh workflow enable nightly-newest-xcode-and-os.yml`.

### What you trust, and what it costs

* The bot's code isn't copied into your repo. Each run fetches it from this repo, at the commit in `.github/best-practices.json`, so it changes only when you merge an update. It takes only commits that are on `main` of this repo. If you take the best practices from a fork or from another branch on purpose, name it in the first lines of the script in `.github/actions/load-xcode-and-os-bot/action.yml`. A fix in the bot arrives as an update that changes only the record. The bot runs with your token: a harmful commit here could reach your repo that way.
* A private repository needs a paid GitHub plan for environment secrets, rulesets and auto-merge. The bot's short macOS job every night costs minutes there.
* If a ruleset has Copilot review each push, each push of the bot is a review, billed to the token's owner or your organization. The bot pushes when something is new, and again when `main` moved while its pull request is open.

## Keep your own exceptions

Edit the file. Updates keep what you added, and don't bring back what you removed. Write the reason in a comment next to the change, so the next person can settle a conflict:

```ini
# Warning until the old code is renamed.
dotnet_diagnostic.IDE1006.severity = warning
```

* A file you delete stays deleted.
* To keep a whole file as your own, add its path to `ownFiles` in the record. Updates leave it alone, and tell you when ours changed.
* To relax a code that `Directory.Build.props` lists as a warning that fails the build, delete it from its line. A severity in `.editorconfig` doesn't do that.
* When you and this repo change the same or neighboring lines, git marks a conflict. Edit the file, then `git add` it.
* In a conflict about a version, keep the newer one. Put your own packages in an `ItemGroup` of their own, below "Tests".
* To stop updates for a layer, remove it from the record. Its files stay.
* To add a layer, use `-Layers`, not the record. To get a deleted file back, copy it from `layers/<layer>/` in your clone and commit it. If it is listed under `ownFiles`, take it off that list. Updates then merge it again.

## The opinionated choices

| Choice | How to change it |
|---|---|
| Tabs in C# files, spaces elsewhere | `indent_style` under `[*.{cs,csx,vb,vbx}]` in `.editorconfig` |
| No line break at the end of a file | `insert_final_newline` in `.editorconfig` |
| No `private` keyword | `dotnet_style_require_accessibility_modifiers` in `.editorconfig`, and the rule in `naming.instructions.md` |
| Naming rules fail the build, with no `_` prefix on fields | `dotnet_diagnostic.IDE1006.severity` and the `dotnet_naming_` lines in `.editorconfig`, and the rule in `naming.instructions.md` |
| Braces are required | `dotnet_diagnostic.IDE0011.severity` in `.editorconfig`, and the rule in `csharp-style.instructions.md` |
| Libraries get a new major version with each .NET major, which removes obsolete APIs | "Obsolete APIs", "Versions" and "The next .NET major" in `library.instructions.md` |
| NUnit for unit tests | the packages in `Directory.Packages.props`, and `tests.instructions.md` |
| A fixed member order (StyleCop's SA1201, SA1202, SA1204, SA1214 and SA1215), put in place by a nightly pull request | `csharp-style.instructions.md` and the `SA` lines in `.editorconfig`. To stop the pull requests, delete `nightly-format.yml` |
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
