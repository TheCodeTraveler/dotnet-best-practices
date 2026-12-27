#!/usr/bin/env pwsh
# Packs the libraries of this repo, publishes an empty console app with NativeAOT that uses the packages, and fails on each
# trim or AOT warning. The analyzers of a library build can't see everything, and only publishing a whole app shows the rest:
# https://learn.microsoft.com/dotnet/core/deploying/trimming/prepare-libraries-for-trimming#show-all-warnings-with-test-app
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false

# A warning to accept for now: a regular expression that matches its line, with the reason in a comment above it.
$allowed = @()

# The warnings are found by their English text.
$env:DOTNET_CLI_UI_LANGUAGE = 'en'

function Invoke-DotNet([string[]] $arguments) {
    $output = dotnet @arguments
    if ($LASTEXITCODE) { throw "dotnet $($arguments -join ' ') failed:`n$($output -join "`n")" }
    $output
}

$repoRoot = Split-Path $PSScriptRoot
$build = $app = $packages = $null
Push-Location $repoRoot
try {
    $work = Join-Path $repoRoot 'artifacts/trim-audit'
    # What an earlier run left could stand in for what this run doesn't produce.
    if (Test-Path $work) { Remove-Item $work -Recurse -Force }

    $projects = git -c core.quotePath=false ls-files --cached --others --exclude-standard -- '*.csproj'
    if ($LASTEXITCODE) { throw 'git ls-files failed.' }

    $libraries = @()
    $unchecked = @()
    foreach ($project in $projects | Where-Object { Test-Path -LiteralPath $_ }) {
        $names = 'IsPackable,IsTestProject,IsRoslynComponent,IncludeBuildOutput,PackAsTool,OutputType,TargetFramework,TargetFrameworks,PackageId,AssemblyName'
        $properties = (Invoke-DotNet 'msbuild', $project, '-p:Configuration=Release', "-getProperty:$names" | ConvertFrom-Json).Properties

        if ($properties.IsPackable -eq 'false' -or $properties.IncludeBuildOutput -eq 'false' -or $properties.OutputType -notin '', 'Library' -or
            'true' -in $properties.IsTestProject, $properties.IsRoslynComponent, $properties.PackAsTool) { continue }

        $frameworks = "$($properties.TargetFrameworks);$($properties.TargetFramework)" -split ';' | ForEach-Object Trim
        # A console app can use a plain .NET or .NET Standard target, not a platform target.
        if ($frameworks -match '^(netstandard|netcoreapp|net)\d+\.\d+$') {
            $libraries += [pscustomobject]@{ Project = $project; PackageId = $properties.PackageId; AssemblyName = $properties.AssemblyName; Frameworks = $frameworks }
        }
        elseif ($frameworks -match '^net\d+\.\d+-') { $unchecked += $project }
    }

    foreach ($project in $unchecked) {
        $message = "Not checked, because it has only platform targets: $project. Check it with an app of that platform."
        Write-Host ($env:GITHUB_ACTIONS ? "::warning::$message" : "WARNING: $message")
    }
    if (!$libraries) {
        throw 'Nothing was checked: no project here packs a library that a console app can use. If that is how this repo should be, delete eng/trim-audit.ps1.'
    }

    # Higher than any real version, so that it wins over what one library asks of another, and new in each run,
    # so that no package cache has it.
    $version = "65000.0.0-trim-audit.$([DateTime]::UtcNow.Ticks)"
    $feed = Join-Path $work 'feed'
    $build = Join-Path $work 'build'
    foreach ($library in $libraries) {
        Write-Host "Packing $($library.Project)"
        # With GeneratePackageOnBuild, "pack" doesn't build first, and finds nothing to pack.
        Invoke-DotNet 'pack', $library.Project, '-c', 'Release', '--artifacts-path', $build, '--output', $feed, '-p:GeneratePackageOnBuild=false', '-p:IncludeSymbols=false' | Out-Null
    }
    # Not with -p:PackageVersion, because tools that take the version from git, such as MinVer, overwrite it.
    foreach ($package in Get-ChildItem $feed -Filter *.nupkg) {
        $zip = [IO.Compression.ZipFile]::Open($package.FullName, 'Update')
        $entry = $zip.Entries | Where-Object FullName -Like '*.nuspec' | Select-Object -First 1
        $reader = [IO.StreamReader]::new($entry.Open())
        $nuspec = [xml]$reader.ReadToEnd()
        $reader.Dispose()
        $nuspec.package.metadata.version = $version
        # A dependency between these libraries must not bring in a published version of one.
        foreach ($dependency in $nuspec.SelectNodes("//*[local-name()='dependency']")) {
            if ($dependency.id -in $libraries.PackageId) { $dependency.version = $version }
        }
        $stream = $entry.Open()
        $stream.SetLength(0)
        $nuspec.Save($stream)
        $stream.Dispose()
        $zip.Dispose()
        Rename-Item $package "$($nuspec.package.metadata.id).$version.nupkg"
    }

    $app = Join-Path $work 'app'
    New-Item -ItemType Directory -Force $app | Out-Null
    # The app is a stranger to this repo, so it takes none of its build settings or package versions.
    foreach ($file in 'Directory.Build.props', 'Directory.Build.targets', 'Directory.Packages.props') {
        Set-Content (Join-Path $app $file) '<Project />'
    }

    # NuGet.config of the repo still applies. With a package source mapping, a new source gives nothing until it is mapped too.
    Push-Location $app
    $hasMapping = (Invoke-DotNet 'nuget', 'config', 'get', 'all' | Out-String) -match '(?m)^packageSourceMapping:\r?\n(\s+clear\r?\n)?\s+packageSource '
    Pop-Location
    $patterns = -join ($libraries | ForEach-Object { "<package pattern=`"$($_.PackageId)`" />" })
    $mapping = $hasMapping ? "<packageSourceMapping><packageSource key=`"trim-audit`">$patterns</packageSource></packageSourceMapping>" : ''
    Set-Content (Join-Path $app 'NuGet.config') "<configuration><packageSources><add key=`"trim-audit`" value=`"$feed`" /></packageSources>$mapping</configuration>"

    # A package folder of its own, so that no package from an earlier run or build is used. The usual one still saves downloads.
    $packages = Join-Path $work 'packages'
    $globalPackages = (Invoke-DotNet 'nuget', 'locals', 'global-packages', '--list', '--force-english-output') -replace '^global-packages:\s*'
    $sdkFramework = "net$((Invoke-DotNet '--version').Split('.')[0]).0"
    $log = Join-Path $work 'publish.log'
    # Each .NET target of a library can have code of its own, so each gets an app.
    foreach ($framework in @($sdkFramework) + $libraries.Frameworks -match '^net([89]|\d\d)\.0$' | Sort-Object -Unique) {
        $used = @($libraries | Where-Object { $framework -in @($sdkFramework) + $_.Frameworks })
        $references = -join ($used | ForEach-Object {
                "`n    <PackageReference Include=`"$($_.PackageId)`" Version=`"$version`" />`n    <TrimmerRootAssembly Include=`"$($_.AssemblyName)`" />"
            })
        $folder = Join-Path $app $framework
        New-Item -ItemType Directory $folder | Out-Null
        Set-Content (Join-Path $folder 'TrimAudit.csproj') @"
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>$framework</TargetFramework>
    <PublishAot>true</PublishAot>
    <TrimmerSingleWarn>false</TrimmerSingleWarn>
    <RestorePackagesPath>$packages</RestorePackagesPath>
    <RestoreAdditionalProjectFallbackFolders>$globalPackages</RestoreAdditionalProjectFallbackFolders>
  </PropertyGroup>
  <ItemGroup>$references
  </ItemGroup>
</Project>
"@
        Set-Content (Join-Path $folder 'Program.cs') 'System.Console.WriteLine();'

        Write-Host "Publishing a $framework app with NativeAOT that uses: $($used.PackageId -join ', ')"
        # Without node reuse, because on Windows a build process that lives on keeps files open in the folders deleted below.
        $output = dotnet publish (Join-Path $folder 'TrimAudit.csproj') -c Release --use-current-runtime --tl:off -clp:NoSummary -nodeReuse:false
        if ($LASTEXITCODE) { throw "Publishing failed, so nothing was checked:`n$($output -join "`n")" }
        Add-Content $log $output

        # A publish that succeeds proves nothing by itself: the AOT compiler must have read each library from its package, as a whole.
        $compilerArguments = @(Get-ChildItem $folder -Recurse -Filter TrimAudit.ilc.rsp | Get-Content) -replace '\\', '/'
        foreach ($library in $used) {
            $fromPackage = "$packages/$($library.PackageId.ToLowerInvariant())/$version" -replace '\\', '/'
            $fromPackage = "$([regex]::Escape($fromPackage))/.*/$([regex]::Escape($library.AssemblyName))\.dll$"
            if ($compilerArguments -notcontains "--root:$($library.AssemblyName)" -or !($compilerArguments -match $fromPackage)) {
                throw "Nothing was checked for $($library.PackageId): the AOT compiler didn't get $($library.AssemblyName).dll from its package as a whole."
            }
        }
    }

    $warnings = @(Get-Content $log | Where-Object { $_ -cmatch '\bwarning IL\d{4}\b' } | ForEach-Object { ($_ -replace ' \[[^\[\]]+proj\]$').Trim() } | Sort-Object -Unique)
    $failures = @($warnings | Where-Object { $line = $_; !($allowed | Where-Object { $line -match $_ }) })
    if ($failures) {
        $failures | Write-Host
        throw "$($failures.Count) trim or AOT warnings, listed above. An app that uses these packages gets them too. See .github/instructions/trimming-aot.instructions.md. The full log: $log"
    }

    "No trim or AOT warnings in: $($libraries.PackageId -join ', ')"
}
finally {
    # A project in the root of the repo would compile the .cs files left in these folders. A file that is still open must not
    # change the result of the audit.
    foreach ($folder in $build, $app, $packages) {
        if ($folder -and (Test-Path $folder)) { Remove-Item $folder -Recurse -Force -ErrorAction Continue }
    }
    Pop-Location
}
