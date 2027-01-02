#!/usr/bin/env pwsh
# Tests apply.ps1 against small throwaway repos. Needs only git and PowerShell 7.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false

$repoRoot = Split-Path $PSScriptRoot
$applyScript = Join-Path $repoRoot 'apply.ps1'
$workFolder = Join-Path ([IO.Path]::GetTempPath()) "apply-tests-$([Guid]::NewGuid().ToString('n'))"
New-Item -ItemType Directory $workFolder | Out-Null

# The user's own git settings (commit signing, line endings, hooks) must not change the results.
$env:GIT_CONFIG_GLOBAL = (New-Item -ItemType File (Join-Path $workFolder 'gitconfig')).FullName
$env:GIT_CONFIG_NOSYSTEM = '1'
$env:GIT_AUTHOR_NAME = $env:GIT_COMMITTER_NAME = 'Test'
$env:GIT_AUTHOR_EMAIL = $env:GIT_COMMITTER_EMAIL = 'test@example.com'

$script:failures = 0
$script:count = 0

function Invoke-Git {
    git @args
    if ($LASTEXITCODE) { throw "git $args failed." }
}

function Set-Files([string] $root, [hashtable] $files) {
    foreach ($path in $files.Keys) {
        $file = Join-Path $root $path
        New-Item -ItemType Directory -Force (Split-Path $file) | Out-Null
        [IO.File]::WriteAllText($file, $files[$path])
    }
}

function Save-Commit([string] $root, [string] $message = 'change') {
    Invoke-Git -C $root add -A
    Invoke-Git -C $root commit --quiet --allow-empty -m $message
}

function New-Repo([hashtable] $files = @{}) {
    $root = Join-Path $workFolder ([Guid]::NewGuid().ToString('n'))
    Invoke-Git init --quiet -b main $root
    if ($files.Count) {
        Set-Files $root $files
        Save-Commit $root 'start'
    }
    $root
}

function Get-Lines([string[]] $lines) { ($lines -join "`n") + "`n" }

function New-Source {
    New-Repo @{
        'layers/every-repo/AGENTS.md'              = Get-Lines 'rule one', 'a', 'b', 'c', 'd', 'e', 'rule two'
        'layers/every-repo/docs/My Notes.md'       = Get-Lines 'notes'
        'layers/every-repo/.github/PULL_REQUEST_TEMPLATE.md' = Get-Lines 'template'
        'layers/dotnet/.editorconfig'              = Get-Lines 'severity = error', '1', '2', '3', '4', '5', 'indent = tab'
        'layers/dotnet/icon.bin'                   = "PNG`0`u{1}`u{2}"
        'layers/maui/eng/devices.ps1'          = Get-Lines 'devices'
    }
}

function Invoke-Apply([string] $target, [string] $source, [string] $layers, [string[]] $moreArguments) {
    $arguments = @('-NoProfile', '-File', $applyScript, '-Source', $source)
    if ($layers) { $arguments += '-Layers', $layers }
    if ($moreArguments) { $arguments += $moreArguments }
    Push-Location -LiteralPath $target
    try { $output = pwsh @arguments 2>&1 | Out-String }
    finally { Pop-Location }
    [pscustomobject]@{ ExitCode = $LASTEXITCODE; Output = $output }
}

function Assert([bool] $condition, [string] $message) {
    if (!$condition) { throw $message }
}

function Assert-Exit($result, [int] $expected) {
    Assert ($result.ExitCode -eq $expected) "Expected exit code $expected, got $($result.ExitCode):`n$($result.Output)"
}

function Assert-Says($result, [string] $text) {
    Assert ($result.Output.Contains($text)) "Expected '$text' in:`n$($result.Output)"
}

function Read-File([string] $root, [string] $path) { [IO.File]::ReadAllText((Join-Path $root $path)) }

function Read-Record([string] $root) { Read-File $root '.github/best-practices.json' | ConvertFrom-Json }

function Test-Case([string] $name, [scriptblock] $test) {
    $script:count++
    try {
        & $test
        "pass  $name"
    }
    catch {
        $script:failures++
        "FAIL  $name`n      $($_.Exception.Message)"
    }
}

# A target that has every-repo and dotnet applied and committed.
function New-AppliedTarget([string] $source) {
    $target = New-Repo
    Assert-Exit (Invoke-Apply $target $source 'every-repo,dotnet') 0
    Save-Commit $target 'apply'
    $target
}

Test-Case 'A new repo gets every file of the chosen layers, staged, with a record' {
    $source = New-Source
    $target = New-Repo

    $result = Invoke-Apply $target $source 'every-repo,dotnet'

    Assert-Exit $result 0
    foreach ($path in 'AGENTS.md', 'docs/My Notes.md', '.editorconfig', 'icon.bin') {
        Assert (Test-Path (Join-Path $target $path)) "Missing $path"
    }
    Assert (!(Test-Path (Join-Path $target 'eng/devices.ps1'))) 'A layer that was not chosen was applied'
    $record = Read-Record $target
    Assert ($record.commit -eq (git -C $source rev-parse HEAD)) 'Wrong commit in the record'
    Assert (($record.layers -join ',') -eq 'every-repo,dotnet') 'Wrong layers in the record'
    Assert ((Read-File $target '.github/best-practices.json').Contains('"ownFiles": []')) 'No empty ownFiles list'
    Assert (!(git -C $target status --porcelain | Where-Object { $_ -notmatch '^A ' })) 'Not everything is staged'
}

