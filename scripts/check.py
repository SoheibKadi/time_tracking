"""Run every check that must pass before a commit. CI runs this same script.

    python scripts/check.py            # everything
    python scripts/check.py python     # or: dashboard, scripts

Needs: pip install -r backend/requirements.txt -r tests/requirements.txt
       npm ci   (in dashboard/)
"""
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD = ROOT / "dashboard"
PY = sys.executable
NPM = shutil.which("npm") or "npm"
NPX = shutil.which("npx") or "npx"

# KNOWN DEBT: scripts that do not parse on Windows PowerShell 5.1 yet.
# The check also fails if one of these starts passing, so the list stays true.
KNOWN_BROKEN_PS1 = {"deploy-pages.ps1"}

GROUPS = {
    "python": [
        ("ruff", [PY, "-m", "ruff", "check", "."], ROOT),
        ("backend tests", [PY, "-m", "pytest", "tests/backend", "-q", "-n", "4"], ROOT),
        ("agent tests", [PY, "-m", "pytest", "tests/agent", "-q"], ROOT),
    ],
    "dashboard": [
        ("eslint", [NPM, "run", "lint"], DASHBOARD),
        ("typecheck", [NPX, "tsc", "--noEmit"], DASHBOARD),
        ("dashboard tests", [NPM, "test"], DASHBOARD),
    ],
    "scripts": [("powershell 5.1 syntax", None, ROOT)],
}


def check_powershell() -> tuple[bool, str]:
    exe = shutil.which("powershell")
    if not exe:
        return True, "SKIPPED: Windows PowerShell not available"
    problems = []
    for path in sorted((ROOT / "scripts").glob("*.ps1")):
        command = (
            "$t=$null; $e=$null; [void][System.Management.Automation.Language.Parser]"
            f"::ParseFile('{path}', [ref]$t, [ref]$e); exit $e.Count"
        )
        broken = subprocess.run([exe, "-NoProfile", "-Command", command]).returncode != 0
        if broken and path.name not in KNOWN_BROKEN_PS1:
            problems.append(f"{path.name} does not parse")
        elif not broken and path.name in KNOWN_BROKEN_PS1:
            problems.append(f"{path.name} parses now: remove it from KNOWN_BROKEN_PS1")
    return not problems, "\n".join(problems)


def run(check) -> bool:
    name, command, cwd = check
    start = time.time()
    if command is None:
        ok, output = check_powershell()
    else:
        result = subprocess.run(
            command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
        )
        ok, output = result.returncode == 0, result.stdout
    status = "PASS" if ok else "FAIL"
    if ok and output.startswith("SKIPPED"):
        status = output
    detail = "" if ok else f"\n{output.strip()}\n"
    print(f"{status}  {name} ({time.time() - start:.0f}s){detail}", flush=True)
    return ok


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    wanted = sys.argv[1:] or list(GROUPS)
    unknown = set(wanted) - set(GROUPS)
    if unknown:
        print(f"Unknown group: {', '.join(sorted(unknown))}. Choose from {', '.join(GROUPS)}.")
        return 2
    checks = [check for group in wanted for check in GROUPS[group]]
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(run, checks))
    print("\nAll checks passed." if all(results) else "\nChecks failed.")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
