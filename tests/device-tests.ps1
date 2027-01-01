#!/usr/bin/env pwsh
# Proves the device-tests layer on one platform. It applies the layers to an empty folder, as tests/sample.ps1 does, adds a small
# control library and runs eng/devices/run.ps1 as a developer does: the app as it ships, the good tests of tests/device-tests/app,
# and each way a run can break. A broken run has to fail, say why and end in time.
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('android', 'ios', 'maccatalyst', 'windows')]
    [string] $Platform,
    # An empty or missing folder to work in. By default a temporary folder that is deleted after a success.
    [string] $Folder,
    # Release, as the layer's workflow builds the app.
    [string] $Configuration = 'Release',
    # Android: the device or emulator to use, as with eng/devices/run.ps1.
    [string] $DeviceId
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false

$repoRoot = Split-Path $PSScriptRoot
$isTemporary = !$Folder
# A short name, because Windows limits the length of paths and a .NET MAUI build makes long ones.
if ($isTemporary) { $Folder = Join-Path ([IO.Path]::GetTempPath()) "dt-$([Guid]::NewGuid().ToString('n').Substring(0, 8))" }
$Folder = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Folder)
$source = Join-Path $Folder 'source'
$target = Join-Path $Folder 'MyApp'
if ((Test-Path $Folder) -and (Get-ChildItem $Folder -Force)) { throw "$Folder isn't empty." }
New-Item -ItemType Directory -Force $source, $target | Out-Null

$appName = 'MyApp.DeviceTests'
$appFolder = "tests/DeviceTests/$appName"

function Invoke-Native([scriptblock] $command) {
    & $command
    if ($LASTEXITCODE) { throw "Failed with exit code ${LASTEXITCODE}: $command" }
}

# The time limit of each run, in minutes. It covers all that XHarness does before the first test: on a GitHub runner with a new iOS
# simulator, finding the simulator, installing and starting the app took 2 to 8 minutes.
$timeoutMinutes = $Platform -eq 'ios' ? 15 : 3
# iOS: the one simulator of all runs, as a CI job has one. Creating and booting one takes minutes on a GitHub runner.
$simulator = $null

# The processes of this run's app that are still there.
function Get-LeftoverApp {
    if ($Platform -eq 'maccatalyst') {
        ps -axww -o command= | Where-Object { $_.Contains((Split-Path $Folder -Leaf)) -and $_.Contains("$appName.app/Contents/MacOS/") }
    }
    elseif ($Platform -eq 'windows') {
        Get-Process -Name $appName -ErrorAction Ignore | Where-Object Path -Like "*$(Split-Path $Folder -Leaf)*"
    }
    elseif ($Platform -eq 'android') {
        $adb = Join-Path ($env:ANDROID_HOME ?? $env:ANDROID_SDK_ROOT) 'platform-tools/adb'
        $serial = $DeviceId ? @('-s', $DeviceId) : @()
        & $adb @serial shell pidof com.example.myapp.devicetests
    }
    else {
        $services = xcrun simctl spawn $simulator launchctl list
        if ($LASTEXITCODE) { "unknown, the simulator didn't list its processes" }
        # A line starts with the process id, or with '-' for an app that has ended.
        else { $services | Where-Object { $_ -cmatch '^\d+\s.*com\.example\.myapp\.devicetests' } }
    }
}