Test-Case 'Changes on both sides to different lines are both kept' {
    $source = New-Source
    $target = New-AppliedTarget $source
    Set-Files $target @{ '.editorconfig' = Get-Lines 'severity = none', '1', '2', '3', '4', '5', 'indent = tab' }
    Save-Commit $target
    Set-Files $source @{ 'layers/dotnet/.editorconfig' = Get-Lines 'severity = error', '1', '2', '3', '4', '5', 'indent = space' }
    Save-Commit $source

    $result = Invoke-Apply $target $source

    Assert-Exit $result 0
    Assert-Says $result 'Changed (1)'
    $text = (Read-File $target '.editorconfig') -replace "`r"
    Assert ($text.Contains('severity = none') -and $text.Contains('indent = space')) "Lost a change:`n$text"
    $record = Read-Record $target
    Assert ($record.commit -eq (git -C $source rev-parse HEAD)) 'The record still has the old commit'
}

Test-Case 'Changes on both sides to the same line are a conflict for a person' {
    $source = New-Source
    $target = New-AppliedTarget $source
    Set-Files $target @{ '.editorconfig' = Get-Lines 'severity = none', '1', '2', '3', '4', '5', 'indent = tab' }
    Save-Commit $target
    Set-Files $source @{ 'layers/dotnet/.editorconfig' = Get-Lines 'severity = warning', '1', '2', '3', '4', '5', 'indent = tab' }
    Save-Commit $source

    $result = Invoke-Apply $target $source

    Assert-Exit $result 1
    Assert-Says $result '.editorconfig  (conflict'
    Assert ((Read-File $target '.editorconfig').Contains('<<<<<<<')) 'No conflict markers'
    Assert ([bool](git -C $target ls-files --unmerged)) 'The conflict is not marked in the index'
    Assert ((Read-Record $target).commit -eq (git -C $source rev-parse HEAD)) 'The record still has the old commit'
}

Test-Case 'A file that the repo removed stays removed' {
    $source = New-Source
    $target = New-AppliedTarget $source
    Invoke-Git -C $target rm --quiet AGENTS.md
    Save-Commit $target

    foreach ($text in 'new text', 'newer text') {
        Set-Files $source @{ 'layers/every-repo/AGENTS.md' = Get-Lines $text }
        Save-Commit $source

        $result = Invoke-Apply $target $source

        Assert-Exit $result 0
        Assert-Says $result 'AGENTS.md  (this repo removed it)'
        Assert (!(Test-Path (Join-Path $target 'AGENTS.md'))) 'The file came back'
        Save-Commit $target 'update'
    }
}

Test-Case 'Added lines stay, and a removed section stays removed, when another part of the file changes' {
    $source = New-Source
    $alpha = '# Alpha', 'one', 'two', 'three'
    $beta = '# Beta', 'four', 'five', 'six'
    Set-Files $source @{ 'layers/every-repo/AGENTS.md' = Get-Lines ($alpha + $beta + @('# Gamma', 'seven', 'eight', 'nine')) }
    Save-Commit $source
    $target = New-AppliedTarget $source
    $ours = '# Alpha', 'one', 'our own line', 'two', 'three'
    Set-Files $target @{ 'AGENTS.md' = Get-Lines ($ours + @('# Gamma', 'seven', 'eight', 'nine')) }
    Save-Commit $target

    foreach ($change in @(
            @{ Lines = '# Gamma', 'seven', 'eight', 'NINE'; Beta = $beta }
            @{ Lines = '# Gamma', 'seven', 'EIGHT', 'NINE'; Beta = '# Beta', 'four', 'five', 'six' }
        )) {
        Set-Files $source @{ 'layers/every-repo/AGENTS.md' = Get-Lines ($alpha + $change.Beta + $change.Lines) }
        Save-Commit $source

        $result = Invoke-Apply $target $source

        Assert-Exit $result 0
        $text = Read-File $target 'AGENTS.md'
        Assert ($text -ceq (Get-Lines ($ours + $change.Lines))) "Wrong merge:`n$text"
        Save-Commit $target 'update'
    }
}

Test-Case 'A file that the layer removed is removed, or kept when the repo changed it' {
    $source = New-Source
    $target = New-AppliedTarget $source
    Set-Files $target @{ 'AGENTS.md' = Get-Lines 'our own rule' }
    Save-Commit $target
    Invoke-Git -C $source rm --quiet layers/every-repo/AGENTS.md 'layers/every-repo/docs/My Notes.md'
    Save-Commit $source

    $result = Invoke-Apply $target $source

    Assert-Exit $result 1
    Assert-Says $result 'AGENTS.md  (removed from the layer, but changed here'
    Assert (Test-Path (Join-Path $target 'AGENTS.md')) 'The changed file was removed'
    Assert (!(Test-Path (Join-Path $target 'docs/My Notes.md'))) 'The unchanged file was kept'
}

