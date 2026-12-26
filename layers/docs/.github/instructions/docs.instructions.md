---
description: 'Documentation: every change to public API or behavior has a docs change. Organization, samples, facts, text, pictures and review'
applyTo: '**/*.cs,**/*.xaml,**/*.md'
---

# Documentation

For repos with published docs. These rules are for what you add or change; you don't have to correct the rest of a page.

## Every change has a docs change
<!-- since 2026-11-05 -->

Every PR that changes public API or behavior comes with a docs change, linked in the PR checklist. If the docs are published separately, open their PR as a draft and keep it a draft until the release ships. Update it when the API changes. A fix that makes the code do what the docs already say, or a change that users don't notice, needs none: write "not needed" and the reason.

Why: the docs describe behavior that ships only with the next release.

## Compile and run every sample

Compile and run every sample that you add or change, in a new app, not in the repo's sample app. Show every `using` and XAML prefix that a new app lacks. Use nothing internal, nothing from the sample app, nothing obsolete and no picture from a website.

Why: wrong samples are the most common mistake in docs, and developers copy them. The sample app hides mistakes.

## No null-forgiving operator in samples
<!-- since 2026-12-21 -->

No published sample uses the null-forgiving operator or the empty pattern `is { }`, except to show what not to do. That covers docs, XML docs, READMEs, wikis, release notes and the code that a code fix writes.

Why: developers copy samples, and the operator hides a warning instead of handling null.

```csharp
if (sender is Button button)
{
    button.IsEnabled = false;
}
```

## Samples in .NET MAUI apps

* Set `x:DataType`, and bind with lambdas in C#.
* Set `BindingContext` before you use it.
* Make controls that the user edits bind both ways.
* Give a command its parameter.
* Set the row and column of each view in a `Grid`.
* Check the light and the dark theme.
* Use names from a real app, never `Foo`.

Why: each of these makes a sample fail without an error.

## Organize for readers

Organize the docs by what a developer looks for, with one page per feature, never by class or file name. Split a page only for a part that people search for by its own name.

Why: a developer who wants to make a button searches for "Button".

## Keep a change map
<!-- since 2026-12-25 -->

Keep a table that says which pages each kind of code change needs: new feature, new member, changed default, obsolete or removed API, experimental API, new diagnostic, new permission, moved namespace, new platform, fixed bug. If something fits no row, follow the most similar one and add a row in the same PR. Never bend an existing row.

Why: strict for what exists today, flexible for what is new.

## Keep the page format

Every kind of page has a fixed format, with one page as the model. Change only what you add.

## Take facts from the code

Copy names, types, defaults and limits from the code of the PR, never from memory. Prove every other statement with the source or a run. A table lists every public member with its default, what null or a wrong value does, and which exceptions it throws. Say on which platforms a feature works, and what happens on the others.

## Write plainly

* Short, plain sentences in American spelling. No "simply", "just" or "easily".
* When a behavior changed, name the last release that had the old one, not "now" or "previously".
* Don't guess the next version number, and don't mention PRs.
* Links to your own pages are relative. Links to Microsoft Learn have no language in them.

Why: many readers' first language isn't English.

## Known bugs and experimental API

No sample depends on a bug. If readers would run into one, say so in one sentence with "currently" or "yet", and link the issue. Mark an experimental API with a note that says it can still change.

Why: the sentence is easy to find when the bug is fixed.

## Pictures

Add a picture when it shows more than words can. Take it from the page's own sample running the new code, in the light theme, cut to the content. Don't draw or edit it. Write alt text. Take it again when the look changes.

## Moved pages

When a page moves or goes away, add a redirect in the same PR, keep the headings that other links open, and update the menu.

## Review the docs with the code

Reviewers, people and AI, open the docs change and compare its names and defaults with the code. They flag a missing docs link. If they can't read the docs change, they say so.

Why: never assume that the docs are fine.

## Explicit examples (optional)
<!-- since 2026-12-25 -->

When a shortcut picks something for the reader, write the explicit form in the examples. Describe the shortcut once, and recommend the explicit form in a friendly way.

Why: the shortcut hides which member is used.