# One run of eng/devices/run.ps1, and what is wrong with it.
function Test-Run {
    param(
        [string] $Name,
        [string] $RunPlatform,
        [string[]] $Arguments = @(),
        [int[]] $ExitCodes,
        # Total, passed, failed and skipped tests.
        [int[]] $Counts,
        # A pattern that the output must match.
        [string] $Says,
        # A run that ends before it builds has no gate.json.
        [switch] $HasNoVerdict
    )

    $results = Join-Path $target "artifacts/cases/$Name-$RunPlatform"
    $log = Join-Path $Folder "$Name-$RunPlatform.log"
    # On Windows, Windows PowerShell as in the layer's workflow: it has the cmdlets that install a packaged app.
    $shell = $IsWindows ? 'powershell' : 'pwsh'
    # One retry, as on CI, for a failure of the device or the tools, such as an iOS simulator that doesn't start an app.
    $command = @('-NoProfile') + ($IsWindows ? @('-ExecutionPolicy', 'Bypass') : @()) + @(
        '-File', 'eng/devices/run.ps1', '-Platform', $RunPlatform, '-Configuration', $Configuration,
        '-Timeout', [TimeSpan]::FromMinutes($timeoutMinutes).ToString('c'), '-InfraRetries', '1', '-Results', $results) + $Arguments
    if ($DeviceId) { $command += '-DeviceId', $DeviceId }
    if ($simulator) { $command += '-Udid', $simulator }

    # The errors of a broken run are expected, so GitHub must not mark this job with them, or add the run to the job's summary.
    $stopToken = [Guid]::NewGuid().ToString('n')
    $isBroken = 0 -notin $ExitCodes
    $stepSummary = $env:GITHUB_STEP_SUMMARY
    $env:GITHUB_STEP_SUMMARY = $null
    Write-Host "`n######## $Name ($RunPlatform)"
    if ($env:GITHUB_ACTIONS -and $isBroken) { Write-Host "::stop-commands::$stopToken" }
    $clock = [Diagnostics.Stopwatch]::StartNew()
    & $shell @command 2>&1 | ForEach-Object { "$_" } | Tee-Object -FilePath $log | Out-Host
    $exitCode = $LASTEXITCODE
    $clock.Stop()
    if ($env:GITHUB_ACTIONS -and $isBroken) { Write-Host "::$stopToken::" }
    $env:GITHUB_STEP_SUMMARY = $stepSummary

    $problems = @()
    if ($exitCode -notin $ExitCodes) { $problems += "exit code $exitCode, expected $($ExitCodes -join ' or ')" }
    # Only broken runs are timed, because the others may build first. The limit leaves room for the one retry.
    $limitMinutes = 2 * $timeoutMinutes + 4
    if ($isBroken -and $clock.Elapsed.TotalMinutes -ge $limitMinutes) { $problems += "took $limitMinutes minutes or more" }

    $output = Get-Content $log -Raw
    if ($Says -and $output -cnotmatch $Says) { $problems += "the output doesn't match '$Says'" }

    $verdictFolder = Join-Path $results $RunPlatform
    $gateFile = Join-Path $verdictFolder "$appName/gate.json"
    if ('buildOnly' -notin $Arguments -and !$HasNoVerdict) {
        if (!(Test-Path $gateFile)) { $problems += 'no gate.json' }
        else {
            $gate = Get-Content $gateFile -Raw | ConvertFrom-Json
            if ($gate.ExitCode -ne $exitCode) { $problems += "gate.json says $($gate.ExitCode)" }
            $found = @($gate.Total, $gate.Passed, $gate.Failed, $gate.Skipped) -join '/'
            if ($Counts -and $found -ne ($Counts -join '/')) { $problems += "total/passed/failed/skipped is $found, expected $($Counts -join '/')" }
            # Without whitespace, because a console can wrap lines.
            $reason = "$(@($gate.Reasons)[0])" -replace '\s'
            if ($exitCode -and (!$reason -or !($output -replace '\s').Contains($reason))) { $problems += 'no reason was printed' }
        }
    }

    $script:runs += [pscustomobject]@{
        Case     = $Name
        Platform = $RunPlatform
        Exit     = $exitCode
        Seconds  = [int]$clock.Elapsed.TotalSeconds
        Problems = $problems -join '; '
    }
    $problems | ForEach-Object { Write-Host "PROBLEM in ${Name}: $_" }
    $verdictFolder
}

# A copy, so that layers that aren't committed yet are tested too.
Copy-Item (Join-Path $repoRoot 'layers') $source -Recurse -Force
Invoke-Native { git init --quiet -b main $source }
Invoke-Native { git -C $source add -A }
Invoke-Native { git -C $source -c user.name=Sample -c user.email=sample@example.com -c commit.gpgsign=false commit --quiet -m layers }
Invoke-Native { git init --quiet -b main $target }

