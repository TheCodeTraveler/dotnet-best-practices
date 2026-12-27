#!/usr/bin/env pwsh
# Proves that the layers work together: applies all of them to an empty folder, adds a class library, a source
# generator and an NUnit project, builds with warnings as errors and runs the tests, also in Turkish. Then it runs the trim
# audit, eng/trim-audit.ps1, puts members in order with eng/format.ps1, and runs the 16 KB page check of the maui layer.
[CmdletBinding()]
param(
    # An empty or missing folder to work in. By default a temporary folder that is deleted after a success.
    [string] $Folder
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false

$repoRoot = Split-Path $PSScriptRoot
$isTemporary = !$Folder
if ($isTemporary) { $Folder = Join-Path ([IO.Path]::GetTempPath()) "sample-$([Guid]::NewGuid().ToString('n'))" }
$source = Join-Path $Folder 'source'
$target = Join-Path $Folder 'Sample'
if ((Test-Path $Folder) -and (Get-ChildItem $Folder -Force)) { throw "$Folder isn't empty." }
New-Item -ItemType Directory -Force $source, $target | Out-Null

function Invoke-Native([scriptblock] $command) {
    & $command
    if ($LASTEXITCODE) { throw "Failed with exit code ${LASTEXITCODE}: $command" }
}

function Set-File([string] $path, [string] $text) {
    $file = Join-Path $target $path
    New-Item -ItemType Directory -Force (Split-Path $file) | Out-Null
    [IO.File]::WriteAllText($file, $text.ReplaceLineEndings("`n") + "`n")
}

# A copy, so that layers that aren't committed yet are tested too.
Copy-Item (Join-Path $repoRoot 'layers') $source -Recurse -Force
Invoke-Native { git init --quiet -b main $source }
Invoke-Native { git -C $source add -A }
Invoke-Native { git -C $source -c user.name=Sample -c user.email=sample@example.com -c commit.gpgsign=false commit --quiet -m layers }
$layers = (Get-ChildItem (Join-Path $source 'layers') -Directory -Force).Name -join ','

Invoke-Native { git init --quiet -b main $target }
Push-Location $target
try {
    Invoke-Native { pwsh -NoProfile -File (Join-Path $repoRoot 'apply.ps1') -Source $source -Layers $layers }

    Set-File 'src/Sample/Sample.csproj' @'
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>$(NetVersion)</TargetFramework>
  </PropertyGroup>
</Project>
'@

    Set-File 'src/Sample/Keyword.cs' @'
namespace Sample;

/// <summary>Formats the keywords that programs read.</summary>
public static partial class Keyword
{
	// Generated code, which the coverage report leaves out.
	[System.Text.RegularExpressions.GeneratedRegex("^[a-z]+$")]
	private static partial System.Text.RegularExpressions.Regex Pattern();

	/// <summary>Says whether the text is a keyword.</summary>
	/// <param name="text">The text to check.</param>
	/// <returns>Whether it is one.</returns>
	public static bool IsKeyword(string text) => Pattern().IsMatch(text);

	/// <summary>Returns the keyword in upper case, the same in every culture.</summary>
	/// <param name="keyword">The keyword to format.</param>
	/// <returns>The keyword in upper case.</returns>
	public static string Format(string keyword)
	{
		ArgumentNullException.ThrowIfNull(keyword);

		return keyword.ToUpperInvariant();
	}
}
'@

    Set-File 'src/Sample.UnitTests/Sample.UnitTests.csproj' @'
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>$(NetVersion)</TargetFramework>
  </PropertyGroup>
  <ItemGroup>
    <ProjectReference Include="../Sample/Sample.csproj" />
    <PackageReference Include="NUnit" />
    <PackageReference Include="NUnit.Analyzers" />
    <PackageReference Include="NUnit3TestAdapter" />
    <PackageReference Include="Microsoft.Testing.Extensions.CodeCoverage" />
    <PackageReference Include="Microsoft.Testing.Extensions.TrxReport" />
  </ItemGroup>
</Project>
'@

    Set-File 'src/Sample.UnitTests/KeywordTests.cs' @'
using System.Globalization;
using NUnit.Framework;

namespace Sample.UnitTests;

public class KeywordTests
{
	[TestCase("en-US")]
	[TestCase("tr-TR")]
	public void Format_ReturnsInvariantUpperCaseInEveryCulture(string cultureName)
	{
		// Arrange
		var originalCulture = CultureInfo.CurrentCulture;
		CultureInfo.CurrentCulture = new CultureInfo(cultureName);

		try
		{
			// Act
			var keyword = Keyword.IsKeyword("title") ? Keyword.Format("title") : "";

			// Assert
			Assert.That(keyword, Is.EqualTo("TITLE"));
		}
		finally
		{
			CultureInfo.CurrentCulture = originalCulture;
		}
	}

	[Test]
	public void TestRun_UsesTheRequestedCulture()
	{
		// Arrange
		var requestedCulture = Environment.GetEnvironmentVariable("SAMPLE_CULTURE");

		// Act
		var culture = CultureInfo.CurrentCulture.Name;

		// Assert
		Assert.That(culture, Is.EqualTo(requestedCulture ?? culture));
	}
}
'@

    # The samples of the generator rules, as written, so that a new developer can paste them.
    $generatorRules = Get-Content (Join-Path $repoRoot 'layers/generators/.github/instructions/source-generators.instructions.md') -Raw
    $generatorSamples = @([regex]::Matches($generatorRules, '(?ms)^```csharp\r?\n(.*?)^```') | ForEach-Object { $_.Groups[1].Value })
    if ($generatorSamples.Count -ne 2) { throw "Expected the generator and EquatableArray samples, found $($generatorSamples.Count) C# blocks." }
    $roslynVersion = [regex]::Match($generatorRules, '\(([0-9]+\.[0-9]+\.[0-9]+) for SDK').Groups[1].Value
    if (!$roslynVersion) { throw 'The generator rules no longer name a Roslyn version.' }

    Set-File 'src/Sample.Generator/Sample.Generator.csproj' @"
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>netstandard2.0</TargetFramework>
    <IsRoslynComponent>true</IsRoslynComponent>
    <EnforceExtendedAnalyzerRules>true</EnforceExtendedAnalyzerRules>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Microsoft.CodeAnalysis.CSharp" PrivateAssets="all" />
  </ItemGroup>
</Project>
"@
    $packageVersions = Join-Path $target 'Directory.Packages.props'
    $ownPackages = "  <ItemGroup>`n    <PackageVersion Include=`"Microsoft.CodeAnalysis.CSharp`" Version=`"$roslynVersion`" />`n  </ItemGroup>`n</Project>"
    [IO.File]::WriteAllText($packageVersions, (Get-Content $packageVersions -Raw).Replace('</Project>', $ownPackages))

    Set-File 'src/Sample.Generator/GreetingGenerator.cs' (@'
using System.Collections.Immutable;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp.Syntax;

namespace Sample.Generator;

'@ + ($generatorSamples -join "`n"))

    Set-File 'src/Sample.Generator/IsExternalInit.cs' @'
namespace System.Runtime.CompilerServices;

static class IsExternalInit;
'@

    Invoke-Native { dotnet new sln --name Sample }
    $solution = (Get-ChildItem -Filter 'Sample.sln*').Name
    Invoke-Native { dotnet sln $solution add --include-references false src/Sample/Sample.csproj src/Sample.Generator/Sample.Generator.csproj src/Sample.UnitTests/Sample.UnitTests.csproj }

    Invoke-Native { dotnet build $solution -c Release -warnaserror }
    $isGuarded = Invoke-Native { dotnet msbuild src/Sample/Sample.csproj -getProperty:_IsTrimGuardedProject }
    if ($isGuarded -ne 'true') { throw "The library layer's trim checks are off for a class library." }
    # A netstandard2.0 project checks no code style unless the layer says so.
    Set-File 'src/Sample.Generator/Mistake.cs' @'
namespace Sample.Generator;

static class Mistake
{
	private static int count;

	public static int Next() => ++count;
}
'@
    $mistakeBuild = dotnet build src/Sample.Generator/Sample.Generator.csproj -c Release | Out-String
    if (!$LASTEXITCODE -or $mistakeBuild -notmatch 'error IDE0040') { throw "A private field built in a netstandard2.0 project:`n$mistakeBuild" }
    Remove-Item (Join-Path $target 'src/Sample.Generator/Mistake.cs')

    # The test commands of the build workflow, read from it so that the two can't differ.
    $workflow = Get-Content '.github/workflows/build.yml' -Raw
    $testCommands = @([regex]::Matches($workflow, '(?m)^[ \t]+run: (dotnet test [^\r\n]+)') | ForEach-Object { $_.Groups[1].Value })
    if ($testCommands.Count -ne 2) { throw "Expected two test commands in build.yml, found $($testCommands.Count)." }
    Invoke-Native ([scriptblock]::Create($testCommands[0]))

    # As in the build workflow, from the results of that run, and then as a person does it, with one command.
    foreach ($arguments in @(, @('-Results', 'artifacts/test-results')) + @(, @())) {
        $summaryFile = Join-Path $Folder "summary-$($arguments.Count).md"
        $previousSummaryFile = $env:GITHUB_STEP_SUMMARY
        $env:GITHUB_STEP_SUMMARY = $summaryFile
        try { Invoke-Native { pwsh -NoProfile -File eng/coverage.ps1 @arguments } }
        finally { $env:GITHUB_STEP_SUMMARY = $previousSummaryFile }
        $summary = Get-Content $summaryFile -Raw
        if ($summary -cnotmatch 'Sample\.Keyword') { throw "The coverage summary misses the repo's own code:`n$summary" }
        if ($summary -cmatch 'RegularExpressions|UnitTests|KeywordTests') { throw "The coverage summary counts generated code or tests:`n$summary" }
    }

    # Windows ignores LANG and LC_ALL. The tr-TR test case covers Turkish there.
    if (!$IsWindows) {
        $env:LANG = $env:LC_ALL = 'tr_TR.UTF-8'
        $env:SAMPLE_CULTURE = 'tr-TR'
        Invoke-Native ([scriptblock]::Create($testCommands[1]))
    }

    # The pragma hides the warning from the analyzers of the build, but not from the app that the audit publishes.
    Set-File 'src/Sample/Hidden.cs' @'
namespace Sample;

/// <summary>Creates objects by name.</summary>
public static class Hidden
{
	/// <summary>Creates an object of a type.</summary>
	/// <param name="typeName">The name of the type.</param>
	/// <returns>The object.</returns>
	public static object? Create(string typeName)
	{
#pragma warning disable IL2057, IL2072
		return Activator.CreateInstance(Type.GetType(typeName, true)!);
#pragma warning restore IL2057, IL2072
	}
}
'@
    Invoke-Native { dotnet build $solution -c Release -warnaserror }
    $audit = pwsh -NoProfile -File eng/trim-audit.ps1 2>&1 | Out-String
    if (!$LASTEXITCODE -or $audit -notmatch 'warning IL2057') { throw "eng/trim-audit.ps1 missed a hidden warning:`n$audit" }
    Remove-Item (Join-Path $target 'src/Sample/Hidden.cs')
    Invoke-Native { pwsh -NoProfile -File eng/trim-audit.ps1 }

    Set-File 'src/Sample/Counter.cs' @'
namespace Sample;

/// <summary>Counts up from a start.</summary>
public class Counter
{
	int count;
	readonly int start = 10;

	/// <summary>Returns the next number.</summary>
	/// <returns>The next number.</returns>
	public int Next() => start + ++count;
}
'@

    # Putting the readonly field first would give "name" a suffix that is still null.
    Set-File 'src/Sample/Names.cs' @'
namespace Sample;

static class Names
{
	static string suffix = "s";
	static readonly string name = CreateName();

	public static string Get() => name;

	public static void Change() => suffix = "";

	static string CreateName() => "file" + suffix;
}
'@

    # The code fix of this warning would change what the code does.
    Set-File 'src/Sample/Rethrow.cs' @'
namespace Sample;

static class Rethrow
{
	public static void Run(Action run)
	{
		try
		{
			run();
		}
		catch (InvalidOperationException exception)
		{
			Console.WriteLine(exception.Message);
			throw exception;
		}
	}
}
'@

    # The rest of the solution uses central package management, and not every repository does.
    Set-File 'src/Sample.OwnVersions/Sample.OwnVersions.csproj' @'
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>$(NetVersion)</TargetFramework>
    <ManagePackageVersionsCentrally>false</ManagePackageVersionsCentrally>
    <IsPackable>false</IsPackable>
  </PropertyGroup>
</Project>
'@
    Set-File 'src/Sample.OwnVersions/Greeting.cs' @'
namespace Sample.OwnVersions;

static class Greeting
{
	static string Get() => text;

	static readonly string text = "hello";
}
'@
    Invoke-Native { dotnet sln $solution add --include-references false src/Sample.OwnVersions/Sample.OwnVersions.csproj }
    # The script finds the solution among the files that git tracks.
    Invoke-Native { git add -A }

    $unorderedNames = Get-Content 'src/Sample/Names.cs' -Raw
    $formatOutput = pwsh -NoProfile -File eng/format.ps1 | Out-String
    if ($LASTEXITCODE) { throw "eng/format.ps1 failed:`n$formatOutput" }

    $counter = Get-Content 'src/Sample/Counter.cs' -Raw
    if ($counter -cnotmatch '(?s)readonly int start.*\bint count;.*int Next\(\)') { throw "Counter.cs isn't in order:`n$counter`n$formatOutput" }
    $greeting = Get-Content 'src/Sample.OwnVersions/Greeting.cs' -Raw
    if ($greeting -cnotmatch '(?s)readonly string text.*string Get\(\)') { throw "Greeting.cs isn't in order:`n$greeting`n$formatOutput" }
    if ((Get-Content 'src/Sample/Names.cs' -Raw).ReplaceLineEndings().TrimEnd() -cne $unorderedNames.ReplaceLineEndings().TrimEnd() -or $formatOutput -notmatch 'Not reordered: Names\.name and suffix') {
        throw "Names.cs wasn't put back as it was:`n$formatOutput"
    }

    if ((Get-Content 'src/Sample/Rethrow.cs' -Raw) -cnotmatch 'throw exception;') { throw "eng/format.ps1 changed code:`n$formatOutput" }

    Invoke-Native { git add -A }
    Invoke-Native { pwsh -NoProfile -File eng/format.ps1 }
    $secondRunChanges = git status --porcelain | Where-Object { $_ -notmatch '^. ' }
    if ($secondRunChanges) { throw "A second run changed files:`n$($secondRunChanges -join "`n")" }

    $assets = @(Get-ChildItem -Recurse -Filter project.assets.json)
    $withStyleCop = @($assets | Select-String -SimpleMatch 'StyleCop' -List)
    if (!$assets -or $withStyleCop) { throw "StyleCop is still referenced: $($withStyleCop.Path -join ', ')" }
    $buildAfterFormat = Invoke-Native { dotnet build $solution -c Release --no-incremental } | Out-String
    if ($buildAfterFormat -match 'warning SA[0-9]+') { throw "A normal build reports StyleCop warnings:`n$buildAfterFormat" }

    # The check of the maui layer on APKs made here, because building an Android app needs a workload.
    function New-Library([int[][]] $segments, [byte] $class = 2) {
        $elf = [byte[]]::new(64 + 56 * $segments.Count)
        ([byte[]](0x7F, 0x45, 0x4C, 0x46, $class, 1)).CopyTo($elf, 0)
        [BitConverter]::GetBytes([long] 64).CopyTo($elf, 0x20)
        [BitConverter]::GetBytes([int16] 56).CopyTo($elf, 0x36)
        [BitConverter]::GetBytes([int16] $segments.Count).CopyTo($elf, 0x38)
        $offset = 64
        foreach ($segment in $segments) {
            $type, $address, $size, $alignment = $segment
            [BitConverter]::GetBytes([int] $type).CopyTo($elf, $offset)
            [BitConverter]::GetBytes([long] $address).CopyTo($elf, $offset + 0x10)
            [BitConverter]::GetBytes([long] $size).CopyTo($elf, $offset + 0x28)
            [BitConverter]::GetBytes([long] $alignment).CopyTo($elf, $offset + 0x30)
            $offset += 56
        }
        , $elf
    }

    function New-Apk([string] $name, [Collections.Specialized.OrderedDictionary] $entries, [string] $compression = 'Optimal') {
        $apk = [IO.Compression.ZipFile]::Open((Join-Path $target $name), 'Create')
        foreach ($entry in $entries.GetEnumerator()) {
            $stream = $apk.CreateEntry($entry.Key, $compression).Open()
            $stream.Write($entry.Value)
            $stream.Dispose()
        }
        $apk.Dispose()
    }

    $load = 1
    $relro = 0x6474E552
    $aligned = New-Library @(, @($load, 0, 0, 16384))
    # The first and the last example at https://developer.android.com/guide/practices/page-sizes
    $relroBeforeData = New-Library @($load, 0, 0xcfaf0, 16384), @($load, 0xdfaf0, 0x4510, 16384), @($relro, 0xdfaf0, 0x1510, 1)
    $relroFillsSegment = New-Library @($load, 0, 0x680, 16384), @($load, 0x4680, 0x980, 16384), @($relro, 0x4680, 0x980, 1)
    $name = 'lib/x86_64/liba.so'
    # A filler puts the data of the next entry at 16 KB: each entry starts with 30 bytes and its name.
    $filler = [byte[]]::new(16384 - (30 + 1) - (30 + $name.Length))

    New-Apk 'good.apk' ([ordered]@{ $name = $aligned; 'lib/arm64-v8a/librelro.so' = $relroFillsSegment; 'lib/armeabi-v7a/liba.so' = (New-Library @(, @($load, 0, 0, 4096)) 1) })
    New-Apk 'stored.apk' ([ordered]@{ 'f' = $filler; $name = $aligned }) 'NoCompression'
    New-Apk 'load.apk' ([ordered]@{ $name = (New-Library @($load, 0, 0, 16384), @($load, 0, 0, 4096)) })
    New-Apk 'relro.apk' ([ordered]@{ $name = $relroBeforeData })
    New-Apk 'offset.apk' ([ordered]@{ $name = $aligned }) 'NoCompression'
    New-Apk 'empty.apk' ([ordered]@{ 'classes.dex' = $aligned })
    New-Apk 'relro.aab' ([ordered]@{ "base/$name" = $relroBeforeData })

    $output = dotnet run --file eng/check-16kb-pages.cs -- good.apk stored.apk load.apk relro.apk offset.apk empty.apk relro.aab
    $problems = @($output -match '^::error::') -join "`n"
    $expected = @(
        "::error::load.apk: $name has a LOAD segment alignment of 4096 bytes, and needs 16 KB"
        "::error::relro.apk: $name has writable data in the 16 KB page where GNU_RELRO ends"
        "::error::offset.apk: $name is stored uncompressed at an offset that is not a multiple of 16 KB"
        '::error::empty.apk: has no 64-bit native library (lib/arm64-v8a or lib/x86_64)'
        "::error::relro.aab: base/$name has writable data in the 16 KB page where GNU_RELRO ends"
    ) -join "`n"
    if ($LASTEXITCODE -ne 1 -or $problems -cne $expected) { throw "eng/check-16kb-pages.cs reported:`n$($output -join "`n")" }

    # A small app often has its project in the root, where it compiles every .cs file below it, also those in eng.
    Set-File 'App.csproj' @'
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>$(NetVersion)</TargetFramework>
  </PropertyGroup>
  <ItemGroup>
    <Compile Remove="src/**" />
  </ItemGroup>
</Project>
'@
    Invoke-Native { dotnet build App.csproj -c Release }
}
finally {
    Pop-Location
}

if ($isTemporary) { Remove-Item $Folder -Recurse -Force }
'The layers build and test clean.'
