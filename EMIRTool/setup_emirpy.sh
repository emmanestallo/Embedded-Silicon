#!/usr/bin/env bash
# setup_emirpy.sh -- create or update the Python environment `emirpy` of EMIRTool, check it, enable it.
#
#   ./setup_emirpy.sh [options]          from any shell (tcsh too): install, check, print how to enable it
#   source setup_emirpy.sh [options]     from bash or zsh: the same, then enable it in this shell
#
# Options: see usage() below or --help. Environment: EMIRPY_DIR, PYTHON (the options win).
# Needs: bash 3.2 or newer, Python 3.8 or newer with venv, zlib and ssl. No root; nothing is installed
# outside the environment directory (pip keeps its usual download cache).
# Exit code (return code when sourced): 0 SETUP PASS, 1 SETUP FAIL, 2 usage error.
#
# Part 1 runs in the calling shell when the file is sourced: POSIX syntax only, valid under `set -e` and `set -u`,
# names with the prefix _emirpy_ which are unset again. All work is done by part 2 in a bash process of its own.
# A script that sources this file without options passes its own arguments on (a rule of bash and zsh).

# ================================================================ part 1: how was the file started
_emirpy_self=
if [ -n "${ZSH_VERSION:-}" ]; then
    case "${ZSH_EVAL_CONTEXT:-}" in
        *:file*) eval '_emirpy_self=${(%):-%x}' ;;
        *) exec bash "$0" "$@" ;;                             # zsh setup_emirpy.sh
    esac
elif [ -n "${BASH_VERSION:-}" ]; then
    if [ "$BASH_SOURCE" != "$0" ]; then
        _emirpy_self=$BASH_SOURCE
    fi
else
    case "$0" in
        *setup_emirpy.sh) exec bash "$0" "$@" ;;              # sh setup_emirpy.sh, with an sh that is not bash
        *) unset _emirpy_self
           echo "setup_emirpy.sh: source it from bash or zsh, or execute it" >&2
           return 2 ;;
    esac
fi

if [ -n "$_emirpy_self" ]; then
    _emirpy_rc=0
    _emirpy_dir=
    _EMIRPY_MODE=sourced command bash "$_emirpy_self" "$@" || _emirpy_rc=$?
    if [ "$_emirpy_rc" -eq 0 ]; then
        _emirpy_dir=$(_EMIRPY_MODE=where command bash "$_emirpy_self" "$@") || _emirpy_rc=$?
    fi
    if [ -n "$_emirpy_dir" ]; then                            # empty after --help
        . "$_emirpy_dir/bin/activate" || _emirpy_rc=1
        if [ "$(command -v python)" = "${VIRTUAL_ENV:-}/bin/python" ]; then
            echo "emirpy is active: $VIRTUAL_ENV/bin/python"
        else
            echo "emirpy is active, but 'python' is an alias or function of this shell: use ${VIRTUAL_ENV:-}/bin/python"
        fi
    fi
    unset _emirpy_self _emirpy_dir
    eval "unset _emirpy_rc; return $_emirpy_rc"
fi
unset _emirpy_self

# ================================================================ part 2: the work, in a process of its own
MIN_MINOR=8                                                   # Python 3.8, as emir.py
NEWEST_MINOR=13                                               # python3.13 ... python3.8 are tried after python3
SYSTEM_BIN=${_EMIRPY_SYSTEM_BIN:-/usr/bin}                    # tried after PATH; the variable is for the tests
NEEDED=(zlib)                                                 # standard modules pip needs; ssl: see below
OPTIONAL=ctypes                                               # reported only: EMIRTool does without it
mode=${_EMIRPY_MODE:-executed}                                # executed | sourced | where (print the directory only)
unset _EMIRPY_MODE CDPATH