# Windows has two ways to start an app. The others have one.
$runPlatforms = $Platform -eq 'windows' ? @('windows-unpackaged', 'windows-packaged') : @($Platform)
$mainPlatform = $runPlatforms[0]
$runs = @()
Push-Location $target
try {
    Invoke-Native { pwsh -NoProfile -File (Join-Path $repoRoot 'apply.ps1') -Source $source -Layers every-repo,github,dotnet,library,maui,device-tests }
    New-Item -ItemType Directory src | Out-Null
    Copy-Item (Join-Path $repoRoot 'tests/device-tests/src/MyLibrary') src -Recurse

    # As the layer's README says to do it.
    Invoke-Native { dotnet new sln --name MyApp }
    $solution = (Get-ChildItem -Filter 'MyApp.sln*').Name
    $projects = @('src/MyLibrary', $appFolder) + @('Shared', 'Runners', 'Runners.SourceGen' | ForEach-Object { "tests/DeviceTests/DeviceTests.$_" })
    Invoke-Native { dotnet sln $solution add --include-references false @projects }

    # The two XHarness versions: the package in the app and the tool that runs it.
    $package = [regex]::Match((Get-Content 'tests/DeviceTests/DeviceTests.Runners/DeviceTests.Runners.csproj' -Raw), 'XHarness\.TestRunners\.Xunit"\s+Version="([^"]+)"').Groups[1].Value
    $tool = (Get-Content 'tests/DeviceTests/.config/dotnet-tools.json' -Raw | ConvertFrom-Json).tools.'microsoft.dotnet.xharness.cli'.version
    if (!$package -or $package -cne $tool) { throw "The XHarness package is '$package' and the tool is '$tool'. Keep them the same." }

    $keep = $Platform -eq 'ios' ? @('-KeepDevice') : @()
    foreach ($runPlatform in $runPlatforms) {
        $verdictFolder = Test-Run Shipped $runPlatform -ExitCodes 0 -Counts 4, 4, 0, 0 -Arguments $keep
    }
    if ($Platform -eq 'ios') {
        # The summary's title names the simulator that the run created and kept.
        $summary = Get-Content (Join-Path $verdictFolder 'summary.md') -Raw -ErrorAction Ignore
        $simulator = [regex]::Match("$summary", '\b[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}\b').Value
        if (!$simulator -or $runs[-1].Exit -eq 88) { throw "The first run left no usable simulator. Logs and results: $Folder" }
    }

    Remove-Item "$appFolder/ExampleTests*.cs"
    Copy-Item (Join-Path $repoRoot 'tests/device-tests/app/*') $appFolder -Force
    $goodCounts = $Platform -eq 'windows' ? @(10, 8, 0, 2) : @(9, 7, 0, 2)
    foreach ($runPlatform in $runPlatforms) {
        $null = Test-Run Good $runPlatform -ExitCodes 0 -Counts $goodCounts -Arguments '-TestFilter', 'Category=Good'
    }

    # From here on the app stays as it is, so nothing is built again.
    $testOnly = '-Target', 'testOnly', '-TestFilter'
    $verdictFolder = Test-Run Failing $mainPlatform -ExitCodes 1 -Counts 2, 1, 1, 0 -Arguments ($testOnly + 'Category=Failing')
    if ((Get-Content (Join-Path $verdictFolder 'summary.md') -Raw -ErrorAction Ignore) -cnotmatch 'FailingTests\.Fails') {
        $runs[-1].Problems = (@($runs[-1].Problems, "summary.md doesn't name the failed test") | Where-Object { $_ }) -join '; '
    }

    # XHarness sees no crash of a Mac Catalyst app, only that it wrote no results.
    $crashCode = $Platform -eq 'maccatalyst' ? 94 : 80
    # With the good tests, so that a crash in the middle of a run can't hide behind the tests that passed.
    $null = Test-Run Crash $mainPlatform -ExitCodes $crashCode -Arguments ($testOnly + 'SkipCategories=Failing,UiThreadException,Hang,UiThreadHang')

    # Only the Windows scripts print the exception. Elsewhere it is in the device's log, or nowhere.
    $says = $Platform -eq 'windows' ? 'This test throws on purpose where nothing catches' : $null
    foreach ($runPlatform in $runPlatforms) {
        $null = Test-Run UiThreadException $runPlatform -ExitCodes $crashCode -Says $says -Arguments ($testOnly + 'Category=UiThreadException')
    }

    $null = Test-Run Hang $mainPlatform -ExitCodes 70 -Arguments ($testOnly + 'Category=Hang')
    $leftover = @(Get-LeftoverApp)
    if ($leftover) { $runs[-1].Problems = (@($runs[-1].Problems, "the app is still running: $leftover") | Where-Object { $_ }) -join '; ' }

    # Only Android ends an app whose UI thread stops answering. Elsewhere such a test ends at the time limit, like any hang.
    if ($Platform -eq 'android') {
        $null = Test-Run UiThreadHang $mainPlatform -ExitCodes 80 -Says 'The UI thread has not answered' -Arguments ($testOnly + 'Category=UiThreadHang')
    }

    $null = Test-Run Empty $mainPlatform -ExitCodes 94 -Arguments ($testOnly + 'Category=Empty')

    $binlogs = Join-Path $Folder 'unknown-category-logs'
    $null = Test-Run UnknownCategory $mainPlatform -ExitCodes 3 -HasNoVerdict -Says "no category 'NoSuchCategory'" -Arguments '-TestFilter', 'Category=NoSuchCategory', '-BinlogDir', $binlogs
    if (Test-Path "$binlogs/*.binlog") { $runs[-1].Problems = (@($runs[-1].Problems, 'it built before it failed') | Where-Object { $_ }) -join '; ' }

    # Last, because it changes the app.
    $null = Test-Run NeverStartsBuild $mainPlatform -ExitCodes 0 -Arguments '-Target', 'buildOnly', '-BuildArgs', '/p:NeverStarts=true'
    $neverStartsCode = @{ maccatalyst = 94; ios = 94; android = 80; windows = 80 }[$Platform]
    $null = Test-Run NeverStarts $mainPlatform -ExitCodes $neverStartsCode -Arguments ($testOnly + 'Category=Good')
}
finally {
    Pop-Location
    if ($simulator) {
        xcrun simctl shutdown $simulator
        xcrun simctl delete $simulator
    }
}

$table = $runs | Format-Table -AutoSize -Wrap | Out-String -Width 160
$table
if ($env:GITHUB_STEP_SUMMARY) {
    "### Device tests layer on $Platform`n`n``````text$table``````" | Add-Content $env:GITHUB_STEP_SUMMARY
}

if ($runs | Where-Object Problems) {
    [Console]::Error.WriteLine("The device-tests layer doesn't work on $Platform as expected. Logs and results: $Folder")
    exit 1
}

if ($isTemporary) { Remove-Item $Folder -Recurse -Force }
"The device-tests layer works on $Platform."
# The last native command was a broken run, and a pwsh step on GitHub ends with its exit code.
exit 0
