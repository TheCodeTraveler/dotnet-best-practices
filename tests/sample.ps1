#!/usr/bin/env pwsh
# Proves that the layers work together: applies all of them to an empty folder, adds a class library, a source
# generator and an NUnit project, builds with warnings as errors and runs the tests, also in Turkish.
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
public static class Keyword
{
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
			var keyword = Keyword.Format("title");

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

    # Windows ignores LANG and LC_ALL. The tr-TR test case covers Turkish there.
    if (!$IsWindows) {
        $env:LANG = $env:LC_ALL = 'tr_TR.UTF-8'
        $env:SAMPLE_CULTURE = 'tr-TR'
        Invoke-Native ([scriptblock]::Create($testCommands[1]))
    }
}
finally {
    Pop-Location
}

if ($isTemporary) { Remove-Item $Folder -Recurse -Force }
'The layers build and test clean.'
