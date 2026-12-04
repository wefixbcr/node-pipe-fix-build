# Build Node 24.22.3 plus the pipe.c part of libuv commit 2cadaa40. Stops at the first problem.
# out\evidence and out\logs never hold a program. out\candidate appears only after every check has passed.
param([Parameter(Mandatory)][string]$Work, [Parameter(Mandatory)][string]$Out, [Parameter(Mandatory)][ValidateSet('one', 'two')][string]$Copy)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$ProgressPreference = 'SilentlyContinue'
if ($env:GITHUB_ACTIONS -ne 'true') { throw 'REFUSED: cloud runner only' }
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted') { throw 'REFUSED: only a GitHub computer' }
foreach ($p in $Work, $Out) { if (Test-Path -LiteralPath $p) { throw "REFUSED: $p already exists" } }

$V = 'v24.22.3'
$SourceSha   = '48ca3aa8a9b02133356922ef4fc80200e00598c80a4ef446f7c39a459222593d'
$OfficialSha = '86fc4785327db5f5c7558dc6156c543b433c313e813a222e088086222ab4afa6'
$KeysCommit  = '481637f813e912c4aa3622d7964ab426c97b8e8d'
$KeyringSha  = '610b8d249da3d5733f5a128def2dd0294dbbf5b5713e6ca2529db8db419dee00'
$Signer      = '5BE8A3F6C8A5C01D106C0AD820B1A390B168D356'
$PatchSha    = 'e9020b399c1a586574f2e165f455185fa18b5e5cda20f4774a570d672ac6c05d'
$PipeBefore  = 'a712502b4bc71ad994e1c639fcba386ac1748ab8dcb693038d0203dbdbfe107a'
$PipeAfter   = '6375fa10b714e4e0e0b76fa58e33e936e1ad3d70ddf5b44b325baf2ee20aafb0'
$NasmUrl     = 'https://www.nasm.us/pub/nasm/releasebuilds/2.16.03/win64/nasm-2.16.03-installer-x64.exe'
$NasmSha     = '657e1252676cfb26a008835c20a760f731c8e0414469a4ed0f83f0fb059cdd35'

function Sha([string]$p) { (Get-FileHash -Algorithm SHA256 -LiteralPath $p).Hash.ToLower() }
function Same([string]$p, [string]$want) { $got = Sha $p; if ($got -ne $want) { throw "HASH MISMATCH $p $got" }; "hash ok $([IO.Path]::GetFileName($p))" }
function Need-Zero([int]$code, [string]$what) { if ($code -ne 0) { throw "$what failed, code $code" } }
function Get-Checked([string]$url, [string]$to, [string]$want) {
    & curl.exe --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --retry 3 --output $to $url
    $code = $LASTEXITCODE; Need-Zero $code "download $url"
    if ($want) { Same $to $want }
}

