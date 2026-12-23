"""Synthetic text waveform files in the layout EMIRTool expects, and a slow straightforward reader and calculator to
compare with. The layout is a model: it is not confirmed for the real tool (see emirtool/wavefile.py)."""
import math

HEAD = (";! output_format 5.3\n.time_resolution %s\n.voltage_resolution %s\n.current_resolution %s\n")


def text(signals, changes, time="0.001", voltage="0.000001", current="0.000001"):
    """signals: [(name, index, kind)]; changes: [(time, [(index, value)])], integers in units of the resolutions."""
    lines = [".index %s %d %s\n" % s for s in signals]
    for t, entries in changes:
        lines.append("%s\n" % t)
        lines += ["%s %s\n" % e for e in entries]
    return HEAD % (time, voltage, current) + "".join(lines)


PEAKS = ((0.24, 96000), (0.68, 138000))                   # share of the transient, current in uA


def current(share, stop):
    """Supply current in uA at a share of a transient of `stop` ns: a small spike every 50 ns, and two peaks, triangles
    of 60 ns on each side."""
    t = share * stop
    ripple = 11000 * max(0.0, 1 - abs(t % 50 - 25) / 5.0)
    return 2000 + ripple + sum(level * max(0.0, 1 - abs(t - at * stop) / 60.0) for at, level in PEAKS)


def supply_run(stop=2500, step=5, supplies=(("vss", 0.0), ("vdd", 0.9)), nodes=("xi0.vdd",), extra=(), volt=1.0):
    """A transient of `stop` ns with a time unit of 1 ns: per supply (net, voltage) the node v(<net>) and the source
    current i(v<net>), at 0 V smaller by a tenth; isub(<node>) of the nodes; v(clk). extra: names of more nodes, which
    stay 0. volt: V per unit of the values."""
    names = [("v(%s)" % net, "v") for net, _ in supplies] + [("i(v%s)" % net, "i") for net, _ in supplies] + [
        ("isub(%s)" % n, "i") for n in nodes] + [("v(clk)", "v")] + [(n, "v") for n in extra]
    signals = [(name, k, kind) for k, (name, kind) in enumerate(names, 1)]
    index = dict((name, k) for name, k, _ in signals)
    changes, before = [], {}
    for t in range(0, stop + 1, step):
        amps = int(round(current(t / float(stop), stop)))
        now = dict((index["v(%s)" % net], int(round(v * 1e6 / volt))) for net, v in supplies)
        now.update((index["i(v%s)" % net], -amps if v else amps * 9 // 10) for net, v in supplies)
        now.update((index["isub(%s)" % n], amps) for n in nodes)
        now[index["v(clk)"]] = 900000 if t % 50 >= 25 else 0
        now.update((index[n], 0) for n in extra)
        changes.append((t * 1000, [(k, v) for k, v in sorted(now.items()) if before.get(k) != v]))
        before = now
    return text(signals, changes)


def parse(data):
    """{index: [(time, value)]} in units of the file, with the value kept up to the last time; line by line."""
    scale, kind, out, now = {}, {}, {}, None
    for line in data.split("\n"):
        w = line.split()
        if not w or w[0].startswith(";"):
            continue
        if w[0] == ".index":
            kind[int(w[2])] = w[3]
            out[int(w[2])] = []
        elif w[0].startswith("."):
            scale[w[0][1:2]] = float(w[1])                # t, v or c
        elif len(w) == 1:
            now = float(w[0]) * scale["t"]
        else:
            k = int(w[0])
            out[k].append((now, float(w[1]) * scale["v" if kind[k] == "v" else "c"]))
    for points in out.values():
        if points and points[-1][0] < now:
            points.append((now, points[-1][1]))
    return out


def value(points, x):
    for (t1, a), (t2, b) in zip(points, points[1:]):
        if t1 <= x <= t2:
            return a + (b - a) * (x - t1) / (t2 - t1)
    return points[0][1] if points and points[0][0] == x else None


def stats(points, a, b):
    """(min, max, average, RMS) between two times, line by line."""
    inside = [(a, value(points, a))] + [p for p in points if a < p[0] < b] + [(b, value(points, b))]
    low, high = min(v for _, v in inside), max(v for _, v in inside)
    if a == b:
        return low, high, low, abs(low)
    area = sum((t2 - t1) * (x + y) / 2 for (t1, x), (t2, y) in zip(inside, inside[1:]))
    square = sum((t2 - t1) * (x * x + x * y + y * y) / 3 for (t1, x), (t2, y) in zip(inside, inside[1:]))
    return low, high, area / (b - a), math.sqrt(square / (b - a))