Test-Case 'An existing repo keeps its own files and hears which ones to merge' {
    $source = New-Source
    $target = New-Repo @{
        'AGENTS.md'                        = Get-Lines 'ours'
        'docs/My Notes.md'                 = Get-Lines 'notes'
        '.github/pull_request_template.md' = Get-Lines 'ours'
    }

    $result = Invoke-Apply $target $source 'every-repo'

    Assert-Exit $result 1
    Assert-Says $result 'AGENTS.md  (this repo has its own'
    Assert-Says $result 'docs/My Notes.md  (already the same)'
    Assert-Says $result '.github/pull_request_template.md  (this repo has its own'
    Assert-Says $result ':layers/every-repo/AGENTS.md'
    Assert ((Read-File $target 'AGENTS.md') -eq (Get-Lines 'ours')) 'Its own file was overwritten'
    Assert ((Read-Record $target).commit -eq (git -C $source rev-parse HEAD)) 'Wrong commit in the record'
}

Test-Case 'An ignored file that is already there is left alone' {
    $source = New-Source
    $target = New-Repo @{ '.gitignore' = Get-Lines 'AGENTS.md' }
    Set-Files $target @{ 'AGENTS.md' = Get-Lines 'ours' }

    $result = Invoke-Apply $target $source 'every-repo'

    Assert-Exit $result 1
    Assert ((Read-File $target 'AGENTS.md') -eq (Get-Lines 'ours')) 'Its own file was overwritten'
}

Test-Case 'A layer can be added later, next to updates of the layers that the repo has' {
    $source = New-Source
    $target = New-AppliedTarget $source
    Set-Files $source @{ 'layers/every-repo/docs/My Notes.md' = Get-Lines 'new notes' }
    Save-Commit $source

    $result = Invoke-Apply $target $source 'maui'

    Assert-Exit $result 0
    $staged = @(git -C $target -c core.quotePath=false diff --cached --name-status) -join "`n"
    $expected = "M`t.github/best-practices.json", "M`tdocs/My Notes.md", "A`teng/devices.ps1" -join "`n"
    Assert ($staged -eq $expected) "Staged:`n$staged"
    Assert (((Read-Record $target).layers -join ',') -eq 'every-repo,dotnet,maui') 'Wrong layers in the record'
}

Test-Case 'Running again with nothing new changes nothing' {
    $source = New-Source
    $target = New-AppliedTarget $source

    $result = Invoke-Apply $target $source

    Assert-Exit $result 0
    Assert-Says $result 'Already up to date.'
    Assert (!(git -C $target status --porcelain)) 'Something changed'
}

Test-Case 'A binary file is added and updated' {
    $source = New-Source
    $target = New-AppliedTarget $source
    Set-Files $source @{ 'layers/dotnet/icon.bin' = "PNG`0`u{3}`u{4}`u{5}" }
    Save-Commit $source

    $result = Invoke-Apply $target $source

    Assert-Exit $result 0
    Assert ((git -C $target rev-parse ':icon.bin') -eq (git -C $source rev-parse 'HEAD:layers/dotnet/icon.bin')) 'The binary file differs'
}

Test-Case 'A checkout with CRLF line endings can be updated' {
    $source = New-Source
    $target = New-AppliedTarget $source
    Invoke-Git -C $target config core.autocrlf true
    Get-ChildItem $target -File -Force | Remove-Item -Force
    Invoke-Git -C $target checkout --quiet -- .
    Assert ((Read-File $target '.editorconfig').Contains("`r`n")) 'The checkout has no CRLF'
    Set-Files $source @{ 'layers/dotnet/.editorconfig' = Get-Lines 'severity = error', '1', '2', '3', '4', '5', 'indent = space' }
    Save-Commit $source

    $result = Invoke-Apply $target $source

    Assert-Exit $result 0
    Assert ((Read-File $target '.editorconfig').Contains("indent = space`r`n")) 'Not updated, or line endings lost'
}

