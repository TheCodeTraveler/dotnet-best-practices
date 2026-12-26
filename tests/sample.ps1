#!/usr/bin/env pwsh
# Proves that the layers work together: applies all of them to an empty folder, adds a class library and
# an NUnit project, builds with warnings as errors and runs the tests, also in Turkish.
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

    Invoke-Native { dotnet new sln --name Sample }
    $solution = (Get-ChildItem -Filter 'Sample.sln*').Name
    Invoke-Native { dotnet sln $solution add --include-references false src/Sample/Sample.csproj src/Sample.UnitTests/Sample.UnitTests.csproj }

    Invoke-Native { dotnet build $solution -c Release -warnaserror }
    $isGuarded = Invoke-Native { dotnet msbuild src/Sample/Sample.csproj -getProperty:_IsTrimGuardedProject }
    if ($isGuarded -ne 'true') { throw "The library layer's trim checks are off for a class library." }
    # The commands of the build workflow.
    Invoke-Native { dotnet test --test-modules '**/bin/Release/**/*.UnitTests.dll' --report-trx --coverage --coverage-output-format cobertura --results-directory artifacts/test-results }

    # Windows ignores LANG and LC_ALL. The tr-TR test case covers Turkish there.
    if (!$IsWindows) {
        $env:LANG = $env:LC_ALL = 'tr_TR.UTF-8'
        $env:SAMPLE_CULTURE = 'tr-TR'
        Invoke-Native { dotnet test --test-modules '**/bin/Release/**/*.UnitTests.dll' }
    }
}
finally {
    Pop-Location
}

if ($isTemporary) { Remove-Item $Folder -Recurse -Force }
'The layers build and test clean.'
