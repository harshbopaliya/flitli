# Flitli one-line install for Windows (#169, part of #5).
#
#   irm https://raw.githubusercontent.com/harshbopaliya/flitli/main/install.ps1 | iex
#
# What it does, with no admin rights:
#   1. installs uv (Astral's official installer) if `uv` is missing;
#   2. installs Flitli from GitHub into its own uv tool environment with
#      Python 3.12 and the `voice` and `screen` extras that `flitli live` needs;
#   3. puts a "Flitli" shortcut in your own Start menu that runs `flitli live`;
#   4. makes ~/.config/flitli/.env from .env.example if you have none yet
#      (empty values only: your keys are never read, printed or asked for);
#   5. asks whether to set up browser control (optional; skipped when nobody
#      can answer, and a failure there does not fail the install);
#   6. runs `flitli doctor` and prints what to do next.
#
# Running it again upgrades Flitli in place and replaces the one shortcut.
# Set FLITLI_INSTALL_DRY_RUN=1 to print each step without changing anything.
#
# Everything runs inside the script block below, so nothing (variables,
# functions, error settings) is left behind in your PowerShell session, and
# an error ends the install with a plain message instead of closing the window.

& {
    $ErrorActionPreference = 'Stop'

    $Repo = 'https://github.com/harshbopaliya/flitli'
    $Source = "flitli[voice,screen] @ $Repo/archive/refs/heads/main.zip"
    $EnvExampleUrl = 'https://raw.githubusercontent.com/harshbopaliya/flitli/main/.env.example'
    $UvInstallCommand = 'irm https://astral.sh/uv/install.ps1 | iex'
    $DryRun = ($env:FLITLI_INSTALL_DRY_RUN -eq '1')

    function Write-Step([string]$Text) {
        Write-Host ''
        Write-Host "==> $Text" -ForegroundColor Cyan
    }

    function Write-DryRun([string]$Text) {
        Write-Host "    [dry run] would $Text" -ForegroundColor Yellow
    }

    function Stop-Install([string]$Text) {
        throw $Text
    }

    function Find-Uv {
        $found = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($found) { return $found.Path }
        # Just installed: the installer adds its folder to your user PATH,
        # which this window does not see yet, so look where it puts uv.
        $dirs = @($env:UV_INSTALL_DIR, $env:XDG_BIN_HOME, (Join-Path $HOME '.local\bin'), (Join-Path $HOME '.cargo\bin'))
        foreach ($dir in $dirs) {
            if ($dir) {
                $exe = Join-Path $dir 'uv.exe'
                if (Test-Path -LiteralPath $exe) { return $exe }
            }
        }
        return $null
    }

    # No console to answer on (a script, a pipe, -NonInteractive) means no.
    function Confirm-Optional([string]$Question) {
        try {
            if (-not [Environment]::UserInteractive -or [Console]::IsInputRedirected) { return $false }
            $choices = [System.Management.Automation.Host.ChoiceDescription[]]@('&Yes', '&No')
            return ($Host.UI.PromptForChoice('', $Question, $choices, 1) -eq 0)
        } catch {
            return $false
        }
    }

    # Optional: nothing here may stop the install.
    function Install-Browser {
        $steps = 'npm install -g agent-browser; agent-browser install'
        try {
            if (Get-Command agent-browser -CommandType Application -ErrorAction SilentlyContinue) {
                Write-Host '    agent-browser is already installed; flitli doctor below says if it is ready.'
                return
            }
            $npm = Get-Command npm -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if (-not $npm) {
                Write-Host "    skipped: npm was not found. Install Node.js, then run: $steps"
                return
            }
            if (-not (Confirm-Optional 'Let Flitli use websites? This installs agent-browser with npm and downloads a Chrome browser.')) {
                Write-Host "    skipped. To set it up later, run: $steps"
                return
            }
            & $npm.Path install -g agent-browser
            if ($LASTEXITCODE -ne 0) { throw "npm ended with exit code $LASTEXITCODE" }
            $found = Get-Command agent-browser -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if (-not $found) { throw 'agent-browser was not found after npm installed it' }
            & $found.Path install
            if ($LASTEXITCODE -ne 0) { throw "agent-browser install ended with exit code $LASTEXITCODE" }
            Write-Host '    browser control is set up.'
        } catch {
            Write-Host "    could not set up browser control: $($_.Exception.Message)" -ForegroundColor Yellow
            Write-Host "    Flitli works without it. To try again later, run: $steps" -ForegroundColor Yellow
        }
    }

    try {
        if ($env:OS -ne 'Windows_NT') {
            Stop-Install "this script is for Windows. On macOS or Linux, follow the Quick start in $Repo#quick-start"
        }

        Write-Host 'Installing Flitli: speak to your computer in 22 Indian languages or English.'
        if ($DryRun) {
            Write-Host 'Dry run (FLITLI_INSTALL_DRY_RUN=1): nothing is downloaded, installed or changed.' -ForegroundColor Yellow
        }

        if (-not $DryRun -and (Get-Process -Name flitli -ErrorAction SilentlyContinue)) {
            Stop-Install 'Flitli is running. Close it first (right-click the butterfly, then Quit), then run this again.'
        }

        # 1. uv
        Write-Step 'uv (Astral''s Python tool installer)'
        $uv = Find-Uv
        if ($uv) {
            Write-Host "    found: $uv"
        } elseif ($DryRun) {
            Write-DryRun "install uv with: powershell -ExecutionPolicy ByPass -c `"$UvInstallCommand`""
        } else {
            Write-Host '    not found, installing it with the official installer from astral.sh'
            & powershell -NoProfile -ExecutionPolicy ByPass -c $UvInstallCommand
            if ($LASTEXITCODE -ne 0) {
                Stop-Install "installing uv failed (exit code $LASTEXITCODE). See https://docs.astral.sh/uv/getting-started/installation/"
            }
            $uv = Find-Uv
            if (-not $uv) {
                Stop-Install 'uv was installed but uv.exe was not found. Open a new PowerShell window and run this again.'
            }
            Write-Host "    installed: $uv"
        }

        # 2. Flitli in its own tool environment (--force replaces an earlier
        # install, --reinstall-package fetches the newest Flitli from GitHub).
        Write-Step 'Flitli with Python 3.12 and the voice and screen extras'
        $installArgs = @('tool', 'install', '--python', '3.12', '--force', '--reinstall-package', 'flitli', $Source)
        if ($DryRun) {
            Write-DryRun ('run: uv ' + (($installArgs | ForEach-Object { if ($_ -match ' ') { "`"$_`"" } else { $_ } }) -join ' '))
            Write-DryRun 'run: uv tool update-shell   (puts the folder with flitli.exe on your PATH)'
        } else {
            & $uv @installArgs
            if ($LASTEXITCODE -ne 0) {
                Stop-Install "uv could not install Flitli (exit code $LASTEXITCODE). Check your internet connection and run this again."
            }
            & $uv tool update-shell
            if ($LASTEXITCODE -ne 0) {
                Write-Host '    note: uv could not add its tool folder to your PATH; the Start menu shortcut still works.' -ForegroundColor Yellow
            }
        }

        # Where flitli.exe is.
        $binDir = $null
        if ($uv) {
            $binDir = (& $uv tool dir --bin | Select-Object -First 1)
            if ($LASTEXITCODE -ne 0) { $binDir = $null }
        }
        if (-not $binDir) { $binDir = Join-Path $HOME '.local\bin' }
        $binDir = "$binDir".Trim()
        $flitli = Join-Path $binDir 'flitli.exe'
        if (-not $DryRun) {
            if (-not (Test-Path -LiteralPath $flitli)) {
                Stop-Install "Flitli was installed but $flitli was not found."
            }
            if (($env:Path -split ';') -notcontains $binDir) { $env:Path = "$binDir;$env:Path" }
            Write-Host "    installed: $flitli"
        }

        # 3. Start menu shortcut, in your own Start Menu\Programs folder. The
        # same file name each time, so running this again replaces it.
        Write-Step 'Start menu shortcut "Flitli" (runs flitli live)'
        $programs = [Environment]::GetFolderPath('Programs')
        if (-not $programs) { Stop-Install 'could not find your Start menu folder.' }
        $shortcut = Join-Path $programs 'Flitli.lnk'
        if ($DryRun) {
            Write-DryRun "create or replace $shortcut -> `"$flitli`" live"
        } else {
            $shell = New-Object -ComObject WScript.Shell
            $link = $shell.CreateShortcut($shortcut)
            $link.TargetPath = $flitli
            $link.Arguments = 'live'
            $link.WorkingDirectory = $HOME
            $link.Description = 'Flitli: speak to your computer and it does the task'
            $link.WindowStyle = 7  # its console window starts minimized
            $link.Save()
            Write-Host "    saved: $shortcut"
        }

        # 4. A key file to fill in, from .env.example (all values empty).
        # An existing file is never touched or read.
        Write-Step 'Your key file'
        $keyDir = Join-Path $HOME '.config\flitli'
        $keyFile = Join-Path $keyDir '.env'
        if (Test-Path -LiteralPath $keyFile) {
            Write-Host "    already there, left as it is: $keyFile"
        } elseif ($DryRun) {
            Write-DryRun "download .env.example to $keyFile"
        } else {
            New-Item -ItemType Directory -Force -Path $keyDir | Out-Null
            try {
                Invoke-WebRequest -UseBasicParsing -Uri $EnvExampleUrl -OutFile $keyFile
                Write-Host "    made from .env.example: $keyFile"
            } catch {
                Write-Host "    could not download .env.example; make $keyFile yourself (see $Repo#quick-start)" -ForegroundColor Yellow
            }
        }

        # 5. Websites, only if wanted.
        Write-Step 'Browser control (optional)'
        if ($DryRun) {
            Write-DryRun 'ask, then run: npm install -g agent-browser; agent-browser install'
        } else {
            Install-Browser
        }

        # 6. Check what Flitli can use.
        Write-Step 'flitli doctor'
        if ($DryRun) {
            Write-DryRun "run: `"$flitli`" doctor"
        } else {
            & $flitli doctor
            if ($LASTEXITCODE -ne 0) {
                Write-Host "    note: flitli doctor ended with exit code $LASTEXITCODE; see the lines above." -ForegroundColor Yellow
            }
        }

        Write-Host ''
        if ($DryRun) {
            Write-Host 'Dry run finished: nothing was changed.' -ForegroundColor Green
        } else {
            Write-Host 'Flitli is installed.' -ForegroundColor Green
        }
        Write-Host 'Next:'
        Write-Host "  1. Open your key file:  notepad `"$keyFile`""
        Write-Host '     Fill in SARVAM_API_KEY= (speech in 22 Indian languages) and one model key,'
        Write-Host '     such as ANTHROPIC_API_KEY= or GEMINI_API_KEY=, then save it. Keys stay on your computer.'
        Write-Host '  2. Open a new PowerShell window and run:  flitli doctor'
        Write-Host '  3. Start Flitli from the Start menu ("Flitli"), or run:  flitli live'
        Write-Host '  To upgrade later, run the same install line again.'
    } catch {
        Write-Host ''
        Write-Host "Flitli was not installed: $($_.Exception.Message)" -ForegroundColor Red
    }
}