Test-Case 'It stops with a clear message and changes nothing when it cannot run safely' {
    $source = New-Source
    $plainFolder = (New-Item -ItemType Directory (Join-Path $workFolder 'plain')).FullName
    $dirty = New-Repo @{ 'README.md' = 'x' }
    Set-Files $dirty @{ 'README.md' = 'y' }
    $clean = New-Repo @{ 'folder/file.txt' = 'x' }
    $untracked = New-Repo
    Set-Files $untracked @{ 'notes.txt' = 'x' }
    $staged = New-Repo
    Set-Files $staged @{ 'new.txt' = 'x' }
    Invoke-Git -C $staged add new.txt
    $damagedRecord = New-Repo @{ '.github/best-practices.json' = '{ "layers": [dotnet] }' }
    # A folder where the record belongs makes the script fail where it expects no failure.
    $crash = New-Repo @{ '.github/best-practices.json/file' = 'x' }
    $foreignRecord = New-Repo @{ '.github/best-practices.json' = '{ "commit": "1111111111111111111111111111111111111111", "layers": ["dotnet"] }' }

    $cases = @(
        @{ Target = $plainFolder; Layers = 'dotnet'; Says = "isn't a git repo" }
        @{ Target = $dirty; Layers = 'dotnet'; Says = 'Commit or stash' }
        @{ Target = $untracked; Layers = 'dotnet'; Says = '?? notes.txt' }
        @{ Target = $staged; Layers = 'dotnet'; Says = 'A  new.txt' }
        @{ Target = $damagedRecord; Layers = 'dotnet'; Says = ".github/best-practices.json isn't valid JSON" }
        @{ Target = $crash; Layers = 'dotnet'; Says = 'apply.ps1 failed' }
        @{ Target = (Join-Path $clean 'folder'); Layers = 'dotnet'; Says = 'root of the repo' }
        @{ Target = $clean; Layers = 'nope'; Says = 'Unknown layer: nope. Layers: dotnet, every-repo, maui.' }
        @{ Target = $clean; Layers = ''; Says = 'Say which layers' }
        @{ Target = $foreignRecord; Layers = ''; Says = "isn't in the history" }
    )
    foreach ($case in $cases) {
        $result = Invoke-Apply $case.Target $source $case.Layers
        Assert-Exit $result 2
        Assert-Says $result $case.Says
    }
    Assert (!(git -C $clean status --porcelain)) 'Something changed'
}

Test-Case 'A file that moves to another layer of the repo stays, with changes from both sides' {
    foreach ($move in @(
            @{ From = 'dotnet/.editorconfig'; To = 'every-repo/.editorconfig' }
            @{ From = 'every-repo/AGENTS.md'; To = 'maui/AGENTS.md' }
        )) {
        $source = New-Source
        $target = New-Repo
        Assert-Exit (Invoke-Apply $target $source 'every-repo,dotnet,maui') 0
        Save-Commit $target 'apply'
        $path = Split-Path $move.From -Leaf
        $lines = (Read-File $target $path).TrimEnd() -split "`n"
        $lines[0] = 'changed by the repo'
        Set-Files $target @{ $path = Get-Lines $lines }
        Save-Commit $target
        Invoke-Git -C $source mv "layers/$($move.From)" "layers/$($move.To)"
        $lines = (Read-File $source "layers/$($move.To)").TrimEnd() -split "`n"
        $lines[-1] = 'changed by the source'
        Set-Files $source @{ "layers/$($move.To)" = Get-Lines $lines }
        Save-Commit $source

        $result = Invoke-Apply $target $source

        Assert-Exit $result 0
        $text = Read-File $target $path
        Assert ($text.Contains('changed by the repo') -and $text.Contains('changed by the source')) "Lost a change in ${path}:`n$text"
    }
}

Test-Case 'A layer that left the source keeps its files, and a person hears about it' {
    $source = New-Source
    $target = New-AppliedTarget $source
    Invoke-Git -C $source mv layers/dotnet layers/csharp
    Save-Commit $source

    foreach ($run in 1, 2) {
        $result = Invoke-Apply $target $source

        Assert-Exit $result 1
        Assert-Says $result "the layer 'dotnet' isn't in the best practices repo any more"
        Assert (Test-Path (Join-Path $target '.editorconfig')) 'The file was removed'
        Save-Commit $target 'update'
    }
}

Test-Case "The user's git diff settings don't change where files go" {
    $source = New-Source
    $target = New-AppliedTarget $source
    Invoke-Git -C $target config diff.noprefix true
    Invoke-Git -C $target config diff.external no-such-diff-tool
    Invoke-Git -C $target config color.diff always
    Invoke-Git -C $target config diff.context 0
    Set-Files $source @{
        'layers/every-repo/AGENTS.md'  = Get-Lines 'rule one', 'a', 'b', 'changed', 'd', 'e', 'rule two'
        'layers/dotnet/eng/new.props' = Get-Lines 'props'
    }
    Save-Commit $source

    $result = Invoke-Apply $target $source

    Assert-Exit $result 0
    Assert ((Read-File $target 'AGENTS.md').Contains('changed')) 'Not changed'
    Assert (Test-Path (Join-Path $target 'eng/new.props')) 'Added in the wrong folder'
}

Test-Case 'A repo with the same kind of file in another folder hears about it' {
    $source = New-Source
    $target = New-Repo @{
        'pull_request_template.md' = Get-Lines 'ours'
        'src/.editorconfig'        = Get-Lines 'ours'
        'src/AGENTS.md'            = Get-Lines 'ours'
    }

    $result = Invoke-Apply $target $source 'every-repo,dotnet'

    Assert-Exit $result 1
    Assert-Says $result 'pull_request_template.md  (this repo also has .github/PULL_REQUEST_TEMPLATE.md now'
    Assert-Says $result 'src/.editorconfig  (this repo also has .editorconfig now'
    Assert (!$result.Output.Contains('src/AGENTS.md')) 'A nested AGENTS.md is normal'
}

