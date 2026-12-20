"""Convert Kaggle LFW pairs.csv (comma-separated, LFW-native layout)
back into the official tab-separated pairs.txt that load_lfw_pairs expects.

Recognised input layouts in archive/pairs.csv:
    name,imagenum1,imagenum2                 -> CSV header row (skip)
    10,300                                   -> fold header (passthrough, if present)
    Abel_Pacheco,1,4,                        -> same-person  (name, idx1, idx2, trailing comma)
    Abel_Pacheco,1,Abel_Pacheco,4            -> diff-person  (name1, idx1, name2, idx2)

If the source has no fold header, we synthesise the standard LFW one:
`10\t300` = 10 folds, 300 matched pairs per fold (plus 300 mismatched each).
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path


def convert(src: Path, dst: Path) -> int:
    out_lines: list[str] = []
    same = diff = 0
    fold_header_seen = False

    with src.open(newline="", encoding="utf-8") as f:
        for lineno, row in enumerate(csv.reader(f), start=1):
            # strip trailing empty fields (the ",," artifacts)
            while row and row[-1].strip() == "":
                row.pop()
            if not row:
                continue  # blank separator lines — safe to drop

            first = row[0].strip()

            # header row: name,imagenum1,imagenum2  (or filename,...)
            if lineno == 1 and first.lower() in ("name", "filename", "person", "identity"):
                continue

            # fold header: "10,300" (two integers)
            if len(row) == 2 and all(x.strip().lstrip("-").isdigit() for x in row):
                fold_header_seen = True
                out_lines.append(f"{row[0].strip()}\t{row[1].strip()}")
                continue

            # same-person: name, idx1, idx2
            if len(row) == 3:
                name, i1, i2 = (x.strip() for x in row)
                if not i1.isdigit() or not i2.isdigit():
                    raise ValueError(f"line {lineno}: unexpected 3-field row {row!r}")
                out_lines.append(f"{name}\t{i1}\t{i2}")
                same += 1
            # diff-person: name1, idx1, name2, idx2
            elif len(row) == 4:
                n1, i1, n2, i2 = (x.strip() for x in row)
                if not i1.isdigit() or not i2.isdigit():
                    raise ValueError(f"line {lineno}: unexpected 4-field row {row!r}")
                out_lines.append(f"{n1}\t{i1}\t{n2}\t{i2}")
                diff += 1
            else:
                raise ValueError(f"line {lineno}: cannot classify row {row!r}")

    # synthesise standard LFW fold header if source didn't have one
    if not fold_header_seen:
        total = same + diff
        n_folds = 10
        if total % n_folds != 0:
            raise ValueError(
                f"total pairs={total} is not divisible by 10 folds; "
                f"cannot infer per-fold matched-pair count"
            )
        matched_per_fold = same // n_folds
        out_lines.insert(0, f"{n_folds}\t{matched_per_fold}")

    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return len(out_lines)


if __name__ == "__main__":
    src = Path(sys.argv[1] if len(sys.argv) > 1
               else "data/datasets/lfw/archive/pairs.csv")
    dst = Path(sys.argv[2] if len(sys.argv) > 2
               else "data/datasets/lfw/pairs.txt")
    n = convert(src, dst)
    print(f"wrote {n} lines -> {dst}")