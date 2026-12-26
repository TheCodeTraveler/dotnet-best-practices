# Copilot instructions

The rules of this repository are in [AGENTS.md](../AGENTS.md) and [.github/instructions/](instructions/). Read them before you write or review code. Each instruction file says at the top which files it covers.

## When you review, flag these

- A comment that says what the code does instead of why.
- A change in behavior without a test.
- A pull request title that doesn't say what the diff changes. Suggest a better one.
- A fixed issue without a `- Fixes #N` line, or a closing keyword before an issue that the pull request doesn't fix.
- A change that can break users without a "Breaking changes and release notes" section.

In C# code, also flag:

- `is { }`, also nested. Use a type pattern or `is not null`.
- The null-forgiving operator `!`, except in a test that passes null on purpose.
- A `Task` or `ValueTask` that nothing awaits or observes, and an `async` lambda passed as an `Action`.
- Members out of order. The order: fields, constructors, finalizers, delegates, events, enums, interfaces, extension blocks, properties, indexers, conversion operators, operators, methods, structs, classes. Then by access, from public to private; static before instance; readonly before other fields. The full rule is in [csharp-style.instructions.md](instructions/csharp-style.instructions.md).
- Keywords, URLs, file names or data formats handled with the current culture.

## What not to flag

A far-fetched edge case that no real app would hit is never a blocker. Mention it once at most, as low and optional.