Test-Case 'A repo that keeps its own Directory.Build.targets hears about the ones in subfolders that replace it' {
    $source = New-Source
    Set-Files $source @{ 'layers/dotnet/Directory.Build.targets' = Get-Lines '<Project />' }
    Save-Commit $source
    $target = New-Repo @{
        'Directory.Build.targets'       = Get-Lines '<Project><!-- ours --></Project>'
        'app/Directory.Build.targets'   = Get-Lines '<Project />'
        'tests/Directory.Build.targets' = Get-Lines '<Project><Import Project="../Directory.Build.targets" /></Project>'
    }

    $result = Invoke-Apply $target $source 'dotnet'

    Assert-Exit $result 1
    Assert-Says $result 'app/Directory.Build.targets  (this repo also has Directory.Build.targets now'
    Assert (!$result.Output.Contains('tests/Directory.Build.targets')) 'A file that imports the one in the root is listed'
}

Test-Case 'A shallow clone as the source gets a clear message' {
    $source = New-Source
    Set-Files $source @{ 'layers/every-repo/AGENTS.md' = Get-Lines 'second commit' }
    Save-Commit $source
    $shallow = Join-Path $workFolder 'shallow'
    Invoke-Git clone --quiet --depth 1 "file://$($source.Replace('\', '/'))" $shallow
    $target = New-Repo

    $result = Invoke-Apply $target $shallow 'every-repo'

    Assert-Exit $result 2
    Assert-Says $result 'git fetch --unshallow'
    Assert (!(git -C $target status --porcelain)) 'Something changed'
}

Test-Case 'A file that was renamed inside a layer is renamed in the repo' {
    $source = New-Source
    $target = New-AppliedTarget $source
    Invoke-Git -C $source mv layers/every-repo/AGENTS.md layers/every-repo/RULES.md
    Save-Commit $source

    $result = Invoke-Apply $target $source

    Assert-Exit $result 0
    Assert (Test-Path (Join-Path $target 'RULES.md')) 'The new file is missing'
    Assert (!(Test-Path (Join-Path $target 'AGENTS.md'))) 'The old file is still there'
}

Test-Case 'A run says which commit it took, and what changed in these layers since the last update' {
    $source = New-Source
    $target = New-AppliedTarget $source
    Set-Files $source @{ 'layers/maui/eng/devices.ps1' = Get-Lines 'other' }
    Save-Commit $source 'Change a layer that the repo does not have'
    Set-Files $source @{ 'layers/dotnet/.editorconfig' = Get-Lines 'severity = none' }
    Save-Commit $source 'Stricter: change the editorconfig'
    $head = git -C $source rev-parse --short=12 HEAD
    $date = git -C $source show --no-patch --format=%cs HEAD

    $result = Invoke-Apply $target $source

    Assert-Exit $result 0
    Assert-Says $result "From main at $head ($date)"
    Assert-Says $result 'Changes to these layers since the last update'
    Assert-Says $result "$head Stricter: change the editorconfig"
    Assert (!$result.Output.Contains('does not have')) 'Lists a commit of another layer'
}

# The update bot reads this heading to tell whether there is anything worth a pull request.
Test-Case 'With nothing new for its layers, a run changes only the record and lists no changes' {
    $source = New-Source
    $target = New-AppliedTarget $source
    Set-Files $source @{ 'layers/maui/eng/devices.ps1' = Get-Lines 'other' }
    Save-Commit $source

    $result = Invoke-Apply $target $source

    Assert-Exit $result 0
    Assert (!$result.Output.Contains('Changes to these layers since the last update')) "Lists changes:`n$($result.Output)"
    Assert ((git -C $target diff --cached --name-only) -eq '.github/best-practices.json') 'Changed more than the record'
}

Test-Case '-Ref takes a branch, an annotated tag or a full commit id, and records the commit' {
    $source = New-Source
    Invoke-Git -C $source switch --quiet -c my-rule
    Set-Files $source @{ 'layers/every-repo/AGENTS.md' = Get-Lines 'my rule' }
    Save-Commit $source
    Invoke-Git -C $source tag -a -m release v1
    $commit = git -C $source rev-parse HEAD
    Invoke-Git -C $source switch --quiet main

    foreach ($ref in 'my-rule', 'v1', $commit) {
        $target = New-Repo

        $result = Invoke-Apply $target $source 'every-repo' '-Ref', $ref

        Assert-Exit $result 0
        Assert-Says $result "From $ref at $($commit.Substring(0, 12))"
        Assert ((Read-File $target 'AGENTS.md') -eq (Get-Lines 'my rule')) "Not the files of $ref"
        Assert ((Read-Record $target).commit -eq $commit) "Wrong commit in the record for $ref"
    }
}

Test-Case 'A layer name after a space is named as a mistake' {
    $source = New-Source
    $target = New-Repo

    $result = Invoke-Apply $target $source 'every-repo' 'dotnet'

    Assert ($result.ExitCode -ne 0) 'It ran'
    Assert-Says $result "'dotnet'"
    Assert (!$result.Output.Contains("Can't read")) 'The layer was taken as the source'
    Assert (!(git -C $target status --porcelain)) 'Something changed'
}

Test-Case 'A folder with brackets in its name gets the files and the record' {
    $source = New-Source
    $target = Join-Path $workFolder '[work] app'
    Invoke-Git init --quiet -b main $target

    $result = Invoke-Apply $target $source 'every-repo'

    Assert-Exit $result 0
    Assert (((git -C $target ls-files) -contains '.github/best-practices.json')) 'The record is not staged'
}