usage() {
    cat <<'TEXT'
Create or update the Python environment emirpy of EMIRTool, check it and enable it.

  ./setup_emirpy.sh [options]        install, check, print how to enable the environment (any shell)
  source setup_emirpy.sh [options]   the same, then enable it in the calling shell (bash, zsh)

Options:
  --dir DIR       environment directory (default: $EMIRPY_DIR, else emirpy beside this script)
  --python EXE    interpreter for a new environment (default: $PYTHON, else the first of python3, python3.13 ...
                  python3.8 on PATH, then in /usr/bin, that is 3.8 or newer and has zlib and ssl)
  --wheels DIR    install from the wheel files in DIR, without network access
  --recreate      remove the environment and build it again
  --test          run the unit tests of EMIRTool with the environment as the last check
  --qt-report     only print why the window opens or does not open here, with the existing environment
  -h, --help      this text

Run it again after a change of requirements.txt: an existing environment is updated in place.
Each check prints PASS, FAIL or SKIP; the last line is SETUP PASS or SETUP FAIL.
Exit code: 0 pass, 1 fail, 2 usage error.
TEXT
}

usage_error() {
    echo "setup_emirpy.sh: $1 (see --help)" >&2
    exit 2
}

absolute() {                                                  # absolute path; as short as its existing part allows
    local p=$1 parent
    case "$p" in /*) ;; *) p=$PWD/$p ;; esac
    while [ "$p" != / ] && [ "$p" != "${p%/}" ]; do p=${p%/}; done
    parent=$(dirname -- "$p")
    if [ -d "$p" ]; then
        p=$(cd -- "$p" && { [ -L "$p" ] && pwd -P || pwd; })  # a link: work on the directory, not on the link
    elif [ -d "$parent" ]; then
        parent=$(cd -- "$parent" && pwd)
        p=${parent%/}/$(basename -- "$p")
    fi
    printf '%s\n' "$p"
}

quoted() {                                                    # for a command line of bash, zsh, csh and tcsh
    case "$1" in
        *[!A-Za-z0-9_./+:@%-]*) printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")" ;;
        *) printf '%s' "$1" ;;
    esac
}

qt_report() { PYTHONDONTWRITEBYTECODE=1 "$venv_python" "$here/emir.py" --qt-report 2>&1 </dev/null; }

# ---------------------------------------------------------------- options
here=$(cd -- "$(dirname -- "$BASH_SOURCE")" && pwd)
requirements=$here/requirements.txt
dir=${EMIRPY_DIR:-$here/emirpy}
python_opt=${PYTHON:-}
wheels= recreate= with_tests= only_report=
while [ $# -gt 0 ]; do
    case "$1" in
        --dir|--python|--wheels)
            case "${2:-}" in ''|--*) usage_error "$1 needs a value" ;; esac
            case "$1" in --dir) dir=$2 ;; --python) python_opt=$2 ;; --wheels) wheels=$2 ;; esac
            shift ;;
        --recreate) recreate=1 ;;
        --test) with_tests=1 ;;
        --qt-report) only_report=1 ;;
        -h|--help) [ "$mode" = where ] || usage; exit 0 ;;
        *) usage_error "unknown option '$1'" ;;
    esac
    shift
done
dir=$(absolute "$dir")
if [ "$mode" = where ]; then
    [ -n "$only_report" ] || printf '%s\n' "$dir"             # nothing is enabled after a report
    exit 0
fi
venv_python=$dir/bin/python
if [ -n "$only_report" ]; then
    [ -x "$venv_python" ] || { echo "setup_emirpy.sh: no environment in $dir: run the script without --qt-report" >&2
                               exit 1; }
    qt_report
    exit
fi
if [ -n "$wheels" ]; then
    [ -d "$wheels" ] || usage_error "--wheels: no directory $wheels"
    wheels=$(absolute "$wheels")
fi
[ -n "$wheels" ] || NEEDED+=(ssl)                             # pip cannot download without it
needed=$(printf '%s, ' "${NEEDED[@]}")
needed=${needed%, }
[ -r "$requirements" ] || usage_error "requirements.txt is not beside the script: $requirements"

# ---------------------------------------------------------------- results
first_fail=
versions=

check() {                                                     # check PASS|FAIL|SKIP name got expected
    echo "$1 $2 got $3 expected $4"
    if [ "$1" = FAIL ] && [ -z "$first_fail" ]; then
        first_fail="$2 got $3 expected $4"
    fi
}

note() { echo "$*"; }
detail() { sed 's/^/    /'; }                                 # text of another program, indented
last_line() { sed -n '/[^[:space:]]/h; ${g;p;}' "$1"; }

finish() {
    if [ -n "$first_fail" ]; then
        echo "SETUP FAIL: $first_fail"
        exit 1
    fi
    echo "SETUP PASS: emirpy ready in $dir (Python $version$versions)"
}

tmp=$(mktemp -d "${TMPDIR:-/tmp}/emirpy.XXXXXX") || { echo "SETUP FAIL: no temporary directory"; exit 1; }
trap 'rm -rf "${tmp:?}"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
ulimit -c 0 2>/dev/null                                       # Qt aborts when it has no display: no core file

# Settings of the user that would lead pip or the checks away from the environment
[ -z "${PYTHONPATH:-}" ] || note "note: PYTHONPATH is set in your shell: modules found there hide those of emirpy" \
                                 "when EMIRTool is started. It is ignored here."
unset PYTHONPATH PYTHONHOME PYTHONSTARTUP
export PIP_USER=0 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_INPUT=1
if [ -n "$wheels" ]; then
    export PIP_CONFIG_FILE=/dev/null                          # no other source than the wheel directory
    unset PIP_FIND_LINKS PIP_INDEX_URL PIP_EXTRA_INDEX_URL
fi

# ---------------------------------------------------------------- interpreter
# Version, path, missing needed modules, resolved path and missing optional module of an interpreter; arguments: the
# optional module and the needed ones. The path of one inside a virtual environment is that of its base interpreter:
# the environment may be the one that --recreate removes. Also valid for Python 2, so that an old one can be named.
WHO='import os, sys
sys.path[:] = [p for p in sys.path if p]
def missing(names):
    out = []
    for name in names:
        try:
            __import__(name)
        except Exception:
            out.append(name)
    return ", ".join(out)
exe = sys.executable
if sys.prefix != getattr(sys, "base_prefix", sys.prefix):
    base = os.path.join(sys.base_prefix, "bin", "python%d.%d" % sys.version_info[:2])
    exe = base if os.access(base, os.X_OK) else exe
print("%d.%d.%d" % sys.version_info[:3])
print(exe)
print(missing(sys.argv[2:]))
print(os.path.realpath(exe))
print(missing(sys.argv[1:2]))'

ask() {                            # sets version, exe, missing, real, no_optional; false when $1 does not run
    version= exe= missing= real= no_optional=
    "$1" -c "$WHO" "$OPTIONAL" "${NEEDED[@]}" >"$tmp/out" 2>"$tmp/log" </dev/null || return 1
    { read -r version; read -r exe; read -r missing; read -r real; read -r no_optional; } <"$tmp/out"
    [ -n "$version" ] && [ -n "$exe" ]
}

new_enough() {
    local major=${1%%.*} rest=${1#*.}
    [ "$major" -gt 3 ] || { [ "$major" -eq 3 ] && [ "${rest%%.*}" -ge "$MIN_MINOR" ]; }
}

# Sets python, version, missing and tried (why others were passed over); false when none can be used. When one was new
# enough but incomplete, python, version and missing are those of the first such one.
choose_python() {
    local candidates c m path seen=$'\n' first= first_version= first_missing=
    python= tried=
    if [ -n "$python_opt" ]; then
        candidates=("$python_opt")
    else
        candidates=(python3)
        for ((m = NEWEST_MINOR; m >= MIN_MINOR; m--)); do candidates+=("python3.$m"); done
        for c in "${candidates[@]}"; do candidates+=("$SYSTEM_BIN/$c"); done
    fi
    for c in "${candidates[@]}"; do
        if ! path=$(type -P "$c"); then
            [ "${#candidates[@]}" -gt 1 ] || tried="$c not found"
            continue
        fi
        case "$seen" in *$'\n'"$path"$'\n'*) continue ;; esac
        seen=$seen$path$'\n'
        if ! ask "$c"; then
            tried="$tried${tried:+, }$c does not run"
            continue
        fi
        if [ -z "$missing" ] && new_enough "$version"; then
            python=$exe
            return 0
        fi
        case "$seen" in *$'\n'"real $real"$'\n'*) continue ;; esac       # another name of one reported before
        seen="${seen}real $real"$'\n'
        if ! new_enough "$version"; then
            tried="$tried${tried:+, }$c is $version"
        else
            tried="$tried${tried:+, }$c is $version without $missing"
            [ -n "$first" ] || { first=$exe; first_version=$version; first_missing=$missing; }
        fi
    done
    [ -n "$tried" ] || tried="no python3 and no python3.$MIN_MINOR ... python3.$NEWEST_MINOR on PATH or in $SYSTEM_BIN"
    python=$first version=$first_version missing=$first_missing
    return 1
}

modules_passed() {
    check PASS python.modules "$needed" "$needed"
    [ -z "$no_optional" ] || note "note: this Python has no $no_optional. EMIRTool does not need it; plotting" \
                                  "packages such as pyqtgraph would."
}

modules_failed() {                                            # remedy
    check FAIL python.modules "missing: $missing" "$needed"
    note "Usual cause: this Python was compiled without the development files of zlib (zlib) or OpenSSL (ssl)."
    note "Remedy: $1"
    note "Or have Python installed from the system packages, or compiled again with these files present."
    [ "$missing" != ssl ] || note "Or install from downloaded files, which needs no ssl: --wheels DIR."
    note "Nothing was created or changed."
    finish
}

need_python() {
    if ! choose_python; then
        if [ -n "$python" ]; then
            note "interpreter: $python (Python $version)"
            [ -n "$python_opt" ] || note "tried: $tried"
            check PASS python.version "$version" ">= 3.$MIN_MINOR"
            modules_failed "name a complete interpreter with --python EXE."
        fi
        check FAIL python.version "$tried" ">= 3.$MIN_MINOR"
        note "Name a newer interpreter with --python EXE."
        finish
    fi
    [ -z "$tried" ] || note "passed over: $tried"
    note "interpreter: $python (Python $version)"
}

# ---------------------------------------------------------------- environment
if [ -e "$dir" ] && [ ! -f "$dir/pyvenv.cfg" ] && { [ ! -d "$dir" ] || [ -n "$(ls -A "$dir")" ]; }; then
    check FAIL venv.python "$dir is not a Python environment (no pyvenv.cfg)" "an environment, or no such directory"
    note "Nothing was changed. Choose another directory with --dir DIR."
    finish
fi
if [ -f "$dir/pyvenv.cfg" ] && [ -z "$recreate" ]; then
    note "environment: $dir (exists, is updated)"
    if [ -n "$python_opt" ] && ask "$python_opt"; then        # not needed here, so never a failure
        wanted=$version
        if ask "$venv_python" && [ "${version%.*}" != "${wanted%.*}" ]; then
            note "note: the environment keeps its Python $version; --recreate builds it with $python_opt ($wanted)"
        fi
    fi
else
    need_python
    check PASS python.version "$version" ">= 3.$MIN_MINOR"
    modules_passed
    if [ -f "$dir/pyvenv.cfg" ]; then
        note "environment: $dir (is removed and built again)"
        rm -rf "${dir:?}"
    else
        note "environment: $dir (new)"
    fi
    if ! "$python" -I -m venv --prompt emirpy "$dir" >"$tmp/log" 2>&1 </dev/null; then
        [ ! -f "$dir/pyvenv.cfg" ] || rm -rf "${dir:?}"           # half an environment would be updated next time
        check FAIL venv.python "python -m venv failed" "a new environment"
        tail -n 12 "$tmp/log" | detail
        finish
    fi
    created=1
fi
if ! ask "$venv_python"; then
    check FAIL venv.python "$venv_python does not run" "the interpreter of the environment runs"
    tail -n 5 "$tmp/log" | detail
    note "--recreate builds the environment again."
    finish
fi
if [ -z "${created:-}" ]; then
    if new_enough "$version"; then
        check PASS python.version "$version" ">= 3.$MIN_MINOR"
    else
        check FAIL python.version "$version" ">= 3.$MIN_MINOR"
        note "Build the environment again with --recreate --python EXE."
        finish
    fi
    [ -z "$missing" ] || modules_failed "the environment was built on the incomplete interpreter $exe: build it again\
 on a complete one with --recreate --python EXE."
    modules_passed
fi
check PASS venv.python "Python $version" "the interpreter of the environment runs"
# activate holds the absolute path of the time the environment was built
active=$(. "$dir/bin/activate" >/dev/null 2>&1; type -P python)
if [ -n "$active" ] && [ "$(dirname -- "$active")" -ef "$dir/bin" ]; then
    check PASS venv.activate "$active" "the python of the environment"
else
    check FAIL venv.activate "${active:-no python}" "$venv_python"
    note "The environment was moved or copied. --recreate builds it again."
    finish
fi

# ---------------------------------------------------------------- packages
pip() { "$venv_python" -I -m pip "$@" >"$tmp/log" 2>&1 </dev/null; }

source_opts=()
upgrade_pip=1
if [ -n "$wheels" ]; then
    source_opts=(--no-index --find-links "$wheels")
    upgrade_pip=
    for f in "$wheels"/pip-*.whl; do [ ! -f "$f" ] || upgrade_pip=1; done
fi
if [ -n "$upgrade_pip" ]; then
    note "upgrading pip ..."
    pip install --upgrade --retries 1 "${source_opts[@]}" pip ||
        note "note: pip was not upgraded: $(last_line "$tmp/log")"
fi
note "installing the packages of requirements.txt ${wheels:+from $wheels }..."
pip install "${source_opts[@]}" -r "$requirements"
rc=$?
if [ $rc -ne 0 ]; then
    check FAIL pip.install "exit code $rc" "exit code 0"
    tail -n 12 "$tmp/log" | detail
    if [ -n "$wheels" ]; then
        note "$wheels must hold a wheel of every package for Python ${version%.*} and this platform (README)."
    else
        note "Without network access, install from downloaded files: --wheels DIR (README, Offline installation)."
    fi
    finish
fi
check PASS pip.install "exit code 0" "exit code 0"
if pip check; then
    check PASS pip.check "no broken requirement" "no broken requirement"
else
    check FAIL pip.check "$(grep -c . "$tmp/log") line(s)" "no broken requirement"
    tail -n 12 "$tmp/log" | detail
fi

# ---------------------------------------------------------------- checks of the installed packages
# probe import PACKAGE MODULE: imports it and prints the installed version. probe version PACKAGE: prints the version.
# probe qt offscreen|default DIR: starts Qt as the window of the tool in DIR does and prints what was corrected in the
# environment, then the Qt platform. probe qt plugins DIR: starts it in the same way and prints where Qt looks for its
# plugins; fails with one line of explanation when that is not the PyQt5 package.
PROBE='import os, sys
kind, name = sys.argv[1:3]
if kind != "qt":
    import importlib
    from importlib.metadata import version
    if kind == "import":
        importlib.import_module(sys.argv[3])
    print(version(name))
    sys.exit(0)
sys.path.insert(0, sys.argv[3])
from emirtool.gui import qtenv, qtreport
env = qtenv.plan(os.environ)
if name == "plugins":
    text, good = qtreport.own_plugins(env or os.environ)
    print(text.encode("ascii", "backslashreplace").decode())
    if not good:
        got = qtenv.pyqt5_version()
        if qtenv.fault(got):
            sys.exit("PyQt5 %s has this defect: running this script again installs the versions of requirements.txt."
                     % got)
        sys.exit("PyQt5 %s is installed, which does not have the defect of PyQt5 %s: the files of the environment are "
                 "incomplete or another Qt is used. Run this script with --recreate."
                 % (got, ", ".join(sorted(qtenv.FAULTY))))
    sys.exit(0)
print("" if env is None else ", library path corrected")
platform, end, err = qtreport.start_qt(env or os.environ, name)
sys.stderr.write(err)
if end:
    sys.exit(end)
print(platform)'

probe() { PYTHONDONTWRITEBYTECODE=1 "$venv_python" -I -c "$PROBE" "$@" >"$tmp/out" 2>"$tmp/log" </dev/null; }

import_name() {                                               # package name -> module name, empty without a module
    case "$1" in                                              # add a line here where the two differ
        PyQt5-Qt5) ;;                                         # installs the folder PyQt5/Qt5 only
        *) printf '%s\n' "${1//-/_}" ;;
    esac
}

while IFS= read -r line || [ -n "$line" ]; do
    line=${line%%#*}
    line=${line//[[:space:]]/}
    case "$line" in ''|-*) continue ;; esac
    package=${line%%[!A-Za-z0-9._-]*}
    wanted=${line#"$package"}
    wanted=${wanted%%;*}
    case "$wanted" in
        *[*,]*|===*) pin= ;;                                  # a range: pip has compared it
        ==*) pin=${wanted#==} ;;
        *) pin= ;;
    esac
    module=$(import_name "$package")
    if [ -n "$module" ]; then
        name=import.$module expected="importable${wanted:+, $wanted}"
        probe import "$package" "$module"
    else
        name=package.$package expected=${wanted:-installed}
        probe version "$package"
    fi
    if [ $? -ne 0 ]; then
        check FAIL "$name" "$(last_line "$tmp/log")" "$expected"
        continue
    fi
    got=$(last_line "$tmp/out")
    versions="$versions, $package $got"
    if [ -z "$pin" ] || [ "$got" = "$pin" ]; then state=PASS; else state=FAIL; fi
    check $state "$name" "$got" "$expected"
done <"$requirements"
# not in requirements.txt, for the record in the last line only
if probe version PyQt5-sip; then got=$(last_line "$tmp/out"); else got="version not known"; fi
versions="$versions, PyQt5-sip $got"

if probe qt plugins "$here"; then
    check PASS qt.plugins "$(last_line "$tmp/out")" "inside the PyQt5 package"
else
    got=$(last_line "$tmp/out")
    check FAIL qt.plugins "${got:-no answer}" "inside the PyQt5 package"
    last_line "$tmp/log" | detail
fi

qt_check() {                                                  # name offscreen|default [text behind the platform]
    if probe qt "$2" "$here"; then
        check PASS "$1" "$(last_line "$tmp/out")${3:-}$(sed -n 1p "$tmp/out")" "QApplication starts"
    else
        check FAIL "$1" "$(last_line "$tmp/log")$(sed -n 1p "$tmp/out")" "QApplication starts"
        tail -n 8 "$tmp/log" | detail
        [ -n "${reported:-}" ] || qt_report | detail          # it covers both checks
        reported=1
    fi
}

qt_check qt.offscreen offscreen
if [ -z "${DISPLAY:-}" ]; then
    check SKIP qt.display "DISPLAY not set" "QApplication starts"
else
    qt_check qt.display default " on $DISPLAY"
fi

# The tests start Qt in their own process, so they get the corrected environment as well. For them it is the original.
TESTS='import os, sys
sys.path.insert(0, os.getcwd())
from emirtool.gui import qtenv
env = dict(qtenv.plan(os.environ) or os.environ)
env.pop(qtenv.SAVED, None)
os.execve(sys.executable, [sys.executable, "-m", "unittest", "discover", "-s", "tests"], env)'

if [ -n "$with_tests" ]; then
    note "running the unit tests ..."
    if (cd -- "$here" && PYTHONDONTWRITEBYTECODE=1 QT_QPA_PLATFORM=offscreen \
            "$venv_python" -c "$TESTS" unittest) >"$tmp/log" 2>&1 </dev/null; then
        state=PASS
    else
        state=FAIL
    fi
    check $state emirtool.tests "$(grep '^Ran ' "$tmp/log" | tail -n 1), $(last_line "$tmp/log")" "OK"
    [ $state = PASS ] || grep -E '^(FAIL|ERROR): ' "$tmp/log" | detail
fi

finish
if [ "$mode" = executed ]; then
    sh_line="  source $(quoted "$dir/bin/activate")        (bash, zsh)"
    csh_line="  source $(quoted "$dir/bin/activate.csh")    (csh, tcsh)"
    echo "Enable it in your shell:"
    case "${SHELL:-}" in
        *csh) printf '%s\n' "$csh_line" "$sh_line" ;;
        *) printf '%s\n' "$sh_line" "$csh_line" ;;
    esac
    echo "Then start EMIRTool in the work area:"
    echo "  python $(quoted "$here/emir.py")"
fi
exit 0
