---
description: 'Every package stays trim-safe and NativeAOT-safe: rules for code and MSBuild, the build guard, and how to check'
applyTo: '**/*.cs,**/*.csproj,**/*.props,**/*.targets,**/*.xml,**/.editorconfig,**/*.globalconfig,.github/workflows/*.yml'
---

# Trimming and NativeAOT

## Every change keeps the package trim-safe and NativeAOT-safe

* Every `IL2xxx`, `IL3xxx` and `IL4xxx` warning is an error in every configuration. Never put one in `NoWarn` or `WarningsNotAsErrors`, and never lower its severity.
* No reflection on types that aren't annotated, for example with `Activator.CreateInstance(Type)`, `Type.GetType(string)` or `MakeGenericType`. Use `Enum.GetValues<T>()`.
* Fix a warning by removing the reflection. If that isn't possible, annotate with `[DynamicallyAccessedMembers]`. If that isn't possible either, ask a maintainer.
* New public API works without `[RequiresUnreferencedCode]` and `[RequiresDynamicCode]`.
* An API that already shipped and can't be made trim-safe may carry the attribute that the warning names, with a maintainer's approval. Then only its callers get the warning. Offer a safe way next to it.
* A suppression needs a maintainer's approval, and proof from a trimmed and a NativeAOT run.

Why: apps are published trimmed or with NativeAOT, and they must get no warning from the package, except when they call an API that says it isn't safe.

```csharp
public static object? Create([DynamicallyAccessedMembers(DynamicallyAccessedMemberTypes.PublicParameterlessConstructor)] Type type) =>
    Activator.CreateInstance(type);
```

This is allowed because the annotation tells the trimmer to keep the constructor.

## Never weaken the build guard

`eng/library.layer.targets` checks every project that packs (a library or a .NET tool on .NET 8 or later). It sets `IsAotCompatible` to `true` when the project doesn't, and makes the trim, single-file and AOT warnings errors. The build fails when:

| Code | Cause |
|---|---|
| `TRIMGUARD001` | The trim analyzer is off |
| `TRIMGUARD002` | The AOT analyzer is off |
| `TRIMGUARD003` | The single-file analyzer is off |
| `TRIMGUARD004` | `IsAotCompatible` isn't `true` |

Fix the cause. Never disable or weaken the guard.

A class library that you don't ship, such as one for a sample app, sets `<IsPackable>false</IsPackable>` and is left out. That doesn't weaken the guard.

Why: so nobody can switch the check off by accident.

A library that uses .NET MAUI also needs `<TrimMode>full</TrimMode>` in its project file, because .NET MAUI turns the trim analyzer off otherwise. Never pass `-p:TrimMode=...` for the whole build: it overrides the project's value.

## Keep what the trimmer can't see

Embed `ILLink.Descriptors.xml` in the assembly, or add a `TrimmerRootDescriptor` item from the package's `.targets` file. A loose `linker.xml` in the package does nothing.

Why: only those two reach the trimmer of the app.

```xml
<ItemGroup>
  <EmbeddedResource Include="ILLink.Descriptors.xml" LogicalName="ILLink.Descriptors.xml" />
</ItemGroup>
```

## Platform interop

* **Android:** use `JavaCast<T>()` for a Java object whose C# type may be trimmed.
* **Apple:** members marked `[Export]` are kept already.
* **Windows:** make classes that cross into WinRT `partial`. Don't pass a collection expression to WinRT: create a `List<T>` or an array first. Define COM interfaces with `[GeneratedComInterface]` (it needs `AllowUnsafeBlocks`), not `[ComImport]`: NativeAOT has no built-in COM, and trimmed apps turn it off by default.

Why: otherwise casts fail or COM calls crash, and only in the trimmed app.

## Check with a real app

Before a PR that changes package, build or generator code, run:

```shell
pwsh eng/trim-audit.ps1
```

It packs the libraries, publishes an empty app with NativeAOT that uses the packages, and fails on each trim or AOT warning from them or their dependencies. The build workflow runs it too.

A warning passes only when it is in `$allowed` in the script. Every entry has a reason and a maintainer's approval, and goes away when the cause is fixed.

The apps use each plain .NET target of the libraries, from .NET 8 on.

Platform targets aren't checked. Publish an app of that platform with trimming, such as the sample app. In that app, name the library's assembly (not the package id) in a `TrimmerRootAssembly` item and set `TrimmerSingleWarn` to `false` to see each warning. Delete its `obj` folder before each publish, because a second publish doesn't show the warnings again.

Why: some problems show only when a whole app is published.

Checked by: the build workflow, which runs `eng/trim-audit.ps1`.

## Say which platforms support it

Say in the docs which platforms support trimming and NativeAOT. When an entry depends on a bug in someone else's code, link the bug, and update the table when it is fixed.

Why: the table goes out of date.

## When you review

Flag new reflection, bindings with a string path, new `[RequiresUnreferencedCode]` or `[RequiresDynamicCode]` attributes, suppressions, new allow list lines and a weakened check.