Test-Case 'The record is staged also when git checks line endings strictly' {
    $source = New-Source
    $target = New-AppliedTarget $source
    Invoke-Git -C $target config core.autocrlf true
    Invoke-Git -C $target config core.safecrlf true
    Set-Files $source @{ 'layers/every-repo/.github/PULL_REQUEST_TEMPLATE.md' = Get-Lines 'new template' }
    Get-ChildItem -LiteralPath $target -File -Force -Recurse | Where-Object FullName -NotLike '*.git[\\/]*' | Remove-Item -Force
    Invoke-Git -C $target checkout --quiet -- .
    Save-Commit $source

    $result = Invoke-Apply $target $source

    Assert-Exit $result 0
    Assert ((git -C $target diff --cached --name-only) -contains '.github/best-practices.json') 'The record is not staged'
}

Test-Case 'A record that cannot be staged is listed with the files that were not applied' {
    $source = New-Source
    $target = New-AppliedTarget $source
    Set-Files $source @{ 'layers/every-repo/.github/PULL_REQUEST_TEMPLATE.md' = Get-Lines 'new template' }
    Save-Commit $source
    Set-Files $target @{ '.git/index.lock' = '' }

    $result = Invoke-Apply $target $source

    Assert-Exit $result 1
    Assert-Says $result '.github/PULL_REQUEST_TEMPLATE.md  (could not be applied.'
    Assert-Says $result ".github/best-practices.json  (couldn't be staged."
}

# A repo that already had three of the files, one of them with other upper and lower case than the layer.
function New-TargetWithOwnFiles([string] $source) {
    $target = New-Repo @{
        'AGENTS.md'                        = Get-Lines 'ours'
        '.editorconfig'                    = Get-Lines 'ours'
        '.github/pull_request_template.md' = Get-Lines 'ours'
    }
    Assert-Exit (Invoke-Apply $target $source 'every-repo,dotnet') 1
    Save-Commit $target 'apply'
    $target
}

Test-Case "A repo's own files are left alone over two updates, and the report says when ours changed" {
    $source = New-Source
    $target = New-TargetWithOwnFiles $source
    $ownFiles = (Read-Record $target).ownFiles | Sort-Object
    Assert (($ownFiles -join ',') -ceq '.editorconfig,.github/pull_request_template.md,AGENTS.md') "Wrong ownFiles: $ownFiles"

    foreach ($text in 'new', 'newer') {
        Set-Files $source @{
            'layers/every-repo/AGENTS.md'                        = Get-Lines "$text rules"
            'layers/every-repo/.github/PULL_REQUEST_TEMPLATE.md' = Get-Lines "$text template"
        }
        Save-Commit $source

        $result = Invoke-Apply $target $source

        Assert-Exit $result 0
        Assert-Says $result 'AGENTS.md  (See the change: git diff '
        foreach ($path in 'AGENTS.md', '.editorconfig', '.github/pull_request_template.md') {
            Assert ((Read-File $target $path) -eq (Get-Lines 'ours')) "Its own $path was changed"
        }
        Assert ((Read-Record $target).ownFiles.Count -eq 3) 'The list changed'
        $command = [regex]::Match($result.Output, 'pull_request_template\.md  \(See the change: git diff (\S+) ([^)\s]+)\)')
        Assert ((git -C $target diff $command.Groups[1].Value $command.Groups[2].Value) -ccontains "+$text template") "The command doesn't show the change:`n$($result.Output)"
        Save-Commit $target 'update'
    }
}

Test-Case 'A file that a person takes out of ownFiles is merged again' {
    $source = New-Source
    Set-Files $source @{ 'layers/every-repo/.github/PULL_REQUEST_TEMPLATE.md' = Get-Lines 'template', '1', '2' }
    Save-Commit $source
    $target = New-TargetWithOwnFiles $source
    $record = Read-Record $target
    $record.ownFiles = @('.editorconfig')
    Set-Files $target @{
        'AGENTS.md'                        = Get-Lines 'ours', 'a', 'b', 'c', 'd', 'e', 'rule two'
        '.github/pull_request_template.md' = Get-Lines 'template', '1', '2', 'ours'
        '.github/best-practices.json'      = $record | ConvertTo-Json
    }
    Save-Commit $target
    Set-Files $source @{
        'layers/every-repo/AGENTS.md'                        = Get-Lines 'rule one', 'a', 'b', 'c', 'd', 'e', 'rule 2'
        'layers/every-repo/.github/PULL_REQUEST_TEMPLATE.md' = Get-Lines 'new template', '1', '2'
    }
    Save-Commit $source

    $result = Invoke-Apply $target $source

    Assert-Exit $result 0
    Assert ((Read-File $target 'AGENTS.md') -eq (Get-Lines 'ours', 'a', 'b', 'c', 'd', 'e', 'rule 2')) 'AGENTS.md was not merged'
    Assert ((Read-File $target '.github/pull_request_template.md') -eq (Get-Lines 'new template', '1', '2', 'ours')) 'The template was not merged'
}

