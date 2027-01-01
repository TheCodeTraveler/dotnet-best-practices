---
description: 'Rules for libraries and NuGet packages: OS version limits, app launch, obsolete APIs, public API, versions'
applyTo: '**/*.cs,**/*.csproj,**/*.props,**/*.targets,**/global.json'
---

# Libraries

See also [trimming-aot.instructions.md](trimming-aot.instructions.md).

## Mark OS version limits
<!-- since 2026-12-03 -->

When a feature needs a newer OS than the library's minimum, mark every public way in with `[SupportedOSPlatform("<platform><version>")]`: interface members, static wrappers, implementation classes and extension methods.

* In a project with platform targets, put the attribute under that platform's `#if`.
* In a project with only a plain .NET target, also name every other supported platform, without a version.
* Keep the check at run time and its documented error. State the minimum in the XML docs. Test both sides of the version.
* Don't suppress CA1416. Guard the call.

Why: developers get the warning when they build, not a failure on a user's device. A list of platforms makes the API unsupported on every platform that it doesn't name. The check at run time stays, because a warning can be suppressed.

```csharp
#if ANDROID
[SupportedOSPlatform("android33.0")]
#endif
public static void Recognize()
{
#if ANDROID
    if (!OperatingSystem.IsAndroidVersionAtLeast(33))
    {
        throw new PlatformNotSupportedException("Needs Android 13 (API 33) or later.");
    }
#endif
}
```

## Do nothing at app launch
<!-- since 2026-12-22 -->

Library code and generated code do nothing when the app starts: no module initializers, no registration up front, no assembly scanning. Set things up on first use. If something must run at startup, keep its cost constant and measure it.

Why: launch time matters a lot on mobile.

## Obsolete APIs
<!-- since 2026-11-26 -->

* The `[Obsolete]` message names the replacement and says that the API goes away in the next .NET major release.
* Remove obsolete APIs only in that upgrade, with their tests, samples and docs, and list them under breaking changes. Never in a minor or patch release.
* Until then, the old API keeps working as before.

```csharp
[Obsolete("Use SaveAsync instead. Save will be removed in the next .NET major release.")]
public void Save()
{
}
```

## XML docs on every public member
<!-- since 2026-12-07 -->

Say in plain words what it is, when to use it instead of the alternatives, its units and limits, the thread it runs on, and who disposes what. Explain platform terms. Missing or broken docs fail the build.

Why: developers meet an API in IntelliSense first.

## Name public API for IntelliSense

* Read each new public name the way an app developer sees it in IntelliSense.
* Expose one fact, not two members that always change together.
* Use an `enum` when a `bool` reads well for only one of its values: `ConnectionState.Closing`, not `IsOpen == false`.
* Name members that belong together the same way.
* After a release, method and parameter names never change.

Why: app developers meet the name in IntelliSense, without the code behind it.

## Units in names

Put the unit in a property name only when platforms disagree about it or it isn't obvious. Use the unit that most people know, for example `PressureInHectopascals`.

Why: platforms don't agree on units, for example for air pressure.

## Pin the oldest versions that you support

Pin the first SDK of the .NET major, and depend on the oldest framework release that you support. Raise a pin only when a fix or a feature needs it, and write the reason next to it.

Why: apps can then use any later release.

When the repository uses Dependabot, list these packages under `ignore` in `.github/dependabot.yml`. Otherwise Dependabot raises them, and an auto-merge takes it.

## OS minimums match the framework
<!-- since 2026-10-23 -->

Support the same minimum OS versions as the framework you build on. Document every exception. Never claim a version that no device or CI run can test.

Why: a minimum that nobody tests isn't support.

## Keep what the last release does
<!-- since 2026-11-15 -->

A deliberate change of behavior needs a maintainer's approval and a note in the release notes. Correcting a result that is clearly wrong is a bug fix.

Why: apps depend on what the released version does.

## Versions
<!-- since 2026-11-22 -->

* A breaking change makes a new major version, a feature a minor one, and fixes alone a patch.
* Packages that depend closely on each other share one version.
* A new .NET major is a new library major.
* Never release on a preview of .NET.

## The next .NET major
<!-- since 2026-11-22 -->

Prepare it in a draft PR during the previews. Merge it after the final release. A bot never raises the .NET major, the SDK pin or the target frameworks, and never takes a preview or beta. The same PR deletes every `[Obsolete]` API and every dead `#if`.

Why: on release day only a review and a CI run are left.

## Supported .NET and C# versions
<!-- since 2026-12-23, widened 2027-01-01 -->

The library doesn't guarantee backwards compatibility beyond the .NET version it targets, and that includes its C# version.

* Code, tests, docs and release notes cover the targeted .NET version and the C# version that comes with it. They don't cover an older .NET version or an older `LangVersion` setting.
* A change that needs a newer C# feature isn't a breaking change for that reason, and needs no note for older language versions.
* Don't set `LangVersion` to `preview` in a library.
* When you review, don't ask for support, tests or notes for older versions.

Why: apps on the current .NET get that C# version by default. Without the written rule, reviewers and review bots ask for support, tests or release notes for older language versions.

## Don't build on unreleased features
<!-- since 2026-12-07 -->

Don't build on a feature of a dependency before the release that ships it, not even with code that does nothing yet. Open an issue for that release instead.

## Repair a dependency's bug only for the version that has it
<!-- since 2027-01-01 -->

A bug in a framework or dependency that is fixed only in its next major version gets a repair in the library only when a maintainer approves it. Put the repair and its tests inside `#if NET<current>_0`, for example `#if NET11_0`. The upgrade to the next .NET major then leaves it out by itself.

A bug that the dependency fixes in a release that ships soon gets no repair. Update the dependency instead.

Why: a repair that nobody remembers to delete outlives the bug.

## Culture parameters

An API that takes a `CultureInfo` uses it, not the current culture. Document what `null` means.

## ConfigureAwait

Use `ConfigureAwait(false)`, unless the code must continue on the UI thread.

Why: it avoids needless thread switches and deadlocks.

## Explicit API (optional)
<!-- since 2026-12-22 -->

When an API gets shorter by leaving out something that matters (a position, an order, a default), prefer the explicit form. A method or parameter never does more than its name says; add a new method with an honest name instead.

Why: implicit behavior is confusing to read, debug and build on.

## Fluent extension methods (optional)

For fluent libraries only. A fluent extension method sets one thing and returns the same object, typed as the caller's type. Constrain it to the most general type that has the property. Name it after the property, without `Set` or `With`. Check stored delegates for null.

Why: calls can be chained without losing the type.

```csharp
public static TWidget Title<TWidget>(this TWidget widget, string title) where TWidget : Widget
{
    widget.Title = title;
    return widget;
}
```
