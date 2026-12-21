# Agent Loadout installer for Windows (EKSPERIMENTAL: belum diuji di Windows nyata). PowerShell 5.1 or newer.
#
#   irm https://raw.githubusercontent.com/BagusFary/agentloadout/v0.6.0/install.ps1 | iex
#   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/BagusFary/agentloadout/v0.6.0/install.ps1))) --uninstall [--purge]
#
# Same steps as install.sh: check git, install uv with the official Astral installer when missing (then
# re-read PATH from the registry and call uv by its full path), `uv tool install` Agent Loadout $Version,
# `agentloadout setup --yes`, download the ready-made catalog, `agentloadout doctor`. Running it again
# updates an older install and skips the same version. --uninstall keeps the data folder unless --purge.
# No questions (safe for `irm | iex`), no admin rights, never `exit` (that would close the user's window),
# everything inside Invoke-AgentLoadoutInstaller, called on the last line. ASCII only (PowerShell 5.1
# reads a file without BOM as ANSI).

$Version = "0.6.0"  # set by the release commit (tests/test_packaging.py checks it against pyproject.toml)

function Invoke-AgentLoadoutInstaller {
    param([string[]]$Argv)

    $ErrorActionPreference = 'Continue'
    $repo = 'https://github.com/BagusFary/agentloadout'
    $scriptUrl = "https://raw.githubusercontent.com/BagusFary/agentloadout/v$Version/install.ps1"
    # the official uv installer, pinned to one uv release (content not checksummed: residual supply-chain risk)
    $uvInstaller = 'https://astral.sh/uv/0.14.0/install.ps1'
    $uninstallCmd = "& ([scriptblock]::Create((irm $scriptUrl))) --uninstall"
    $color = -not $env:NO_COLOR
    $env:PYTHONUTF8 = '1'            # agentloadout output stays readable in a cp1252 console
    $env:PYTHONIOENCODING = 'utf-8'

    function Say([string]$Text, [string]$Fg) {
        if ($color -and $Fg) { Write-Host $Text -ForegroundColor $Fg } else { Write-Host $Text }
    }
    function Write-Log([string]$Text) {
        if ($script:AlLog) { try { Add-Content -LiteralPath $script:AlLog -Value $Text -Encoding UTF8 } catch { } }
    }
    function Invoke-Logged([string]$Exe, [string[]]$ArgList) {
        Write-Log ("> " + $Exe + " " + ($ArgList -join ' '))
        $out = & $Exe @ArgList 2>&1 | ForEach-Object { "$_" }
        $code = $LASTEXITCODE
        if ($out) { Write-Log ($out -join "`n") }
        return [pscustomobject]@{ Code = $code; Out = ($out -join "`n") }
    }
    function Write-Step([int]$N, [string]$Label) {
        $s = "[$N/$script:AlSteps] $Label "
        while ($s.Length -lt 37) { $s += '.' }
        Write-Host ($s + ' ') -NoNewline
    }
    function Write-Ok([string]$Note) {
        if ($color) { Write-Host 'OK' -ForegroundColor Green -NoNewline } else { Write-Host 'OK' -NoNewline }
        if ($Note) { Write-Host "  $Note" } else { Write-Host '' }
    }
    function Write-Fail { Say 'GAGAL' 'Red' }
    function Show-Path([string]$P) {
        if ($env:USERPROFILE -and $P.StartsWith($env:USERPROFILE)) { return '~' + $P.Substring($env:USERPROFILE.Length) }
        return $P
    }
    function Stop-Install([string]$Problem, [string]$Fix) {
        Write-Host ''
        Say "Pemasangan berhenti. $script:AlSafe" 'Red'
        Write-Host "  Masalah  : $Problem"
        Write-Host "  Perbaiki : $Fix"
        Write-Host '  Bantuan  : salin 10 baris terakhir log ini (tanpa token) ke pengembang.'
        Write-Host ("  Log      : " + (Show-Path $script:AlLog))
        throw 'agentloadout-install-stopped'
    }
    function Update-SessionPath {
        # a fresh uv install changes the user PATH in the registry; this window still has the old copy
        $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
        $user = [Environment]::GetEnvironmentVariable('Path', 'User')
        $env:Path = (@($machine, $user) | Where-Object { $_ }) -join ';'
    }
    function Find-Uv {
        $cands = @()
        $c = Get-Command uv.exe -ErrorAction SilentlyContinue
        if ($c) { $cands += $c.Source }
        if ($env:UV_INSTALL_DIR) { $cands += (Join-Path $env:UV_INSTALL_DIR 'uv.exe'); $cands += (Join-Path $env:UV_INSTALL_DIR 'bin\uv.exe') }
        if ($env:XDG_BIN_HOME) { $cands += (Join-Path $env:XDG_BIN_HOME 'uv.exe') }
        $cands += (Join-Path $env:USERPROFILE '.local\bin\uv.exe')
        $cands += (Join-Path $env:USERPROFILE '.cargo\bin\uv.exe')
        foreach ($p in $cands) {
            if ($p -and (Test-Path -LiteralPath $p)) {
                & $p --version *> $null
                if ($LASTEXITCODE -eq 0) { return $p }
            }
        }
        return $null
    }
    function Test-Git {
        $g = Get-Command git.exe -ErrorAction SilentlyContinue
        if (-not $g) { return $false }
        & $g.Source --version *> $null
        return ($LASTEXITCODE -eq 0)
    }
    function Test-PurgeSafe([string]$P) {
        # never trust the data path: absolute with a drive (or UNC), no "..", no junction or symlink in it
        # (GetFullPath does not follow them, Remove-Item would empty their target), not a drive root, the
        # user folder or above it, and holding our catalog.db
        if (-not $P -or -not ($P -match '^([A-Za-z]:[\\/]|\\\\)')) { return $false }
        if (($P -split '[\\/]') -contains '..') { return $false }
        try { $full = [System.IO.Path]::GetFullPath($P).TrimEnd('\', '/') } catch { return $false }
        $root = [System.IO.Path]::GetPathRoot($full).TrimEnd('\', '/')
        if (-not $full -or ($full -ieq $root)) { return $false }
        $me = [System.IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\', '/')
        if (($full -ieq $me) -or $me.StartsWith($full + '\', [System.StringComparison]::OrdinalIgnoreCase)) { return $false }
        $dir = Get-Item -LiteralPath $full -Force -ErrorAction SilentlyContinue
        if (-not $dir -or -not $dir.PSIsContainer) { return $false }
        for ($d = $dir; $d; $d = $d.Parent) {
            if ($d.Attributes -band [System.IO.FileAttributes]::ReparsePoint) { return $false }
        }
        # config.toml alone is too common to prove the folder is ours
        return (Test-Path -LiteralPath (Join-Path $full 'catalog.db') -PathType Leaf)
    }
    function Get-InstalledVersion([string]$Exe) {
        if (-not (Test-Path -LiteralPath $Exe)) { return $null }
        $v = (& $Exe --version 2>$null) -join ' '
        if ($v -match 'agentloadout (\d+\.\d+\.\d+)') { return $Matches[1] }
        return $null
    }

    # ------------------------------------------------------------------ options
    $mode = 'install'
    $purge = $false
    foreach ($a in $Argv) {
        switch ($a) {
            '--uninstall' { $mode = 'uninstall' }
            '--purge' { $purge = $true }
            default { Write-Host "Opsi tidak dikenal: $a  (pakai --uninstall, --purge)"; return }
        }
    }
    if ($purge -and $mode -ne 'uninstall') { Write-Host '--purge hanya bersama --uninstall.'; return }

    $data = if ($env:AGENTLOADOUT_HOME) { $env:AGENTLOADOUT_HOME } else { Join-Path $env:APPDATA 'agentloadout' }
    $script:AlLog = $null
    $script:AlSteps = if ($mode -eq 'uninstall') { 2 } else { 4 }
    try {
        # the log lives in the data folder; uninstall never creates that folder
        if ($mode -eq 'uninstall' -and -not (Test-Path -LiteralPath $data -PathType Container)) { throw 'no-log' }
        New-Item -ItemType Directory -Force -Path $data | Out-Null
        $script:AlLog = Join-Path $data 'install.log'
        Write-Log ''
        Write-Log ("=== install.ps1 $Version $mode " + (Get-Date).ToUniversalTime().ToString('s') + 'Z')
    } catch { }

    try {
        if ($mode -eq 'uninstall') {
            $script:AlSafe = 'Belum ada yang dihapus.'
            $uv = Find-Uv
            $al = $null
            if ($uv) {
                $bin = (& $uv tool dir --bin 2>$null | Select-Object -First 1)
                if ($bin) { $al = Join-Path $bin 'agentloadout.exe' }
            }
            $openbot = $false
            if ($purge -and -not (Test-PurgeSafe $data)) {  # checked before anything is removed
                Stop-Install "folder data tidak aman untuk dihapus atau bukan folder data Agent Loadout: $data" 'hapus foldernya sendiri bila memang tidak dipakai lagi, atau jalankan tanpa --purge.'
            }
            if ($al -and (Test-Path -LiteralPath $al)) {
                Write-Step 1 'Melepas dari agen'
                $r = Invoke-Logged $al @('uninstall', '--yes')
                if ($r.Code -ne 0) { Write-Fail; Stop-Install 'agentloadout uninstall gagal.' 'baca log di bawah, lalu jalankan lagi dengan --uninstall.' }
                $openbot = $r.Out -match 'OpenBot'
                Write-Ok
                $script:AlSafe = 'Agen sudah dilepas, programnya belum.'
                Write-Step 2 'Menghapus program'
                $r = Invoke-Logged $uv @('tool', 'uninstall', 'agentloadout')
                if ($r.Code -ne 0) {
                    Write-Fail
                    if ($r.Out -match 'os error 32|being used by another process') {
                        Stop-Install 'file Agent Loadout sedang dipakai.' 'tutup semua agen dan jendela agentloadout ui, lalu jalankan lagi.'
                    }
                    Stop-Install 'uv tool uninstall agentloadout gagal.' 'baca log di bawah, lalu jalankan lagi dengan --uninstall.'
                }
                Write-Ok
            } else {
                Write-Host 'Program agentloadout tidak terpasang lewat uv; tidak ada yang dilepas dari agen.'
            }
            if ($purge) {
                $script:AlLog = $null
                Remove-Item -LiteralPath $data -Recurse -Force -ErrorAction SilentlyContinue
            }
            Write-Host ''
            Say 'Agent Loadout dihapus. uv tidak dihapus.' 'Green'
            if ($purge) {
                Write-Host ("  Data (PIN, rencana, katalog) di " + (Show-Path $data) + " juga dihapus.")
            } else {
                Write-Host ("  Data (PIN, rencana, katalog) tetap di: " + (Show-Path $data))
                Write-Host "  Hapus juga datanya: $uninstallCmd --purge"
            }
            if ($openbot) { Write-Host '  OpenBot: minta agen OpenBot Anda melepas MCP agentloadout (openbot.remove_mcp_server) dan skill panduannya.' }
            return
        }

        # ------------------------------------------------------------------ install
        $script:AlSafe = 'Belum ada yang diubah di agen Anda.'
        Write-Step 1 'Memeriksa uv dan git'
        if (-not (Test-Git)) {
            Write-Fail
            Stop-Install 'git belum terpasang.' 'pasang git (winget install --id Git.Git -e, atau https://git-scm.com), buka PowerShell baru, lalu jalankan lagi.'
        }
        $uvNote = ''
        $uv = Find-Uv
        if (-not $uv) {
            Write-Log 'uv tidak ditemukan: memasang dari installer resmi Astral'
            Invoke-Logged 'powershell' @('-NoProfile', '-ExecutionPolicy', 'ByPass', '-Command', "irm $uvInstaller | iex") | Out-Null
            Update-SessionPath
            $uv = Find-Uv
            if (-not $uv) {
                Write-Fail
                Stop-Install 'uv tidak bisa dipasang otomatis.' 'pasang uv sendiri: https://docs.astral.sh/uv/ lalu jalankan lagi.'
            }
            $uvNote = 'uv dipasang dari installer resmi Astral'
        }
        Write-Ok $uvNote
        Write-Log "uv: $uv"

        $bin = (& $uv tool dir --bin 2>$null | Select-Object -First 1)
        if (-not $bin) { Stop-Install 'uv tidak menyebutkan folder program (uv tool dir --bin).' 'jalankan perintah install yang sama lagi.' }
        $al = Join-Path $bin 'agentloadout.exe'
        $cur = Get-InstalledVersion $al
        if ($cur) { $script:AlSafe = 'Agent Loadout lama tetap dipakai.' }

        Write-Step 2 "Memasang Agent Loadout $Version"
        if ($cur -eq $Version) {
            Write-Ok 'sudah versi ini'
        } elseif ($cur -and ([version]$Version -lt [version]$cur)) {
            Write-Ok "versi $cur lebih baru, dibiarkan"
        } else {
            $argList = @('tool', 'install')
            if (Test-Path -LiteralPath $al) { $argList += '--force' }
            $argList += "git+$repo@v$Version"
            $r = Invoke-Logged $uv $argList
            if ($r.Code -ne 0) {
                Write-Fail
                if ($r.Out -match 'Git executable not found') { Stop-Install 'git belum terpasang.' 'pasang git (winget install --id Git.Git -e), buka PowerShell baru, lalu jalankan lagi.' }
                if ($r.Out -match 'os error 32|being used by another process') { Stop-Install 'file Agent Loadout sedang dipakai.' 'tutup semua agen dan jendela agentloadout ui, lalu jalankan lagi.' }
                if ($r.Out -match 'resolve|dns error|timed out|Failed to fetch|onnection|network') { Stop-Install 'tidak bisa mengunduh dari github.com (koneksi terputus).' 'periksa internet, lalu jalankan perintah install yang sama lagi.' }
                Stop-Install 'uv tool install gagal.' 'baca log di bawah, lalu jalankan perintah install yang sama lagi.'
            }
            $cur = Get-InstalledVersion $al
            if (-not $cur) { Write-Fail; Stop-Install ("perintah agentloadout tidak ada setelah dipasang (" + (Show-Path $al) + ").") 'jalankan perintah install yang sama lagi.' }
            Write-Ok
        }

        Write-Step 3 'Mendaftarkan ke agen'
        $r = Invoke-Logged $al @('setup', '--yes')
        if ($r.Code -ne 0) {
            Write-Fail
            $script:AlSafe = 'Perintah agentloadout sudah terpasang, tapi belum terdaftar di agen mana pun.'
            if ($r.Out -match 'Tidak ada harness') {
                Stop-Install 'tidak ada aplikasi agen AI yang didukung di komputer ini (Claude Code, Codex, Cursor, Gemini CLI, OpenCode, OpenBot).' 'pasang salah satu agen itu, lalu jalankan perintah install yang sama lagi.'
            }
            Stop-Install 'pendaftaran ke agen gagal (agentloadout setup).' 'baca log di bawah, lalu jalankan perintah install yang sama lagi.'
        }
        $harn = ''
        $mcpCmd = ''
        foreach ($line in ($r.Out -split "`n")) {
            if ($line -match "^MCP 'agentloadout' akan didaftarkan ke: (.+)$") { $harn = $Matches[1].Trim() }
            if ($line -match '^  perintah: (.+)$') { $mcpCmd = $Matches[1].Trim() }
        }
        Write-Ok $harn

        Write-Step 4 'Mengunduh katalog'
        $r = Invoke-Logged $al @('refresh', '--snapshot')
        $catNote = ''
        if ($r.Code -eq 0) {
            $cat = ($r.Out -split "`n") | Where-Object { $_ -match '^Katalog: ' } | Select-Object -First 1
            Write-Ok ($cat -replace '^Katalog: ', '')
        } else {
            Say 'PERINGATAN' 'Yellow'
            $catNote = 'Katalog siap pakai belum bisa diunduh atau tidak lolos pemeriksaan, jadi tidak dipakai. Jalankan lagi nanti; bila terus terjadi, katalog diambil langsung dari GitHub saat pertama dipakai.'
        }

        # this window may not know uv's folder yet (fresh uv): doctor gets it on PATH, like a new window
        $env:NO_COLOR = '1'
        $oldPath = $env:Path
        $env:Path = (Split-Path -Parent $uv) + ';' + $env:Path
        try { $doc = Invoke-Logged $al @('doctor') } finally { $env:Path = $oldPath }
        if ($color) { Remove-Item Env:\NO_COLOR -ErrorAction SilentlyContinue }

        # ------------------------------------------------------------------ summary
        $names = @($harn -split ',\s*' | Where-Object { $_ })
        $openbot = [bool]($names | Where-Object { $_ -match 'OpenBot' })
        $n = @($names | Where-Object { $_ -notmatch 'OpenBot' }).Count
        Write-Host ''
        Say "Agent Loadout $cur terpasang." 'Green'
        Write-Host "  Terpasang : perintah agentloadout, server MCP di $n agen, skill panduan"
        Write-Host ("  Data di   : " + (Show-Path $data))
        if ($catNote) { Write-Host "  Katalog   : $catNote" }
        $onPath = Get-Command agentloadout.exe -ErrorAction SilentlyContinue
        if (-not $onPath -or ($onPath.Source -ne $al)) {
            Write-Host ''
            Write-Host 'Perintah agentloadout belum dikenali di jendela ini. Jalankan sekali:'
            Write-Host "  & '$uv' tool update-shell"
        }
        Write-Host 'Buka PowerShell baru agar perintah agentloadout dikenali.'
        Write-Host ''
        Say 'Langkah berikutnya' 'White'
        Write-Host "  1. Restart aplikasi agen Anda (tutup lalu buka lagi $harn)."
        # T3 (wizard PIN di web): setelah wizard masuk, ganti langkah 2 dengan teks SPEC:
        #   "Buat PIN persetujuan: buka http://127.0.0.1:<port> di browser komputer ini."
        #   (Windows tetap memakai set-pin bila wizard hanya untuk Linux, keputusan K2.)
        Write-Host '  2. Buat PIN persetujuan di terminal Anda sendiri (bukan lewat agen):'
        Write-Host '       agentloadout set-pin'
        Write-Host '  3. Minta agen: "cari MCP server untuk ..." di katalog.'
        if ($openbot) {
            Write-Host ''
            Write-Host 'OpenBot: skrip ini tidak bisa mendaftarkan MCP di OpenBot. Minta agen OpenBot Anda:'
            Write-Host "  `"Daftarkan MCP server agentloadout dengan perintah $mcpCmd lewat openbot.save_mcp_server,"
            Write-Host '   pasang skill panduan agentloadout, lalu periksa dengan openbot.list_mcp_servers."'
        }
        Write-Host ''
        $okN = 0; $warnN = 0; $failN = 1
        if ($doc.Out -match 'Hasil: (\d+) OK, (\d+) peringatan, (\d+) gagal') {
            $okN = [int]$Matches[1]; $warnN = [int]$Matches[2]; $failN = [int]$Matches[3]
        }
        $pinWarn = @(($doc.Out -split "`n") | Where-Object { $_ -match '^\s*PERINGATAN\s+PIN ' }).Count
        if ($failN -ne 0 -or $warnN -gt $pinWarn) {
            Write-Host $doc.Out
        } elseif ($pinWarn) {
            Write-Host "Cek kesehatan: $okN OK, $warnN peringatan (PIN belum dibuat, itu langkah 2)."
        } else {
            Write-Host "Cek kesehatan: $okN OK, 0 peringatan."
        }
        Write-Host "Jalankan ulang perintah install kapan saja untuk memperbarui. Hapus: $uninstallCmd"
    } catch {
        if ("$_" -ne 'agentloadout-install-stopped') {
            Write-Log ("galat: " + "$_")
            Write-Host ''
            Say "Pemasangan berhenti karena galat tak terduga: $_" 'Red'
            Write-Host ("  Log      : " + (Show-Path "$script:AlLog"))
        }
    }
}

Invoke-AgentLoadoutInstaller $args