Test-Case "A layer's MSBuild parts that nothing imports are listed until they are imported or deleted" {
    $source = New-Source
    Set-Files $source @{
        'layers/library/eng/library.layer.props'   = Get-Lines '<Project />'
        'layers/library/eng/library.layer.targets' = Get-Lines '<Project />'
        'layers/dotnet/Directory.Build.props'      = Get-Lines '<Project><Import Project="eng/*.layer.props" /></Project>'
        'layers/dotnet/Directory.Build.targets'    = Get-Lines '<Project><Import Project="eng/*.layer.targets" /></Project>'
    }
    Save-Commit $source
    $target = New-Repo
    # A comment that names the files isn't an import.
    $own = New-Repo @{ 'Directory.Build.targets' = Get-Lines '<Project><!-- <Import Project="eng/*.layer.targets" /> --></Project>' }

    $result = Invoke-Apply $target $source 'library'
    Assert-Exit $result 1
    Assert-Says $result 'eng/library.layer.props  (nothing imports it'
    Assert-Says $result 'eng/library.layer.targets  (nothing imports it'
    Save-Commit $target
    Assert-Exit (Invoke-Apply $target $source 'dotnet') 0

    $result = Invoke-Apply $own $source 'dotnet,library'
    Assert-Exit $result 1
    Assert-Says $result 'eng/library.layer.targets  (nothing imports it'
    Assert (!$result.Output.Contains('library.layer.props  (nothing')) 'An imported file is listed'
    Save-Commit $own
    Invoke-Git -C $own rm --quiet eng/library.layer.targets
    Save-Commit $own
    Assert-Exit (Invoke-Apply $own $source) 0
}

Test-Case "A layer's MSBuild parts that a project file or another props file imports are not listed" {
    $source = New-Source
    Set-Files $source @{
        'layers/library/eng/library.layer.props'   = Get-Lines '<Project />'
        'layers/library/eng/library.layer.targets' = Get-Lines '<Project />'
    }
    Save-Commit $source
    $target = New-Repo @{
        'eng/common.props' = Get-Lines '<Project><Import Project="library.layer.props" /></Project>'
        'src/A/A.csproj'   = Get-Lines '<Project><Import Project="../../eng/library.layer.targets" /></Project>'
    }

    Assert-Exit (Invoke-Apply $target $source 'library') 0
}

Test-Case 'Own files stay out of an added layer and of a removal, and a file that was already the same is not one' {
    $source = New-Source
    $target = New-Repo @{ 'AGENTS.md' = Get-Lines 'ours'; 'docs/My Notes.md' = Get-Lines 'notes' }
    Assert-Exit (Invoke-Apply $target $source 'every-repo') 1
    $record = Read-Record $target
    Assert (($record.ownFiles -join ',') -eq 'AGENTS.md') "Wrong ownFiles: $($record.ownFiles)"
    # A person took our whole file and also wants no .editorconfig.
    $record.ownFiles += '.editorconfig'
    Set-Files $target @{ 'AGENTS.md' = Read-File $source 'layers/every-repo/AGENTS.md'; '.github/best-practices.json' = $record | ConvertTo-Json }
    Save-Commit $target
    Invoke-Git -C $source rm --quiet layers/every-repo/AGENTS.md
    Save-Commit $source

    $result = Invoke-Apply $target $source 'dotnet'

    Assert-Exit $result 0
    Assert-Says $result 'AGENTS.md  (removed from the layer)'
    Assert-Says $result '.editorconfig  (See it: git show '
    Assert (Test-Path (Join-Path $target 'AGENTS.md')) 'Its own file was removed'
    Assert (!(Test-Path (Join-Path $target '.editorconfig'))) 'A file that the repo does not want was added'
    Assert (((Read-Record $target).ownFiles -join ',') -eq 'AGENTS.md,.editorconfig') 'The list changed'
}

Test-Case 'A file that differs only in line endings that git converts is already the same' {
    $source = New-Source
    $target = New-Repo
    Invoke-Git -C $target config core.autocrlf true
    Set-Files $target @{ 'docs/My Notes.md' = "notes`r`n" }
    Save-Commit $target

    $result = Invoke-Apply $target $source 'every-repo'

    Assert-Exit $result 0
    Assert-Says $result 'docs/My Notes.md  (already the same)'
    Assert ((Read-Record $target).ownFiles.Count -eq 0) 'It is listed as an own file'
}

Test-Case 'A submodule in a folder whose name ends in proj does not stop the script' {
    $source = New-Source
    $target = New-Repo
    New-Item -ItemType Directory (Join-Path $target 'external/proj') | Out-Null
    Invoke-Git -C $target update-index --add --cacheinfo "160000,$(git -C $source rev-parse HEAD),external/proj"
    Invoke-Git -C $target commit --quiet -m 'submodule'

    Assert-Exit (Invoke-Apply $target $source 'every-repo') 0
}

# The repo's own layers, as they are on disk now.
$realSource = New-Repo
Copy-Item (Join-Path $repoRoot 'layers') $realSource -Recurse -Force
Save-Commit $realSource
$realLayers = @(Get-ChildItem (Join-Path $realSource 'layers') -Directory -Force | ForEach-Object Name)
$layerFiles = @(foreach ($layer in $realLayers) {
        git -C $realSource ls-files "layers/$layer" | ForEach-Object { $_.Substring("layers/$layer/".Length) }
    })

