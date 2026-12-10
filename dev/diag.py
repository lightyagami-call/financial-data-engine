"""Diagnostic — repr + len + chars. Bug mystery 10 sec mein solve."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def diag(label, value):
    """Use BEFORE any patch when behavior is mysterious."""
    print(f"\n=== {label} ===")
    print(f"repr : {repr(value)}")
    print(f"len  : {len(value)}")
    print(f"type : {type(value).__name__}")
    if isinstance(value, str):
        print(f"ascii: {value.isascii()}")
        bad = [(i, repr(c), f"U+{ord(c):04X}") for i, c in enumerate(value)
               if ord(c) > 126 or ord(c) < 32]
        print(f"non-printable: {bad if bad else 'none'}")


def diag_compare(label_a, a, label_b, b):
    """Compare two strings char-by-char. Finds exact mismatch position."""
    print(f"\n=== {label_a} vs {label_b} ===")
    print(f"A: {repr(a)}  len={len(a)}")
    print(f"B: {repr(b)}  len={len(b)}")
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            print(f"FIRST DIFF at pos {i}: A={repr(a[i])}(U+{ord(a[i]):04X}) vs B={repr(b[i])}(U+{ord(b[i]):04X})")
            return
    if len(a) != len(b):
        print(f"LENGTH DIFF: A={len(a)} B={len(b)}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        diag("input", sys.argv[1])
    else:
        print("Usage: python dev/diag.py 'string to inspect'")
