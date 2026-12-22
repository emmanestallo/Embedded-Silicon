"""Stub interpreter for test_setup_emirpy.py: no environment is built and no package is installed.

Started as `fake_python.py EXE ARGS...` by the small scripts write_exe() creates (EXE: path of that script). It plays
the calls setup_emirpy.sh makes: the question for version, path and missing modules (-c CODE OPTIONAL NEEDED ...),
-m venv, -m pip, the import probe (-c CODE import NAME ...) and -m unittest. The code of the Qt probe (-c CODE qt NAME
DIR) and of the start of the tests (-c CODE unittest) is executed, with a PyQt5 that holds directories only; the probe
starts Qt with -c CODE. Every call is appended to $FAKE_PYTHON_TRACE as a JSON line [EXE, ARG, ...], CODE replaced by
"CODE"; the start of Qt and of the tests have their Qt variables as a last item.

$FAKE_PYTHON holds a JSON object:
    version    {file name of an interpreter: version}, default 3.9.6; an environment keeps the version that built it
    lacks      {file name of an interpreter: [standard modules it cannot import]}; an environment keeps them as well
    fail       {call: text}: the call prints the text to stderr and ends with 1. Calls: run (every call), venv,
               upgrade, install, check, import NAME, qt offscreen, qt default, unittest
    plugins    text a failing start of Qt adds to stderr when QT_DEBUG_PLUGINS is set
"""
import json
import os
import shlex
import sys

ACTIVATE = """deactivate () {
    PATH="$_OLD_VIRTUAL_PATH"; export PATH; unset _OLD_VIRTUAL_PATH VIRTUAL_ENV; unset -f deactivate
}
_OLD_VIRTUAL_PATH="$PATH"
VIRTUAL_ENV=%s
export VIRTUAL_ENV
PATH="$VIRTUAL_ENV/bin:$PATH"
export PATH
"""


QT_VARIABLES = ("LD_LIBRARY_PATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "QT_QPA_PLATFORM",
                "QT_DEBUG_PLUGINS", "EMIRTOOL_SAVED_ENV")


def write_exe(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write('#!/bin/sh\nexec %s %s "$0" "$@"\n' % (shlex.quote(sys.executable),
                                                        shlex.quote(os.path.abspath(__file__))))
    os.chmod(path, 0o755)


def main(exe, args):
    conf = json.loads(os.environ.get("FAKE_PYTHON") or "{}")
    code = args.index("-c") + 1 if "-c" in args else None
    record = [exe] + ["CODE" if i == code else a for i, a in enumerate(args)]
    args = [a for a in args if a != "-I"]
    if args[:2] == ["-m", "unittest"] or len(args) == 2 and args[0] == "-c":
        record.append(dict((n, os.environ[n]) for n in QT_VARIABLES if n in os.environ))
    with open(os.environ["FAKE_PYTHON_TRACE"], "a") as fh:
        fh.write(json.dumps(record) + "\n")
    env = os.path.dirname(os.path.dirname(exe))
    cfg = os.path.join(env, "pyvenv.cfg")
    if os.path.exists(cfg):
        with open(cfg) as fh:
            version, lacks = [line.partition(" = ")[2].strip() for line in fh.read().splitlines()]
        lacks = lacks.split()
    else:
        version = conf.get("version", {}).get(os.path.basename(exe), "3.9.6")
        lacks = conf.get("lacks", {}).get(os.path.basename(exe), [])

    def play(call, out=""):
        for name in ("run", call):
            if name in conf.get("fail", {}):
                sys.stderr.write(conf["fail"][name] + "\n")
                return 1
        print(out)
        return 0
    if args[0] == "-c" and args[2:3] in (["qt"], ["unittest"]):
        sys.executable, sys.argv = exe, ["-c"] + args[2:]
        sys.path[:] = [os.path.join(env, "site")] + [p for p in sys.path if not p.endswith("-packages")]
        exec(compile(args[1], "<probe>", "exec"), {"__name__": "__main__"})
        return 0
    if args[0] == "-c" and len(args) == 2:
        name = "offscreen" if os.environ.get("QT_QPA_PLATFORM") == "offscreen" else "default"
        rc = play("qt " + name, "stub_" + name)
        if rc and os.environ.get("QT_DEBUG_PLUGINS"):
            sys.stderr.write(conf.get("plugins", ""))
        return rc
    if args[0] == "-c" and args[2:3] != ["import"]:
        optional, needed = (", ".join(m for m in names if m in lacks) for names in (args[2:3], args[3:]))
        return play("version", "\n".join([version, exe, needed, os.path.realpath(exe), optional]))
    if args[0] == "-c":
        return play(" ".join(args[2:4]), "1.2.3")
    if args[:2] == ["-m", "venv"]:
        env = args[-1]
        write_exe(os.path.join(env, "bin", "python"))
        os.makedirs(os.path.join(env, "site", "PyQt5", "Qt5", "lib"), exist_ok=True)
        open(os.path.join(env, "site", "PyQt5", "__init__.py"), "w").close()
        with open(os.path.join(env, "pyvenv.cfg"), "w") as fh:
            fh.write("version = %s\nlacks = %s\n" % (version, " ".join(lacks)))
        for name in ("activate", "activate.csh"):
            with open(os.path.join(env, "bin", name), "w") as fh:
                fh.write(ACTIVATE % shlex.quote(env))
        return play("venv")
    if args[:3] == ["-m", "pip", "install"]:
        return play("upgrade" if "--upgrade" in args else "install")
    if args[:3] == ["-m", "pip", "check"]:
        return play("check")
    if args[:2] == ["-m", "unittest"]:
        sys.stderr.write("Ran 5 tests in 0.1s\n\n")
        rc = play("unittest")
        if not rc:
            sys.stderr.write("OK\n")
        return rc
    sys.stderr.write("fake_python.py: unknown call %r\n" % args)
    return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