Test-Case 'No two layers carry the same file' {
    $shared = @($layerFiles | Group-Object { $_.ToLowerInvariant() } | Where-Object Count -gt 1 | ForEach-Object Name)

    Assert (!$shared) "In more than one layer: $($shared -join ', ')"
}

Test-Case "All of this repo's layers apply to an empty folder" {
    $target = New-Repo

    $result = Invoke-Apply $target $realSource ($realLayers -join ',')

    Assert-Exit $result 0
    $missing = @($layerFiles | Where-Object { !(Test-Path -LiteralPath (Join-Path $target $_)) })
    Assert (!$missing) "Missing: $($missing -join ', ')"
}

Test-Case 'Every rule file says which files it covers' {
    $ruleFiles = @(Get-ChildItem (Join-Path $repoRoot 'layers/*/.github/instructions/*.instructions.md') -Force)
    $silent = @($ruleFiles | Where-Object { (Get-Content $_ -Raw) -notmatch '\A---\r?\n(?:(?!---).*\r?\n)*?applyTo:[ \t]*\S' } | ForEach-Object Name)

    Assert ($ruleFiles.Count -gt 0) 'No rule files found'
    Assert (!$silent) "No applyTo line: $($silent -join ', ')"
}

Test-Case 'The newest .NET bot builds and tests like the build workflow' {
    function Get-Step([string] $workflow, [string] $name) {
        $text = (Get-Content (Join-Path $repoRoot "layers/dotnet/.github/workflows/$workflow") -Raw).ReplaceLineEndings("`n")
        [regex]::Match($text, "(?ms)^      - name: $name`n.*?(?=`n`n|\z)").Value.TrimEnd()
    }

    foreach ($name in 'Find the solution', 'Build', 'Check that Android apps work with 16 KB memory pages', 'Test', 'Test again in Turkish', 'Check trimming and NativeAOT') {
        $step = Get-Step 'build.yml' $name
        Assert ($step -ne '') "No step '$name' in build.yml"
        Assert ($step -ceq (Get-Step 'nightly-newest-dotnet.yml' $name)) "The step '$name' differs"
    }
}

Test-Case 'A platform file builds only for the platform in its name' {
    $folder = Join-Path $workFolder 'suffixes'
    $deviceTests = Join-Path $folder 'tests/DeviceTests'
    New-Item -ItemType Directory -Force $deviceTests | Out-Null
    Copy-Item (Join-Path $repoRoot 'layers/maui/eng/maui.layer.targets') (Join-Path $folder 'Directory.Build.targets')
    Copy-Item (Join-Path $repoRoot 'layers/device-tests/tests/DeviceTests/Directory.Build.targets') $deviceTests
    # Without an SDK, so that only the rules of the two files decide.
    $project = '<Project><ItemGroup><Compile Include="**\*.cs" /></ItemGroup><Import Project="Directory.Build.targets" /></Project>'
    $names = 'android', 'ios', 'maccatalyst', 'macos', 'macios', 'windows'
    foreach ($root in $folder, $deviceTests) {
        Set-Content (Join-Path $root 'Suffixes.proj') $project
        foreach ($name in $names) { Set-Content (Join-Path $root "File.$name.cs") '' }
    }
    $expected = @{
        android = 'android'; ios = 'ios macios'; maccatalyst = 'maccatalyst macios macos'; windows = 'windows'
    }

    # The names of the files in the project's own folder that would be compiled for a platform.
    function Get-BuiltSuffixes([string] $root, [string] $platform) {
        $json = dotnet msbuild (Join-Path $root 'Suffixes.proj') -getItem:Compile -p:TargetFrameworks=any -p:TargetFramework=any "-p:_PlatformSuffixTarget=$platform" "-p:_DeviceTestPlatform=$platform" | Out-String
        @(($json | ConvertFrom-Json).Items.Compile.Identity | Where-Object { $_ -and $_ -notmatch '[\\/]' } | ForEach-Object { $_.Split('.')[1] } | Sort-Object) -join ' '
    }

    foreach ($platform in $expected.Keys) {
        foreach ($root in $folder, $deviceTests) {
            $built = Get-BuiltSuffixes $root $platform
            Assert ($built -ceq $expected[$platform]) "$platform in $(Split-Path $root -Leaf): built '$built', expected '$($expected[$platform])'"
        }
    }

    $built = Get-BuiltSuffixes $folder 'macos'
    Assert ($built -ceq 'macos') "A macOS target built '$built', expected 'macos'"
}

Test-Case 'AGENTS.md stays short enough for agents to read it all' {
    $agents = Join-Path $repoRoot 'layers/every-repo/AGENTS.md'

    Assert (@(Get-Content $agents).Count -lt 200) 'More than 200 lines'
    Assert ((Get-Item $agents).Length -lt 20KB) 'More than 20 KB'
}

Remove-Item $workFolder -Recurse -Force
"$($script:count - $script:failures) of $script:count passed"
exit ($script:failures ? 1 : 0)