$ev = Join-Path $Out 'evidence'; $logs = Join-Path $Out 'logs'; $tests = Join-Path $ev 'tests'; $cand = Join-Path $Out 'candidate'
New-Item -ItemType Directory -Force -Path $Work, $ev, $logs, $tests | Out-Null
$repo = $PSScriptRoot
$git = 'C:\Program Files\Git'
Start-Transcript -LiteralPath (Join-Path $logs 'steps.log') | Out-Null
try {
    '== preflight'
    $free = [int]((Get-PSDrive ($Work.Substring(0, 1))).Free / 1GB)
    if ($free -lt 25) { throw "only $free GB free, 25 needed" }
    $mem = [int]((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB)
    if ($mem -lt 14 -or [Environment]::ProcessorCount -lt 4) { throw "computer too small: $mem GB, $([Environment]::ProcessorCount) processors" }
    $py = (& python --version); Need-Zero $LASTEXITCODE 'python'
    if ($py -notmatch '^Python 3\.(9|1[0-4])\.') { throw "Python not supported by this Node: $py" }
    $vsw = & "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -version '[17.14,18)' -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 Microsoft.VisualStudio.Component.VC.Llvm.Clang Microsoft.VisualStudio.Component.VC.Llvm.ClangToolset -format json
    Need-Zero $LASTEXITCODE 'vswhere'
    $vs = @($vsw | ConvertFrom-Json)
    if ($vs.Count -ne 1) { throw 'Visual Studio 2022 17.14 with Clang not found' }
    $clang = (& (Join-Path $vs[0].installationPath 'VC\Tools\Llvm\x64\bin\clang-cl.exe') --version | Select-Object -First 1)
    if (-not $clang) { throw 'clang-cl did not start' }
    $sdks = @((Get-ChildItem 'C:\Program Files (x86)\Windows Kits\10\Include' -Directory).Name)
    if (-not ($sdks -match '^10\.0\.(22|26)')) { throw 'Windows 11 SDK not found' }
    foreach ($t in "$git\usr\bin\gpgv.exe", "$git\cmd\git.exe") { if (-not (Test-Path -LiteralPath $t)) { throw "missing $t" } }
    $null = Get-Command 7z, curl.exe, cmd.exe
    $tools = [ordered]@{
        ImageOS = $env:ImageOS; ImageVersion = $env:ImageVersion; Cpus = [Environment]::ProcessorCount; MemoryGB = $mem; FreeGB = $free
        VisualStudio = $vs[0].installationVersion; ClangCl = $clang; Sdks = $sdks -join ','; Python = $py; Git = (& git --version)
        Msvc = (Get-ChildItem (Join-Path $vs[0].installationPath 'VC\Tools\MSVC') -Directory).Name -join ','
    }

    '== source and signature'
    $src = Join-Path $Work 'node.tar.xz'
    Get-Checked "https://nodejs.org/dist/$V/node-$V.tar.xz" $src $SourceSha
    Get-Checked "https://nodejs.org/dist/$V/SHASUMS256.txt.asc" (Join-Path $Work 'SHASUMS256.txt.asc') ''
    Get-Checked "https://raw.githubusercontent.com/nodejs/release-keys/$KeysCommit/gpg/pubring.kbx" (Join-Path $Work 'keyring.kbx') $KeyringSha
    Push-Location $Work
    $status = & "$git\usr\bin\gpgv.exe" --status-fd 1 --keyring ./keyring.kbx --output verified.txt SHASUMS256.txt.asc
    $code = $LASTEXITCODE
    Pop-Location
    Need-Zero $code 'gpgv'
    if (-not ($status -match "^\[GNUPG:\] VALIDSIG $Signer ")) { throw 'list not signed by the expected Node releaser' }
    $list = Get-Content -LiteralPath (Join-Path $Work 'verified.txt')
    if ($list -notcontains "$SourceSha  node-$V.tar.xz") { throw 'source is not in the signed list' }
    if ($list -notcontains "$OfficialSha  win-x64/node.exe") { throw 'official node.exe is not in the signed list' }
    Copy-Item -LiteralPath (Join-Path $Work 'verified.txt') -Destination (Join-Path $ev 'node-signed-list.txt')
    $offDir = Join-Path $Work 'official'; $ourDir = Join-Path $Work 'ours'
    New-Item -ItemType Directory -Path $offDir, $ourDir | Out-Null
    $official = Join-Path $offDir 'node.exe'
    Get-Checked "https://nodejs.org/dist/$V/win-x64/node.exe" $official $OfficialSha

    '== unpack and change one file'
    & 7z x $src "-o$Work" -y | Out-Null; $code = $LASTEXITCODE; Need-Zero $code 'unpack xz'
    & 7z x (Join-Path $Work 'node.tar') "-o$Work" -y | Out-Null; $code = $LASTEXITCODE; Need-Zero $code 'unpack tar'
    $tree = Join-Path $Work "node-$V"
    $pipe = Join-Path $tree 'deps\uv\src\win\pipe.c'
    $patch = Join-Path $repo 'libuv-2cadaa40-pipe.patch'
    Same $patch $PatchSha
    Same $pipe $PipeBefore
    function Snapshot { $h = @{}; Get-ChildItem -LiteralPath $tree -Recurse -File -Force | ForEach-Object { $h[$_.FullName] = Sha $_.FullName }; $h }
    $a = Snapshot
    if ($a.Count -lt 20000) { throw "source looks incomplete: $($a.Count) files" }
    & git -C $tree init --quiet; $code = $LASTEXITCODE; Need-Zero $code 'git init'
    & git -C $tree -c core.autocrlf=false apply --whitespace=nowarn $patch; $code = $LASTEXITCODE; Need-Zero $code 'git apply'
    Remove-Item -LiteralPath (Join-Path $tree '.git') -Recurse -Force
    Same $pipe $PipeAfter
    $b = Snapshot
    $changed = @($b.Keys | Where-Object { $a[$_] -ne $b[$_] }) + @($a.Keys | Where-Object { -not $b.ContainsKey($_) })
    if ($changed.Count -ne 1 -or $changed[0] -ne $pipe) { throw "more than pipe.c changed: $changed" }
    "exactly one file changed out of $($a.Count)"

    '== assembler'
    $ni = Join-Path $Work 'nasm-setup.exe'
    Get-Checked $NasmUrl $ni $NasmSha
    & 7z x $ni "-o$(Join-Path $Work 'nasm')" -y | Out-Null; $code = $LASTEXITCODE; Need-Zero $code 'unpack nasm'
    $env:PATH = "$(Join-Path $Work 'nasm');$env:PATH"
    $tools.Nasm = (& (Join-Path $Work 'nasm\nasm.exe') -v); Need-Zero $LASTEXITCODE 'nasm'
    if ($tools.Nasm -notmatch '^NASM version 2\.16\.03') { throw 'wrong assembler' }
    $tools | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $ev 'tools.json') -Encoding utf8

    '== build'
    # release = Release with link-time optimisation, and also builds overlapped-checker.exe, which a pipe test needs.
    $buildArgs = 'release x64 vs2022 projgen full-icu'
    Set-Location $tree
    $t0 = Get-Date
    & cmd /d /c "vcbuild.bat $buildArgs > `"$ev\build.log`" 2>&1"; $code = $LASTEXITCODE
    Need-Zero $code 'build'
    "build minutes $([int]((Get-Date) - $t0).TotalMinutes)"
    # vcbuild can end with code 0 after some problems, so the results are checked directly.
    $rel = Join-Path $tree 'out\Release'
    $node = Join-Path $rel 'node.exe'; $checker = Join-Path $rel 'overlapped-checker.exe'
    foreach ($f in $node, $checker) { if (-not (Test-Path -LiteralPath $f) -or (Get-Item -LiteralPath $f).LastWriteTime -lt $t0) { throw "not built: $f" } }
    $bl = Get-Content -LiteralPath "$ev\build.log"
    foreach ($bad in 'Could not find NASM', 'Failed to create vc project files', ': fatal error', 'Build FAILED') { if ($bl -match [regex]::Escape($bad)) { throw "build log says: $bad" } }
    foreach ($d in $offDir, $ourDir) { Copy-Item -LiteralPath $checker -Destination $d }
    $mine = Join-Path $ourDir 'node.exe'
    Copy-Item -LiteralPath $node -Destination $mine
    $nodeSha = Sha $mine
    $said = (& $mine -p "[process.version,process.versions.uv,process.versions.modules,process.arch].join()"); Need-Zero $LASTEXITCODE 'start node'
    if ($said -ne 'v24.22.3,1.52.1,137,x64') { throw "unexpected build: $said" }
    & $mine -p "JSON.stringify(process.config,null,1)" | Set-Content -LiteralPath (Join-Path $ev 'config-ours.json') -Encoding utf8
    & $official -p "JSON.stringify(process.config,null,1)" | Set-Content -LiteralPath (Join-Path $ev 'config-official.json') -Encoding utf8

    '== the same list of pipe and child-process tests: official Node, then ours'
    $names = @(Get-Content -LiteralPath (Join-Path $repo 'expected-tests.txt') | Where-Object { $_ })
    if ($names.Count -ne 141) { throw 'test list is not 141 names' }
    foreach ($run in @(@('official', $official), @('ours', $mine))) {
        $who = $run[0]
        & python tools/test.py --mode=release "--shell=$($run[1])" -p tap --logfile (Join-Path $tests "$who.tap") @names *> (Join-Path $tests "$who.txt")
        $code = $LASTEXITCODE
        [IO.File]::WriteAllText((Join-Path $tests "$who.code"), "$code")
        "$who test runner code $code"
    }
    Same $official $OfficialSha
    Same $mine $nodeSha
    & python -B (Join-Path $repo 'check_tests.py') $tests | Set-Content -LiteralPath (Join-Path $ev 'tests-judged.json') -Encoding utf8
    $code = $LASTEXITCODE
    Get-Content -LiteralPath (Join-Path $ev 'tests-judged.json')
    if ($code -eq 3) { throw 'TESTS NEED REVIEW: not accepted' }
    Need-Zero $code 'test check'

    '== all checks passed: make the candidate folder'
    $hashes = [ordered]@{}
    Get-ChildItem -LiteralPath $ev -Recurse -File | Sort-Object FullName | ForEach-Object { $hashes[[IO.Path]::GetRelativePath($ev, $_.FullName).Replace('\', '/')] = Sha $_.FullName }
    if (@($hashes.Keys | Where-Object { $_ -like '*.exe' }).Count) { throw 'a program is in the evidence folder' }
    New-Item -ItemType Directory -Path $cand | Out-Null
    Copy-Item -LiteralPath $mine -Destination (Join-Path $cand 'node.exe')
    Same (Join-Path $cand 'node.exe') $nodeSha
    [ordered]@{
        result = 'BUILD CHECKS PASSED'; copy = $Copy; node_sha256 = $nodeSha; version = $said
        source_sha256 = $SourceSha; patch_sha256 = $PatchSha; pipe_after_sha256 = $PipeAfter; nasm_sha256 = $NasmSha
        build_args = $buildArgs; commit = $env:GITHUB_SHA; run_id = $env:GITHUB_RUN_ID; attempt = $env:GITHUB_RUN_ATTEMPT
        runner_environment = $env:RUNNER_ENVIRONMENT; runner_name = $env:RUNNER_NAME; tools = $tools; evidence = $hashes
    } | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $cand 'build.json') -Encoding utf8
    'BUILD CHECKS PASSED'
} catch {
    "FAILED: $_" | Set-Content -LiteralPath (Join-Path $logs 'RESULT.txt')
    if (Test-Path -LiteralPath $cand) { Remove-Item -LiteralPath $cand -Recurse -Force }
    throw
} finally {
    Stop-Transcript | Out-Null
}
