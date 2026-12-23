"""
blockfiles.py -- the hand-edited text files in the block folders of the EM/IR runs (no Qt).

    <root>/<block>/<file>          listed; sub-folders of a block hold run output and are not looked into

    root_of(workdir)               -> the root of a work area
    scan(root)                     -> Scan: the blocks and all their files, each editable or with the reason why not
    read(path)                     -> (text, State); write() with the same text gives the same bytes
    check(path, state)             ChangedError or GoneError when the file is not the one that was read
    write(path, text, state)       atomic; refuses a file that is not the one that was read, unless force is set
    read_only(path)                why write() would refuse the file, '' when it may be written
    name_fault(name)               why a new file cannot have this name, '' when it can
    create(folder, name)           a new, empty file; never replaces anything
    rename(path, name)             another name in the same folder; never replaces anything
    carry(sig, path)               the signature of a file after its rename

No OSError leaves this module: every failure is a FlowError whose text can be shown.
"""
import codecs
import errno
import os
import stat
import unicodedata
from dataclasses import dataclass

from . import core
from .core import FlowError
from .libscan import natural_order

__all__ = ["LIMIT", "LF", "CRLF", "MIXED", "Entry", "Block", "Scan", "State", "ChangedError", "GoneError",
           "NameRefused", "root_of", "scan", "read", "check", "write", "read_only", "name_fault", "create", "rename",
           "carry", "printable"]

