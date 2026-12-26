---
description: 'Source generators and analyzers: marker attributes, values that can be compared, plain text output, diagnostics in analyzers, and tests'
applyTo: '**/*Generator*/**/*.cs,**/*Generator*.cs,**/*Analyzer*/**/*.cs,**/*CodeFix*/**/*.cs'
---

# Source Generators

An incremental generator runs inside the developer's IDE and in every build of their app. The IDE runs it again after edits that have nothing to do with it, so a careless generator slows down typing. Many of these rules come from the C# team's [Incremental Generators Cookbook](https://github.com/dotnet/roslyn/blob/main/docs/features/incremental-generators.cookbook.md). Read it before you write or change a generator.

The rules apply to every new generator and to the parts of a generator that you change. Don't copy an existing generator without checking it against them, and don't rework old ones as a side effect of another PR.

## Find the code through a marker attribute
<!-- since 2026-12-26 -->

* Implement `IIncrementalGenerator`, never `ISourceGenerator`.
* Let developers mark their code with an attribute, and find it with `SyntaxProvider.ForAttributeWithMetadataName`. The C# team says it is at least 99 times more efficient than `CreateSyntaxProvider`, because Roslyn looks only at code that has the attribute.
* Never look for classes through an interface, a base class, or an attribute on a base type.
* Seal the attribute. On a new attribute, set `Inherited = false` when only the marked class gets code.
* Put the attribute into the library's assembly. If a generator has to add its own marker type to the app, put `Microsoft.CodeAnalysis.EmbeddedAttribute` on it (`AddEmbeddedAttributeDefinition`), so that projects with `InternalsVisibleTo` don't see it twice.

Why: a search runs over every class of the app after every edit, and that work can't be cached. The attribute also states what the developer wants, so an analyzer can say why nothing was generated.

```csharp
[Generator]
public sealed class GreetingGenerator : IIncrementalGenerator
{
    public void Initialize(IncrementalGeneratorInitializationContext context)
    {
        var models = context.SyntaxProvider.ForAttributeWithMetadataName(
            "MyLibrary.GreetingAttribute",
            static (node, _) => node is ClassDeclarationSyntax,
            static (attributeContext, _) => GreetingModel.From((INamedTypeSymbol)attributeContext.TargetSymbol));

        context.RegisterSourceOutput(models, static (output, model) => output.AddSource(model.HintName, model.ToSource()));
    }
}

sealed record GreetingModel(string? Namespace, string ClassName)
{
    public string HintName => $"{Namespace ?? "global"}.{ClassName}.g.cs";

    public static GreetingModel From(INamedTypeSymbol type) =>
        new(type.ContainingNamespace.IsGlobalNamespace ? null : type.ContainingNamespace.ToDisplayString(), type.Name);

    public string ToSource()
    {
        var namespaceLine = Namespace is null ? "" : $"namespace {Namespace};";

        return $$"""
            #pragma warning disable
            #pragma warning restore IL2026, IL3050
            {{namespaceLine}}

            partial class {{ClassName}}
            {
                public static global::System.String Greet() => "Hello from {{ClassName}}";
            }
            """;
    }
}
```

A generator targets `netstandard2.0`, so `record`s need an `IsExternalInit` class in `System.Runtime.CompilerServices`.

This sample handles top-level, non-generic classes. Nested and generic types need their containing types in the output and in the file name.

An attribute can't mark a method call. A generator that replaces calls to the library's own methods (`[InterceptsLocation]`) therefore looks for the calls:

* Compare the method's name in the syntax first, and ask for its symbol only when the name matches.
* The method has to work without the replacement too. Code that another generator writes calls the method itself.

### Reference the oldest Roslyn that you support
<!-- since 2026-12-26 -->
Reference the `Microsoft.CodeAnalysis.CSharp` version of the oldest SDK that you support (5.12.0 for SDK 11.0.100), and raise it only on purpose.

Why: an older compiler doesn't load a generator that was built against a newer one (CS9057). The app gets no generated code, and the generator's own tests still pass.

## Everything it writes is culture-invariant
<!-- since 2026-11-07 -->

Everything that a generator, analyzer or code fix writes is independent of the culture, deterministic and safe for trimming.

Why: it runs in the developer's culture. Turkish casing has produced code that doesn't compile.

## Pass values that can be compared
<!-- since 2026-12-26 -->

* Pass `record`s with `string`, `bool`, `enum` and number members between the steps.
* Never pass an `ISymbol`, a `SyntaxNode`, a `Location` or a `Compilation`. Read what you need in the first `transform`, and store it as text.
* Arrays, `ImmutableArray<T>` and `List<T>` compare by reference. Wrap them in an `EquatableArray<T>`.
* `CompilationProvider` changes with every edit. Reduce it to a small, comparable value in the very next `Select`, or don't use it.

Why: Roslyn skips the rest of the work only when a step returns a value that equals the previous one.

```csharp
readonly struct EquatableArray<T>(ImmutableArray<T> items) : IEquatable<EquatableArray<T>> where T : IEquatable<T>
{
    public ImmutableArray<T> Items => items.IsDefault ? ImmutableArray<T>.Empty : items;

    public bool Equals(EquatableArray<T> other) => Items.SequenceEqual(other.Items);

    public override bool Equals(object? obj) => obj is EquatableArray<T> other && Equals(other);

    public override int GetHashCode() =>
        Items.Aggregate(17, static (hash, item) => unchecked((hash * 31) + (item?.GetHashCode() ?? 0)));
}
```

## Write plain text
<!-- since 2026-12-26 -->

* Write the code as text, with a raw string literal or a small wrapper around `StringBuilder` that keeps the indentation. Don't build `SyntaxNode`s, and don't call `NormalizeWhitespace`.
* Write types with `global::`.
* Give each file a hint name that is unique without regard to upper and lower case, also for nested and generic types and for two classes of the same name.
* Start a generated file with `#pragma warning disable`, then turn the trimming and AOT codes back on with `#pragma warning restore`. A test keeps that list equal to the codes that are errors in your build.

Why: `NormalizeWhitespace` is slow. With `global::`, a class of the app with the same name can't change the meaning. The app developer can't fix generated code, but must still see trimming problems.

## Only add code
<!-- since 2026-12-26 -->

A generator only adds code. It never changes the developer's code. The one exception is a replaced call to the library's own method, when the replacement gives the same result. It never relies on what another generator writes.

Why: generators don't see each other's output.

## Report problems in an analyzer
<!-- since 2026-12-26 -->

* Diagnostics come from a separate analyzer, with its code fix. Share the check between the generator and the analyzer, so that they never disagree.
* A generator never throws for code that a developer can write, also not half-typed code.

Why: a diagnostic needs a source position, which changes with nearly every edit, so the generator's result can't be reused. After an exception, the app gets none of the generated code.

## Tests
<!-- since 2026-12-26 -->

Tests prove that:

* the generated code compiles without warnings (the tests remove the `#pragma` header first);
* an edit in an unrelated file reuses every cached output (`TrackedOutputSteps` are all `Cached` or `Unchanged`);
* an edit of one marked class writes only that class's file again;
* no value between the steps holds a symbol, a syntax node, a location or a compilation;
* the output is the same under `tr-TR`.

Why: a slow generator slows down every edit in every app that uses it.

Keep the generated output of the tests in the repo, with a switch that writes it again. Read the diff before you commit it. Never edit generated output by hand; change the generator.

# Analyzers

## Report only what the code proves

An analyzer stays silent when in doubt. Every pattern that it reports, and every similar one that it must not report, has a test. A test also fails when an API that the analyzer finds by name changes.

## Ship a code fix
<!-- since 2026-12-22 -->

A new analyzer comes with a code fix in the same PR, including Fix All. If a case has no safe fix, say so in the PR.

## Severity shows what happens
<!-- since 2026-12-25 -->

A misuse that crashes the app is an error. A call that silently does nothing is a warning. For code that depends on the platform, `OperatingSystem.Is...` checks silence the warning, and the code fix writes the check.

## New errors on shipped API
<!-- since 2026-12-05 -->

On an API that already shipped, a new error reports only code that can't do what it says. Odd code that works stays silent. Such an error is not a breaking change. Never weaken a diagnostic so that wrong code keeps building.

Why: apps that work must keep building.

## Don't guard against opt-outs
<!-- since 2026-11-27 -->

Write no code, tests or docs for developers who turn analyzers off or suppress an error on purpose.

Why: it is their own choice, and it affects almost nobody.

## When you review

Report a new generator, or a new step in an existing one, that breaks one of these rules, and name the rule. A scan of all classes needs a reason in the PR description that says why an attribute can't do the job.
