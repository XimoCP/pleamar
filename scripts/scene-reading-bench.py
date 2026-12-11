#!/usr/bin/env python3
"""Measure what reading a scene costs, against scenes of known size.

Issue #189: a whole desktop shell (Vitreus) reports 63 795 properties and 154 204 instructions and takes 2.4 s to
read, while a scene with exactly those counts and nothing else in it takes about a quarter of that. So the size is
not the whole story, and this makes the comparison repeatable: it generates scenes that report a given number of
properties and instructions, with one kind of content each, and times `pleamar --check` on them.

    ./scripts/scene-reading-bench.py --pleamar target/release/pleamar
    ./scripts/scene-reading-bench.py --pleamar target/release/pleamar --scene ~/.config/pleamar/shells/vitreus/vitreus.plm

Notes, so the numbers mean what they look like:

- `--check` reads the scene and throws it away: it is the same four passes a start does, without a card or a
  surface, so it measures reading and nothing else.
- One run tells nothing: this prints three and the median. A machine with a session on it moves by a few percent.
- The scenes are written to --work (a temporary folder by default), never to the repository.
- For where the time goes inside pass 2, the branch this came with times every statement:

      PLEAMAR_PROFILE=1 ./target/release/pleamar --check SCENE

  which prints, per construct (`path`, `line`, `box`, `body`, `let`…), how many times it was read, what each cost
  and the total. The timer is in `src/language/compiler.rs`, in the branch's first commit, and it is not meant to
  stay: it costs an `Instant` pair per statement.

Measured on an AMD Ryzen 7 5800X3D, pleamar 0.8.13, two monitors, one run each unless said otherwise:

    vitreus.plm (63 795 / 154 204)      2 591 / 2 593 / 2 608 ms
    boxes       (63 795 / 154 204)        674 / 682 / 683 ms
    expressions (63 796 / 154 204)      1 206 / 1 209 / 1 209 ms
    texts       (63 796 / 154 204)        ~674 ms
    groups      (63 796 / 159 000)        ~618 ms
"""

import argparse
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# The shell the issue comes from: 63 795 properties and 154 204 drawing instructions.
PROPS = 63_795
INSTR = 154_204

VARIANTS = ("boxes", "expressions", "texts", "groups")

# 3 000 groups, as a shell's panels are: enough to see whether grouping alone costs.
GROUPS = 3_000


def header(name: str, props: int, instr: int) -> list[str]:
    return [
        "language 0.1",
        f"scene Bench{name.capitalize()} {{",
        "    surface { size: 1200, 800 }",
        "    prop a = 0",
        "    prop b = 0",
    ]


def footer(props: int) -> list[str]:
    # Whatever the variant, the size asked for: properties cost too, and one of their own is not free.
    # (`a` and `b` are two of them, declared above.)
    return [f"    prop p{k} = 0" for k in range(props)] + ["}", ""]


def scene(variant: str, props: int, instr: int) -> str:
    lines = header(variant, props, instr)
    if variant == "boxes":
        # A box with literal numbers: the cheapest thing the language draws.
        lines += [f"    box {{ at: {i % 1200}, {i % 800}; size: 2, 2; color: #101010 }}" for i in range(instr)]
    elif variant == "expressions":
        # The same, with the sums and the reads a shell writes in `at`, `size` and `opacity`.
        lines += [
            f"    box {{ at: {i % 1200} + a * 3 - (b / 2), {i % 800}; size: 2 + a, 1 + b * 2; color: #101010; opacity: 50% + a * 10% }}"
            for i in range(instr)
        ]
    elif variant == "texts":
        # Text is measured while reading (the workshop's fonts are not: `--check` lays nothing out).
        lines += [
            f'    text "line {i}" {{ at: {i % 1200}, {i % 800}; size: 12 + a; color: #ffffff; family: "Space Grotesk" }}'
            for i in range(instr)
        ]
    elif variant == "groups":
        # Groups with an opacity, as a bar's panels are: the instruction count ends up a little over the asked one.
        per = max(1, instr // GROUPS)
        for g in range(GROUPS):
            lines.append("    group {")
            lines.append("        opacity: a")
            lines += [f"        box {{ at: {i}, {g % 800}; size: 2, 2; color: #101010 }}" for i in range(per)]
            lines.append("    }")
    else:
        raise SystemExit(f"unknown variant {variant}")
    return "\n".join(lines + footer(props - 2))


def counts_of(pleamar: Path, path: Path) -> str:
    """The counts `check` reports, so a scene that does not match what was asked is seen at once."""
    out = run(pleamar, path).stdout
    for line in out.splitlines():
        if "properties," in line:
            return line.split("ok · ", 1)[-1].strip()
    return "(check did not say)"


def run(pleamar: Path, path: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(pleamar), "--check", str(path)],
        capture_output=True, text=True, encoding="utf-8", timeout=600,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pleamar", type=Path, default=Path("target/release/pleamar"),
                        help="the binary to measure (default: target/release/pleamar)")
    parser.add_argument("--scene", type=Path, action="append", default=[],
                        help="a real scene to measure too (can be said more than once)")
    parser.add_argument("--props", type=int, default=PROPS, help=f"properties to generate (default: {PROPS})")
    parser.add_argument("--instructions", type=int, default=INSTR, help=f"instructions to generate (default: {INSTR})")
    parser.add_argument("--runs", type=int, default=3, help="how many times each scene is read (default: 3)")
    parser.add_argument("--work", type=Path, default=None, help="where the scenes go (default: a temporary folder)")
    parser.add_argument("--only", choices=VARIANTS, action="append", help="only these variants")
    args = parser.parse_args()

    if not args.pleamar.exists():
        print(f"{args.pleamar}: there is no such binary; build it first (cargo build --release)")
        return 2

    work = args.work or Path(tempfile.mkdtemp(prefix="pleamar-bench-"))
    work.mkdir(parents=True, exist_ok=True)

    said = []
    for variant in args.only or VARIANTS:
        path = work / f"{variant}.plm"
        path.write_text(scene(variant, args.props, args.instructions), encoding="utf-8")
        said.append((variant, path))

    rows = []
    for name, path in said + [("real", p) for p in args.scene]:
        if not path.exists():
            print(f"{path}: there is no such scene", file=sys.stderr)
            continue
        counts = "" if name == "real" else counts_of(args.pleamar, path)
        times = []
        for _ in range(args.runs):
            start = time.perf_counter()
            done = run(args.pleamar, path)
            times.append((time.perf_counter() - start) * 1000)
            if done.returncode != 0:
                print(f"{path}: check failed:\n{done.stderr.strip()[:400]}", file=sys.stderr)
                break
        if len(times) != args.runs:
            continue
        rows.append((name, path, counts, times))

    print(f"\npleamar: {args.pleamar.resolve()}")
    print(f"scenes:  {work}\n")
    print("| scene | what check reports | runs (ms) | median |")
    print("|---|---|---|---|")
    for name, path, counts, times in rows:
        shown = " / ".join(f"{t:.0f}" for t in times)
        print(f"| `{path.name}` | {counts or '(as it is)'} | {shown} | **{statistics.median(times):.0f} ms** |")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
