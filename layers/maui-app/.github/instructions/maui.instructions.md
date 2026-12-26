---
description: '.NET MAUI apps and controls: native controls, flat view hierarchies, platform behavior, typed bindings, platform files'
applyTo: '**/*.cs,**/*.xaml,**/*.csproj'
---

# .NET MAUI

See also [mobile-memory-leaks.instructions.md](mobile-memory-leaks.instructions.md) and [sample-pages.instructions.md](sample-pages.instructions.md).

## Use native controls
<!-- since 2026-12-23 -->

When a platform has a native control for the job, use it through a handler. Decide for each platform separately, and build a missing one from that platform's own native classes. Draw a control, or build it from other views, only when no native control can do it, and say why in the PR. This is for new and redesigned controls; don't rewrite a shipped one only for this rule.

Why: people get the look, gestures, keyboard and screen reader support, right-to-left layout and dark theme they know, and the platform keeps them up to date.

## Keep view hierarchies flat
<!-- since 2026-12-10 -->

Never add a layout or `ContentView` only to wrap a view, for example to clip, animate, pad, color or position it. Use the view's own properties, the layout that already holds it, or a custom `ILayoutManager`. In a library, a changed depth in a shipped control is a behavior change; say so in the PR.

Why: every level adds a measure and an arrange to each layout pass, and a list pays it for every item.

```xaml
<!-- Don't -->
<ContentView Padding="12">
    <Label Text="Hello" />
</ContentView>

<!-- Do -->
<Label Padding="12" Text="Hello" />
```

## The same behavior on every platform
<!-- since 2026-12-22 -->

The same code does the same on every platform. Where native controls differ, the handler makes up for it. Test the same scenario on each platform, and list an alignment in the release notes.

Why: app developers write one code path. A platform that behaves differently is a bug to them.

## Look at visual changes
<!-- since 2026-12-21 -->

A change to something on the screen is finished only when you have looked at a real screenshot from every platform it changes. Where possible, a test checks the pixels too. Capture the screen, not a single element.

Why: tests can check the calculated shape and still pass while nothing is drawn.

## One .NET MAUI version per app

An app and the projects it references use the same .NET MAUI version.

Why: two versions in one Windows app fail the build with error PRI277.

## Typed bindings only

No bindings with a string path in C#. Use `SetBinding` with a lambda or `BindingBase.Create`. In XAML, set `x:DataType`.

Why: a string path uses reflection at run time, which fails in a trimmed app.

```csharp
label.SetBinding(Label.TextProperty, static (ProfileViewModel viewModel) => viewModel.Name);
```

## Trim mode in libraries

A library that uses .NET MAUI sets `<TrimMode>full</TrimMode>` in its own project. Never pass `-p:TrimMode=...` for the whole build.

Why: otherwise .NET MAUI switches the trim analyzer off in library builds. A global value overrides the project's.

## Platform files

In a project with several target frameworks, name a C# file for the platform it builds for:

| Suffix or folder | Builds for |
|---|---|
| `.shared.cs` | Every target (the suffix only marks the file) |
| `.net.cs`, `net/` | The target without a platform |
| `.android.cs`, `android/` | Android |
| `.ios.cs`, `ios/` | iOS |
| `.macos.cs`, `macos/` | Mac Catalyst |
| `.macios.cs`, `macios/` | iOS and Mac Catalyst |
| `.windows.cs`, `windows/` | Windows |

Example: `Clipboard.android.cs`. In a project with one target, use the plain class name.

Why: the build picks the files by their suffix (`eng/maui-app.layer.targets`).

A folder with one of these names silently drops its files from the other targets, so don't name a folder `net` for networking code.

## Build every target before you push

Build every target framework that your machine can build, and run the changed tests on each platform. CI covers the rest.

Why: code for one platform can break without the others showing it.

## Stale build output (troubleshooting)
<!-- since 2026-10-16 -->

If an iOS app crashes at launch or stays black after you switch branches, delete `bin` and `obj`, remove the app from the device and build again.

Why: the build may keep an old compiled `Info.plist`.
