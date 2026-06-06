# Scripts Directory

This directory contains various utility scripts for the QMT Bridge project.

## Directory Structure

- `debug/`: Scripts for debugging specific features or issues.
  - `debug_tick.py`: A script to debug tick data retrieval.
- `windows/`: PowerShell scripts for Windows deployment and management.
  - `build_release.ps1`: Builds the release package.
  - `install_service.ps1`: Installs the QMT Bridge as a Windows service.
  - `switch_version.ps1`: Switches between different versions of the QMT Bridge.
  - `watchdog.ps1`: Monitors the QMT Bridge service and restarts it if necessary.
- `pre-commit-security-check.sh`: A shell script to run security checks before committing code.
- `vm_headless_validate.py`: A Python script to validate the QMT Bridge in a headless VM environment.

## Usage

### Debugging

To run the debug tick script:

```bash
python scripts/debug/debug_tick.py
```

### Windows Deployment

These scripts are intended to be run on a Windows machine.

### Security Check

To run the security check manually:

```bash
./scripts/pre-commit-security-check.sh
```

### VM Validation

To validate the QMT Bridge in a headless VM:

```bash
python scripts/vm_headless_validate.py
```
