@echo off
REM ===========================================================================
REM batch_gate.cmd - one-command gate for a batch (AgentNodes, W1 flow B)
REM
REM Why this exists: every batch ends with the same checks, and hand-typed
REM commands drift (this repo once shipped "46 violations" when the real
REM number was 0, and three different test counts for one tree). Pin the
REM interpreters, pin the anchor, one command.
REM
REM Usage:
REM   scripts\batch_gate.cmd                  default: skip graphify
REM   scripts\batch_gate.cmd --graph          add graphify extract + audit
REM   scripts\batch_gate.cmd --update-anchor  rewrite the collect anchor
REM
REM Two interpreters on purpose - environment reality, not tidiness:
REM   PYTEST_PI (Python 3.13): has pytest, LACKS playwright. Since
REM       2026-11-10 the 5 e2e modules carry pytest.importorskip guards,
REM       so a missing playwright degrades them to module-level SKIPS and
REM       collect errors stay at 0 (errors_expected). This gate still
REM       judges the NUMBERS and deliberately ignores pytest's exit code.
REM   PROBE_PI (Python 3.12): runs the scripts/arch/* gates (parser deps
REM       live in this env).
REM   Both are absolute paths: the two envs once disagreed on the same test.
REM
REM Encoding: this file is pure ASCII on purpose. The Windows console is
REM GBK (cp936); non-GBK characters in a .cmd can abort with
REM UnicodeEncodeError (see scripts/README.md "Windows console encoding").
REM Verdict lines stay ASCII: OK / X / SKIP / ALL GREEN / FAIL.
REM ===========================================================================
setlocal enabledelayedexpansion

REM --- pinned interpreters (dual-track, see header) --------------------------
set "PYTEST_PI=C:\Users\1\AppData\Local\Programs\Python\Python313\python.exe"
set "PROBE_PI=D:\tools\python312\python.exe"

set "ROOT=%~dp0.."
for %%i in ("%ROOT%") do set "ROOT=%%~fi"
set "ANCHOR=%ROOT%\tests\baselines\collect_anchor.json"
set "GRAPH_OUT=%ROOT%\tmp\batch_gate"
set "LOG1=%TEMP%\batch_gate_collect.log"

set "FAILED=0"
set "WANT_GRAPH=0"
set "UPDATE_ANCHOR=0"

for %%a in (%*) do (
    if /I "%%a"=="--graph" set "WANT_GRAPH=1"
    if /I "%%a"=="--update-anchor" set "UPDATE_ANCHOR=1"
)

pushd "%ROOT%" >nul 2>&1
if errorlevel 1 (
    echo [X] cannot enter repo root: %ROOT%
    exit /b 1
)

echo.
echo ============================================================
echo  batch_gate  root: %CD%
echo ============================================================

REM --- step 1/19: pytest collect directional anchor ------------------------
echo.
echo [1/19] pytest collect anchor
call :step_collect
if errorlevel 1 set "FAILED=1"

REM --- step 2/19: cross-layer import direction -----------------------------
echo.
echo [2/19] dangling imports + layer direction
call :step_dangling
if errorlevel 1 set "FAILED=1"

REM --- step 3/19: non-import path literals ----------------------------------
echo.
echo [3/19] path literals
call :step_path_literals
if errorlevel 1 set "FAILED=1"

REM --- step 4/19: capability requires (W1, optional while landing) ----------
echo.
echo [4/19] capability requires
call :step_capability
if errorlevel 1 set "FAILED=1"

REM --- step 5/19: semantic placement (W1, optional while landing) -----------
echo.
echo [5/19] semantic placement
call :step_semantics
if errorlevel 1 set "FAILED=1"

REM --- step 6/19: tool name references (batch 4c) --------------------------
echo.
echo [6/19] tool references
call :step_tool_refs
if errorlevel 1 set "FAILED=1"

echo [7/19] kernel nouns
call :step_kernel_nouns
if errorlevel 1 set "FAILED=1"

echo [8/19] env access ^(settings read layer^)
call :step_env_access
if errorlevel 1 set "FAILED=1"

echo [9/19] framework doc numbers ^(v1.2^)
call :step_framework_numbers
if errorlevel 1 set "FAILED=1"

echo [10/19] logging assembly ^(discipline^)
call :step_logging_entry
if errorlevel 1 set "FAILED=1"

echo [11/19] no relative imports
call :step_no_relative_imports
if errorlevel 1 set "FAILED=1"

echo [12/19] kernel package SCC ^(module-level cycles^)
call :step_kernel_scc
if errorlevel 1 set "FAILED=1"

echo [13/19] token hygiene ^(bare hex / off-scale font / bad gradient^)
call :step_token_hygiene
if errorlevel 1 set "FAILED=1"

echo [14/19] doc links reachable ^(relative paths in docs/^)
call :step_doc_links
if errorlevel 1 set "FAILED=1"

echo [15/19] locus manifest drift ^(AGENTS.md / .rules/rules.md^)
call :step_locus_inventory
if errorlevel 1 set "FAILED=1"

echo [16/19] architecture cluster counts ^(L3 strips / L4 buckets^)
call :step_cluster_counts
if errorlevel 1 set "FAILED=1"

echo [17/19] doc code references ^(file:line drift under docs/^)
call :step_doc_code_refs
if errorlevel 1 set "FAILED=1"

REM --- step 18/19: openapi snapshot drift (contract vs live routes) -------------
echo [18/19] openapi snapshot drift ^(committed snapshot vs live routes^)
call :step_openapi
if errorlevel 1 set "FAILED=1"

REM --- step 19/19: ruff lint (src + scripts/arch) ---------------------------
echo [19/19] ruff lint ^(src + scripts/arch^)
call :step_ruff
if errorlevel 1 set "FAILED=1"

REM --- graphify symbolic audit (optional, second dimension) ------------------
echo.
echo [opt] graphify symbolic audit ^(optional^)
if "%WANT_GRAPH%"=="1" (
    call :step_graph
    if errorlevel 1 set "FAILED=1"
) else (
    echo   [SKIP] pass --graph to enable
)

REM --- coverage anchor: directional regression check (no rerun) -------
REM Design (2026-12-03, audit: docs/design/test-coverage-audit-and-plan-20261203.md):
REM   missing the 90% target = known gap, does NOT fail the gate;
REM   dropping below the directional anchor = regression, hard fail.
REM   Full run: scripts\cov_gate.py --run (about 3-5 min); this step only judges.
REM NOTE: this file is pure ASCII on purpose -- see the header. Do not add
REM   non-GBK characters here (they break cmd parsing on cp936).
echo.
echo [cov] coverage anchor ^(directional, no rerun^)
call :step_coverage
if errorlevel 1 set "FAILED=1"

REM --- verdict --------------------------------------------------------------
echo.
echo ============================================================
if "%FAILED%"=="1" (
    echo  batch_gate: FAIL
    popd >nul
    endlocal
    exit /b 1
)
echo  batch_gate: ALL GREEN
popd >nul
endlocal
exit /b 0

:step_coverage
REM Read the most recent coverage log and judge it against the anchor.
set "COVLOG=%ROOT%\tmp\coverage_run.log"
if not exist "%COVLOG%" set "COVLOG=%ROOT%\tmp\probe\cov_full.log"
if not exist "%COVLOG%" (
    echo   [SKIP] no coverage log ^(run: python scripts\cov_gate.py --run^)
    exit /b 0
)
"%PROBE_PI%" scripts\cov_gate.py "%COVLOG%"
if errorlevel 1 (
    echo   [X] coverage anchor regressed ^(below baseline^)
    exit /b 1
)
exit /b 0


REM ===========================================================================
REM subroutines (never fall through: main body exits above)
REM every subroutine prints its own [OK]/[X] and returns 0/1 via exit /b
REM ===========================================================================

:step_collect
set "LOG=%LOG1%"
REM -p no:hypothesis* : this host's application-control policy blocks
REM hypothesis' native DLL (_native). Without these flags pytest dies at
REM plugin load and prints no summary at all (seen 2026-11-09). Disabling
REM the plugin does not change collection counts.
"%PYTEST_PI%" -m pytest tests --collect-only -q -p no:hypothesispytest -p no:hypothesis > "%LOG%" 2>&1
REM Nonzero exit here would mean a real collection break (playwright-missing
REM e2e modules self-skip since 2026-11-10, errors_expected=0). The gate
REM still judges the parsed numbers, never pytest's exit code.
set "LINE="
for /f "delims=" %%L in ('findstr /r /c:"^[0-9][0-9]* tests collected" "%LOG%"') do set "LINE=%%L"
if not defined LINE (
    echo   [X] collect summary not found - pytest died before reporting
    call :tail "%LOG%" 25
    exit /b 1
)
REM line shape: "6158 tests collected, 5 errors in 3.89s"
REM   The first field after "collected, " is the error count. With 0 errors
REM   pytest omits the whole "N errors" clause, so 0 is the default.
for /f "tokens=1" %%a in ("!LINE!") do set "NCOLLECT=%%a"
set "NERRORS=0"
set "ERRSUB=!LINE:*collected, =!"
if not "!ERRSUB!"=="!LINE!" for /f "tokens=1" %%a in ("!ERRSUB!") do set "NERRORS=%%a"
for /f "delims=0123456789" %%x in ("!NERRORS!") do set "NERRORS="
if not defined NERRORS set "NERRORS=0"

if "%UPDATE_ANCHOR%"=="1" (
    call :write_anchor !NCOLLECT! !NERRORS!
    if errorlevel 1 (
        echo   [X] could not write anchor: %ANCHOR%
        exit /b 1
    )
    echo   [OK] anchor written: !NCOLLECT! collected, !NERRORS! errors
    exit /b 0
)

if not exist "%ANCHOR%" (
    echo   [X] anchor missing: %ANCHOR%
    echo       run first: scripts\batch_gate.cmd --update-anchor
    exit /b 1
)

REM Parse anchor without a JSON dep: pull the number after each key.
REM Works for both compact one-line and pretty-printed JSON.
set "MINC="
set "MAXE="
for /f "usebackq delims=" %%L in ("%ANCHOR%") do (
    set "LN=%%L"
    set "LN=!LN:"=!"
    set "REST=!LN:*min_collected:=!"
    if not "!REST!"=="!LN!" for /f "tokens=1 delims=, " %%v in ("!REST!") do set "MINC=%%v"
    set "REST=!LN:*errors_expected:=!"
    if not "!REST!"=="!LN!" for /f "tokens=1 delims=, " %%v in ("!REST!") do set "MAXE=%%v"
)
REM Reject anything that is not pure digits (guards against stray text).
if defined MINC for /f "delims=0123456789" %%x in ("!MINC!") do set "MINC="
if defined MAXE for /f "delims=0123456789" %%x in ("!MAXE!") do set "MAXE="
if not defined MINC (
    echo   [X] anchor has no usable min_collected: %ANCHOR%
    echo       rewrite it: scripts\batch_gate.cmd --update-anchor
    exit /b 1
)
if not defined MAXE (
    echo   [X] anchor has no usable errors_expected: %ANCHOR%
    echo       rewrite it: scripts\batch_gate.cmd --update-anchor
    exit /b 1
)

if !NCOLLECT! LSS !MINC! (
    echo   [X] collected dropped: !NCOLLECT! ^< anchor min !MINC!
    exit /b 1
)
if not "!NERRORS!"=="!MAXE!" (
    echo   [X] collect errors changed: !NERRORS! vs anchor !MAXE!
    exit /b 1
)
echo   [OK] collect: !NCOLLECT! tests ^(anchor min !MINC!^), !NERRORS! errors ^(expected !MAXE!^)
exit /b 0


:write_anchor
REM %1 = collected, %2 = errors. Only the two numbers are refreshed: an
REM existing "note" is carried over verbatim (it documents WHY the errors are
REM expected), so re-running --update-anchor never erases that history.
REM Written as ONE compact line + CRLF, which is this file's on-disk shape:
REM a refresh with unchanged numbers therefore leaves the working tree clean.
REM The default note uses \u escapes so this .cmd stays pure ASCII while the
REM JSON on disk stays readable UTF-8.
"%PROBE_PI%" -c "import json,os,sys; p=sys.argv[1]; note='errors \u5168\u90e8\u4e3a playwright \u7f3a\u5931'; old=json.load(open(p,encoding='utf-8')) if os.path.exists(p) else {}; note=old.get('note') or note; f=open(p,'w',encoding='utf-8',newline='\r\n'); json.dump({'min_collected': int(sys.argv[2]), 'errors_expected': int(sys.argv[3]), 'note': note}, f, ensure_ascii=False); f.write('\n'); f.close()" "%ANCHOR%" %1 %2
if errorlevel 1 exit /b 1
exit /b 0


:step_dangling
set "LOG=%TEMP%\batch_gate_step2.log"
"%PROBE_PI%" scripts\arch\check_dangling_imports.py --layers > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_dangling_imports.py --layers: violations found
    call :tail "%LOG%" 25
    exit /b 1
)
echo   [OK] dangling imports: 0
exit /b 0


:step_path_literals
set "LOG=%TEMP%\batch_gate_step3.log"
"%PROBE_PI%" scripts\arch\check_path_literals.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_path_literals.py: problems found
    call :tail "%LOG%" 25
    exit /b 1
)
echo   [OK] path literals: 0
exit /b 0


:step_capability
if not exist "scripts\arch\check_capability_requires.py" (
    echo   [SKIP] check_capability_requires.py not present
    exit /b 0
)
set "LOG=%TEMP%\batch_gate_step4.log"
"%PROBE_PI%" scripts\arch\check_capability_requires.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_capability_requires.py: problems found
    call :tail "%LOG%" 25
    exit /b 1
)
echo   [OK] capability requires: consistent
exit /b 0


:step_semantics
if not exist "scripts\arch\check_semantics_placement.py" (
    echo   [SKIP] check_semantics_placement.py not present
    exit /b 0
)
set "LOG=%TEMP%\batch_gate_step5.log"
"%PROBE_PI%" scripts\arch\check_semantics_placement.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_semantics_placement.py: problems found
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] semantic placement: consistent
exit /b 0


:step_tool_refs
if not exist "scripts\arch\check_tool_refs.py" (
    echo   [SKIP] check_tool_refs.py not present
    exit /b 0
)
set "LOG=%TEMP%\batch_gate_step6.log"
"%PROBE_PI%" scripts\arch\check_tool_refs.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_tool_refs.py: violations found
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] tool refs: consistent
exit /b 0


:step_kernel_nouns
if not exist "scripts\arch\check_kernel_nouns.py" (
    echo   [SKIP] check_kernel_nouns.py not present
    exit /b 0
)
set "LOG=%TEMP%\batch_gate_step7.log"
"%PROBE_PI%" scripts\arch\check_kernel_nouns.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_kernel_nouns.py: business nouns in kernel
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] kernel nouns: clean
exit /b 0


:step_env_access
REM Batch B migrated all call sites, so this is now a HARD gate:
REM any direct os.environ.get of a project-prefixed var fails the batch.
if not exist "scripts\arch\check_env_access.py" (
    echo   [SKIP] check_env_access.py not present
    exit /b 0
)
set "LOG=%TEMP%\batch_gate_step8.log"
"%PROBE_PI%" scripts\arch\check_env_access.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_env_access.py: direct env reads bypass settings
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] env access: all config reads via settings
exit /b 0


:step_framework_numbers
REM Framework doc layer totals must match the code (check_framework_numbers.py).
REM Why this step: v1.1 HTML carried 4 hardcoded size snapshots that were all
REM overturned within 3 weeks, with no script checking them. Those numbers now
REM live in docs/design/framework-and-principles-v1.2.md and are pinned here.
if not exist "scripts\arch\check_framework_numbers.py" (
    echo   [SKIP] check_framework_numbers.py not present
    exit /b 0
)
set "LOG=%TEMP%\batch_gate_step9.log"
"%PROBE_PI%" scripts\arch\check_framework_numbers.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_framework_numbers.py: framework doc numbers drifted
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] framework doc numbers: consistent
exit /b 0


:step_logging_entry
REM Why this step: module loggers are zero-config handles; ALL configuration
REM lives in one configure_logging (foundation/observability). This gate pins
REM two invariants: (1) no assembly calls (basicConfig/addHandler/setLevel/...)
REM outside the observability package; (2) no bare getLogger() (root) outside it.
if not exist "scripts\arch\check_logging_assembly.py" (
    echo   [SKIP] check_logging_assembly.py not present
    exit /b 0
)
set "LOG=%TEMP%\batch_gate_step10.log"
"%PROBE_PI%" scripts\arch\check_logging_assembly.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_logging_assembly.py: assembly discipline violated
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] logging assembly: discipline holds
exit /b 0


:step_no_relative_imports
REM Relative imports are banned in src/agentnodes (2026-11-17 migration,
REM 498 sites -> 0 across 6 batches). Why: `from .x import y` requires the
REM reader to know the file's package, degrades move-refactor error messages,
REM and blocks symbol->module search. No exemptions.
if not exist "scripts\arch\check_no_relative_imports.py" (
    echo   [SKIP] check_no_relative_imports.py not present
    exit /b 0
)
set "LOG=%TEMP%\batch_gate_step11.log"
"%PROBE_PI%" scripts\arch\check_no_relative_imports.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_no_relative_imports.py: relative imports found
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] relative imports: 0
exit /b 0


:step_cluster_counts
REM Diagram cluster counts (L3 strip titles + sub-boxes, L4 buckets) must
REM match the code. Why this step: sync_architecture_diagram.py maintains layer
REM totals / edge counts, but the in-layer cluster numbers were hand-refreshed
REM with no gate -- the L3 strip titles sat on a 2026-12-02 snapshot for five
REM working days (15.2k rows / 44 files vs the real 43 / 48 / 139), and the six
REM L4 buckets summed to 11.1k against a 12.6k layer badge on the same page.
if not exist "scripts\arch\check_cluster_counts.py" (
    echo   [X] check_cluster_counts.py not present
    exit /b 1
)
set "LOG=%TEMP%\batch_gate_step16.log"
"%PROBE_PI%" scripts\arch\check_cluster_counts.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_cluster_counts.py: cluster counts drifted
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] cluster counts: consistent
exit /b 0


:step_doc_code_refs
REM Docs cite code by file:line as evidence ("current-state claims carry
REM file:line, verifiable"). check_doc_links.py does not cover these: it
REM strips inline code before scanning, so file.py:123 never reaches it, and
REM check_framework_numbers.py only compares file/line counts. A parallel edit
REM can therefore move a symbol and leave every citation silently stale --
REM 2026-12-08 one drifted by a single line and only a manual re-read caught it.
REM Only NEW drift fails: existing drift is baselined in
REM tests/baselines/doc_code_refs.json (same shape as collect_anchor.json).
if not exist "scripts\arch\check_doc_code_refs.py" (
    echo   [X] check_doc_code_refs.py not present
    exit /b 1
)
set "LOG=%TEMP%\batch_gate_step17.log"
"%PROBE_PI%" scripts\arch\check_doc_code_refs.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_doc_code_refs.py: new drifted code refs under docs/
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] doc code references: no new drift
exit /b 0


:step_kernel_scc
REM Kernel sub-package import cycles (2026-11-18 order 4 / plan 11.4-K2).
REM Module-level cycle = import-time init risk -> HARD fail. Lazy (in-function)
REM cycles = runtime collaboration -> must be registered with an owner in
REM check_kernel_scc.py::KNOWN_LAZY_SCCS, else fail (no silent growth).
if not exist "scripts\arch\check_kernel_scc.py" (
    echo   [SKIP] check_kernel_scc.py not present
    exit /b 0
)
set "LOG=%TEMP%\batch_gate_step12.log"
"%PROBE_PI%" scripts\arch\check_kernel_scc.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_kernel_scc.py: kernel package cycles found
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] kernel SCC: no module-level cycles
exit /b 0


:step_token_hygiene
REM Frontend token hygiene (P1-1 C batch): bare hex / off-scale font / bad gradient.
REM Current violations are baselined; the gate fails only when the count grows.
if not exist "scripts\arch\check_token_hygiene.py" (
    echo   [SKIP] check_token_hygiene.py not present
    exit /b 0
)
set "LOG=%TEMP%\batch_gate_step13.log"
"%PROBE_PI%" scripts\arch\check_token_hygiene.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_token_hygiene.py: hygiene violations above baseline
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] token hygiene: violations within baseline
exit /b 0


:step_doc_links
REM Why this step: docs/ files get relocated in batches (design/ -> archive/,
REM new topic folders). Relative links break silently, and nothing else in the
REM repo detects a dead link. Governance plan G5 asks for exactly this gate.
if not exist "scripts\arch\check_doc_links.py" (
    echo   [SKIP] check_doc_links.py not present
    exit /b 0
)
set "LOG=%TEMP%\batch_gate_step14.log"
"%PROBE_PI%" scripts\arch\check_doc_links.py > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] check_doc_links.py: dead relative links found
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] doc links: all reachable
exit /b 0


:step_locus_inventory
REM Why this step: the locus manifest (src/agentnodes/kernel/evolution/gene-locus-manifest-*.json)
REM registers 30 loci + 2 structural blocks + counts + the source file hashes.
REM Until this was wired in, only a human ran --check, so drift of AGENTS.md
REM or .rules/rules.md stayed invisible - a green gate nobody runs is not a
REM gate (R-011: a green gate does not mean no violation).
REM Nonzero exit = any registered entry differs from the current sources.
if not exist "scripts\dev\gene_locus_inventory.py" (
    echo   [X] gene_locus_inventory.py not present
    exit /b 1
)
set "LOG=%TEMP%\batch_gate_step15.log"
"%PROBE_PI%" scripts\dev\gene_locus_inventory.py --check > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] gene_locus_inventory.py --check: locus manifest drifted
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] locus manifest: no drift
exit /b 0


:step_openapi
REM The committed webui/frontend/openapi.json must match the live API surface.
REM CI already runs this (tests.yml architecture-gates); wiring it here keeps
REM the local gate and CI judging by the same standard. 2026-12-08: an endpoint
REM docstring change left the snapshot stale while the local gate stayed green.
REM The script imports the app, so the repo src must be importable.
set "PYTHONPATH=%ROOT%\src"
if not exist "scripts\export_openapi.py" (
    echo   [X] export_openapi.py not present
    exit /b 1
)
set "LOG=%TEMP%\batch_gate_step18.log"
"%PROBE_PI%" scripts\export_openapi.py --check > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] export_openapi.py --check: openapi snapshot drifted
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] openapi snapshot: no drift
exit /b 0


:step_ruff
REM Ruff lint over the same scope CI checks (src + scripts/arch). 2026-12-09: the
REM local gate had NO lint step at all -- lint violations only turned CI red after
REM push, while rules.md 2.4 defines batch_gate ALL GREEN as the pre-commit bar.
REM Scope must match CI (tests.yml lint job) exactly, else local and CI disagree.
REM NOTE: PROBE_PI ruff version may differ from CI; CI is the authority.
set "LOG=%TEMP%\batch_gate_step19.log"
"%PROBE_PI%" -m ruff check src scripts\arch > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] ruff: lint violations in src/ or scripts/arch/
    call :tail "%LOG%" 30
    exit /b 1
)
echo   [OK] ruff: no lint violations (src + scripts/arch)
exit /b 0


:step_graphset "LOG=%TEMP%\batch_gate_graphify.log"
if exist "%GRAPH_OUT%" rmdir /s /q "%GRAPH_OUT%" >nul 2>&1
"%PROBE_PI%" -m graphify extract . --code-only --no-cluster --out "%GRAPH_OUT%" > "%LOG%" 2>&1
if errorlevel 1 (
    echo   [X] graphify extract failed
    call :tail "%LOG%" 20
    exit /b 1
)
set "GRAPH_JSON=%GRAPH_OUT%\graphify-out\graph.json"
if not exist "%GRAPH_JSON%" (
    echo   [X] graphify produced no graph.json at %GRAPH_JSON%
    call :tail "%LOG%" 20
    exit /b 1
)
"%PROBE_PI%" scripts\arch\graph_layer_audit.py "%GRAPH_JSON%"
if errorlevel 1 (
    echo   [X] graph_layer_audit.py failed
    exit /b 1
)
echo   [OK] graph audit complete
exit /b 0


:tail
REM Print the last N lines of a log so a failure comes with its own summary.
setlocal enabledelayedexpansion
set "F=%~1"
set "N=%~2"
if not exist "!F!" (
    echo   [X] no log at !F!
    endlocal
    exit /b 0
)
set "TOT=0"
for /f %%c in ('find /c /v "" ^< "!F!" 2^>nul') do set "TOT=%%c"
set /a "SKIP=!TOT!-!N!"
if !SKIP! lss 0 set "SKIP=0"
more +!SKIP! "!F!" 2>nul
endlocal
exit /b 0