FOLDER = "emir_runs"                          # in the work area (engineer's statement, 2026-12-23)
LIMIT = 2 * 1024 * 1024                       # bytes: a larger file is a result, not an input
PROBE = 65536                                 # bytes read of each file during a scan
LF, CRLF, MIXED = "\n", "\r\n", "mixed"
UTF8, UTF8_BOM, LATIN1 = "utf-8", "utf-8-sig", "latin-1"          # names of the codecs
TITLES = {UTF8: "UTF-8", UTF8_BOM: "UTF-8 with BOM", LATIN1: "Latin-1", LF: "LF", CRLF: "CRLF", MIXED: "mixed"}
TOO_LARGE = "larger than %d MiB" % (LIMIT // 1024 ** 2)
BINARY = "binary file"
NAME_BYTES = 255                              # of a file name on every common file system
_NO_NAME = (errno.ENAMETOOLONG, errno.EILSEQ, errno.EINVAL)       # a file system that is stricter than name_fault()
_NO_LINK = (errno.EPERM, errno.EOPNOTSUPP, errno.ENOTSUP, errno.ENOSYS, errno.EMLINK, errno.EXDEV)
_CONTROL = bytes(c for c in range(32) if c not in b"\b\t\n\v\f\r\x1a\x1b")         # not found in a text


class ChangedError(FlowError):
    """The file on disk is not the one that was read. signature: the one it has now, None when it is gone."""

    def __init__(self, text, signature=None):
        super(ChangedError, self).__init__(text)
        self.signature = signature


class GoneError(ChangedError):
    """The file does not exist any more."""


class NameRefused(FlowError):
    """The file cannot have this name; another one may do."""


@dataclass(frozen=True)
class Entry:
    """A file directly in a block folder."""
    name: str
    path: str
    size: int                                 # bytes, 0 when unknown
    why: str = ""                             # why it cannot be edited here; '' for an editable text
    link: str = ""                            # of a symbolic link: the file it leads to


@dataclass(frozen=True)
class Block:
    name: str
    path: str
    files: tuple = ()                         # of Entry, in natural order
    why: str = ""                             # why the folder could not be read

    def editable(self):
        return [f for f in self.files if not f.why]


@dataclass(frozen=True)
class Scan:
    root: str
    blocks: tuple                             # of Block, in natural order


@dataclass(frozen=True)
class State:
    """What write() needs to know about the file that was read."""
    encoding: str                             # UTF8, UTF8_BOM or LATIN1
    newline: str                              # LF, CRLF (the text has LF) or MIXED (the text has them as in the file)
    final_newline: bool                       # the last line is ended; true for an empty file
    signature: tuple                          # core.signature

    def title(self):
        return "%s, %s line endings%s" % (TITLES[self.encoding], TITLES[self.newline],
                                          "" if self.final_newline else ", no line ending at the end")


def printable(name):
    """A file name for display: characters that cannot be shown (undecodable bytes, line breaks) are replaced."""
    return "".join(c if c.isprintable() else "\ufffd" for c in name)


def _why(e):
    return getattr(e, "strerror", "") or str(e)


def _encoding(data, whole=True):
    """The codec of a text; None for a binary file: a NUL byte, or neither UTF-8 nor free of control characters
    (Latin-1 alone would accept any bytes). whole=False: data may end within a character."""
    if b"\0" in data:
        return None
    try:
        codecs.getincrementaldecoder("utf-8")().decode(data, whole)
    except UnicodeDecodeError:
        return LATIN1 if len(data.translate(None, _CONTROL)) == len(data) else None
    return UTF8_BOM if data.startswith(codecs.BOM_UTF8) else UTF8


# ======================================================================== the folders
def root_of(workdir):
    """The folder with the block folders of a work area; None without a work area."""
    return os.path.join(os.path.abspath(workdir), FOLDER) if workdir.strip() else None


def scan(root):
    """The blocks of a folder and their files: O(n log n), one stat and one read of at most 64 KiB per file. Folders
    whose name begins with a dot are no blocks; a link to a folder is one."""
    root = os.path.abspath(root)
    found = []
    try:
        with os.scandir(root) as entries:
            for e in entries:
                try:
                    if not e.name.startswith(".") and e.is_dir():
                        found.append(e.name)
                except OSError:               # a link in a circle or into a closed folder
                    pass
    except FileNotFoundError:
        raise FlowError("the folder %s does not exist" % root)
    except NotADirectoryError:
        raise FlowError("%s is not a folder" % root)
    except OSError as e:
        raise FlowError("the folder %s cannot be read: %s" % (root, _why(e)))
    return Scan(root, tuple(_block(name, os.path.join(root, name)) for name in sorted(found, key=natural_order)))


def _block(name, path):
    try:
        with os.scandir(path) as entries:
            files = [f for f in map(_entry, entries) if f is not None]
    except OSError as e:
        return Block(name, path, why="folder cannot be read: %s" % _why(e))
    return Block(name, path, tuple(sorted(files, key=lambda f: natural_order(f.name))))


def _entry(e):
    """Entry of a directory entry, None for a sub-folder."""
    size, link = 0, ""
    try:
        if e.is_symlink():
            link = os.path.realpath(e.path)
        st = e.stat()
        if stat.S_ISDIR(st.st_mode):
            return None
        if not stat.S_ISREG(st.st_mode):      # opening a pipe would wait for its writer
            return Entry(e.name, e.path, 0, "not a regular file", link)
        size = st.st_size
        why = TOO_LARGE if size > LIMIT else "" if _is_text(e.path) else BINARY
    except FileNotFoundError:
        why = "the link leads to no file" if link else "the file has gone"
    except OSError as err:
        why = "cannot be read: %s" % _why(err)
    return Entry(e.name, e.path, size, why, link)


def _is_text(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        return _encoding(os.read(fd, PROBE), False) is not None
    finally:
        os.close(fd)


# ======================================================================== one file
def read(path):
    """(text, State) of a file. GoneError when it does not exist, FlowError when it is no text or too large."""
    name = printable(path)
    try:
        sig = core.signature(path)            # before the text: a change during the reading is seen later
        if sig is None:
            raise GoneError("%s does not exist" % name)
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise FlowError("%s is not a regular file" % name)
        with open(path, "rb") as fh:
            data = fh.read(LIMIT + 1)
    except OSError as e:
        raise FlowError("%s cannot be read: %s" % (name, _why(e)))
    if len(data) > LIMIT:
        raise FlowError("%s is %s" % (name, TOO_LARGE))
    encoding = _encoding(data)
    if encoding is None:
        raise FlowError("%s is a %s" % (name, BINARY))
    text = data.decode(encoding)
    pairs, feeds, returns = text.count("\r\n"), text.count("\n"), text.count("\r")
    newline = LF if not returns else CRLF if pairs == feeds == returns else MIXED
    if newline == CRLF:
        text = text.replace("\r\n", "\n")
    return text, State(encoding, newline, not text or text.endswith(("\n", "\r")), sig)


def check(path, state):
    """Nothing when the file is still the one that was read."""
    name = printable(path)
    try:
        sig = core.signature(path)
    except OSError as e:
        raise FlowError("%s cannot be looked at: %s" % (name, _why(e)))
    if sig is None:
        raise GoneError("%s was deleted" % name)
    if sig != state.signature:
        raise ChangedError("%s was changed by another program, %s" % (name, core.stamp(sig)), sig)


def read_only(path):
    """The atomic rename would replace a read-only file in a writable folder: write() asks here first."""
    target = os.path.realpath(path)
    if os.path.exists(target) and not os.path.isfile(target):
        return "it is not a regular file"
    if os.path.exists(target) and not os.access(target, os.W_OK):
        return "no write permission for the file"
    folder = os.path.dirname(target)
    if not os.path.isdir(folder):
        return "the folder %s does not exist" % printable(folder)
    return "" if os.access(folder, os.W_OK | os.X_OK) else "no write permission in the folder %s" % printable(
        folder)


def _encode(name, text, state):
    if "\0" in text:
        raise FlowError("%s is not written: line %d holds a NUL character" % (
            name, text.count("\n", 0, text.index("\0")) + 1))
    try:
        data = text.encode(state.encoding)
    except UnicodeEncodeError as e:
        raise FlowError("%s is not written: the character %s (U+%04X) in line %d does not exist in %s, the encoding of "
                        "the file" % (name, printable(text[e.start]), ord(text[e.start]),
                                      text.count("\n", 0, e.start) + 1, TITLES[state.encoding]))
    return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n") if state.newline == CRLF else data


def write(path, text, state, force=False):
    """Replace the file in one step and return its new State. Encoding, line endings and permission bits stay; through
    a link the file behind it is written. force: also when the file was changed or deleted since it was read. After a
    FlowError the file is what it was."""
    name = printable(path)
    data = _encode(name, text, state)
    if not force:
        check(path, state)
    why = read_only(path)
    if why:
        raise FlowError("%s is not written: %s" % (name, why))
    try:
        core.atomic_write_bytes(os.path.realpath(path), data, make_dir=False)
        sig = core.signature(path)
    except OSError as e:
        raise FlowError("%s is not written: %s" % (name, _why(e)))
    return State(state.encoding, state.newline, not text or text.endswith(("\n", "\r")), sig)


# ======================================================================== new files and new names
def name_fault(name):
    """Why a file cannot have this name, '' when it can: one path component that every tool can be given."""
    if not name:
        return "the name is empty"
    if name in (".", ".."):
        return "%s stands for a folder" % name
    if "/" in name:
        return "the name holds a /: it is a name, not a path"
    if any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in name):
        return "the name holds a control character or a line break"
    if name != name.strip():
        return "the name begins or ends with a blank"
    try:
        n = len(os.fsencode(name))
    except UnicodeEncodeError as e:
        return "the character %s cannot be part of a file name here" % ascii(name[e.start])
    return "the name has %d bytes, at most %d are possible" % (n, NAME_BYTES) if n > NAME_BYTES else ""


def _there(path):
    """What is at a path, in words; '' for nothing. A link is not followed."""
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return ""
    if stat.S_ISLNK(mode):
        return "a link" if os.path.exists(path) else "a link that leads nowhere"
    return "a folder" if stat.S_ISDIR(mode) else "a file" if stat.S_ISREG(mode) else "a special file"


def _taken(path):
    there = _there(path)                      # '' when it has gone since
    return NameRefused("the name %s is taken%s" % (printable(os.path.basename(path)), there and " by " + there))


def _new_path(folder, name):
    why = name_fault(name)
    if why:
        raise NameRefused(why)
    if not os.path.isdir(folder):
        raise FlowError("the folder %s does not exist" % printable(folder))
    return os.path.join(folder, name)


def _failed(name, what, e):
    """The error of a file system as a FlowError; NameRefused when another name may do."""
    if e.errno in _NO_NAME:
        return NameRefused("the file system does not take this name: %s" % _why(e))
    return FlowError("%s is not %s: %s" % (printable(name), what, _why(e)))


def create(folder, name):
    """Path of a new, empty file, with the permissions the umask gives. NameRefused for a name that is not possible or
    that exists already, also as a folder or a link that leads nowhere; the file system decides that, in one step."""
    path = _new_path(folder, name)
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
    except FileExistsError:
        raise _taken(path)
    except OSError as e:
        raise _failed(name, "created", e)
    return path


def rename(path, name):
    """Give a file another name in its folder; returns the new path. A link is renamed, not the file it leads to.
    NameRefused as for create(); after every error the file has its old name.

    os.rename replaces a file that has the new name, and a look before it can be too early. So the new name is made
    first, by a call that fails when the name exists, and then the old one is removed:
        file    a hard link. Where the file system has none: an empty file that reserves the name, then os.rename over
                it
        link    a new link that leads to the same place
    For a moment both names are there. A new name that is the same directory entry (letter case only, on a file system
    that does not tell the two apart) needs os.rename, which has nothing to replace then.
    What remains possible, each only in the moment between two calls: another program saves the file under its old name
    right before that name is removed, and this version is lost; without hard links, a file moved over the reserved name
    is replaced. When the program is killed there, both names stay, and no content is lost."""
    folder, old = os.path.split(path)
    if name == old:
        raise NameRefused("this is the present name")
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        raise GoneError("%s does not exist" % printable(path))
    except OSError as e:
        raise _failed(old, "renamed", e)
    if not (stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):
        raise FlowError("%s is not a regular file" % printable(old))
    new = _new_path(folder, name)
    try:
        if _spelling(name) == _spelling(old) and _same_entry(folder, name, st):
            os.rename(path, new)
            return new
        _add_name(path, new, st)
    except FileExistsError:
        raise _taken(new)
    except OSError as e:
        raise _failed(old, "renamed", e)
    return new


def _spelling(name):
    """Equal for two names that a file system may take for one: letter case and composed letters."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", name).casefold())


def _same_entry(folder, name, st):
    """The name leads to the file of st, and no entry of the folder is spelled like it."""
    try:
        there = os.lstat(os.path.join(folder, name))
    except FileNotFoundError:
        return False
    return os.path.samestat(there, st) and name not in os.listdir(folder)


def _add_name(path, new, st):
    """The new name, which must not exist, then the end of the old one. OSError: the old one is still there."""
    if stat.S_ISLNK(st.st_mode):
        os.symlink(os.readlink(path), new)
    else:
        try:
            os.link(path, new)
        except OSError as e:
            if e.errno not in _NO_LINK:
                raise
            os.close(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            try:
                os.rename(path, new)
            except OSError:
                os.unlink(new)
                raise
            return
    try:
        if not os.path.samestat(os.lstat(path), st):
            raise OSError(errno.EBUSY, "another program has just written it")
        os.unlink(path)
    except OSError as e:
        try:
            os.unlink(new)
        except OSError:                       # a folder in which only the owner of a file may remove it
            raise FlowError("%s has the second name %s now, and neither can be removed: %s" % (
                printable(os.path.basename(path)), printable(os.path.basename(new)), _why(e)))
        raise


def carry(sig, path):
    """The signature of a file that was renamed to path. A rename changes the change time only: when the rest is as in
    sig, the text is still the one that was read. Otherwise sig stays, and check() reports the change."""
    try:
        now = core.signature(path)
    except OSError:
        return sig
    return now if sig and now and now[:3] == sig[:3] else sig
