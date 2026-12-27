#!/usr/bin/env pwsh
# Reports how much of the repo's own code the unit tests cover: in artifacts/coverage, and in the summary of a GitHub Actions run.
[CmdletBinding()]
param(
    # The folder with the coverage files of a test run that is already done, as in build.yml. Without it, the unit tests run first.
    [string] $Results
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false

function Invoke-Dotnet {
    dotnet @args
    if ($LASTEXITCODE) { throw "Failed with exit code ${LASTEXITCODE}: dotnet $args" }
}

Push-Location (Split-Path $PSScriptRoot)
try {
    if (!$Results) {
        $Results = 'artifacts/coverage/results'
        # ReportGenerator would add the numbers of an earlier run to these.
        if (Test-Path artifacts/coverage) { Remove-Item artifacts/coverage -Recurse -Force }
        # Not the solution, so that a repo with several needs no setting. A new project counts before it is committed.
        $projects = @(git -c core.quotePath=false ls-files --cached --others --exclude-standard '*.UnitTests.csproj' | Where-Object { Test-Path -LiteralPath $_ })
        if (!$projects) { 'No *.UnitTests.csproj project, so there is no coverage.'; return }
        foreach ($project in $projects) {
            Invoke-Dotnet build $project -c Release
            # Failed tests still leave coverage to report.
            dotnet test --project $project -c Release --no-build --coverage --coverage-output-format cobertura --results-directory $Results
        }
    }

    if (!(Test-Path (Join-Path $Results '*.cobertura.xml'))) { "No coverage files in $Results."; return }

    Invoke-Dotnet tool restore
    # Generated code is in obj, or in files with these endings. The coverage tool leaves out packages itself, but not a test project
    # that another one references.
    Invoke-Dotnet reportgenerator "-reports:$Results/*.cobertura.xml" '-targetdir:artifacts/coverage' '-reporttypes:Html;MarkdownSummaryGithub;TextSummary' `
        '-assemblyfilters:-*.UnitTests' '-filefilters:-*/obj/*;-*\obj\*;-*.g.cs;-*.Designer.cs' '-title:Code coverage'

    if ($env:GITHUB_STEP_SUMMARY) {
        Get-Content artifacts/coverage/SummaryGithub.md | Add-Content $env:GITHUB_STEP_SUMMARY
    }
    else {
        Get-Content artifacts/coverage/Summary.txt
        "Line by line: $(Join-Path $PWD 'artifacts/coverage/index.html')"
    }
}
finally {
    Pop-Location
}
