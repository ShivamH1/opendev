"""utils/ — path resolution and text tokenization/truncation."""
import os, sys, tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from utils.paths import resolve_path, ensure_parent_directory, is_binary_file
from utils.text import count_tokens, estimate_tokens, truncate_text

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)

tmp = Path(tempfile.mkdtemp(prefix="opendev_utils_"))

# ---- resolve_path ----
rel = resolve_path(tmp, "sub/file.txt")
check("resolve_path joins relative onto base", rel == tmp.resolve() / "sub" / "file.txt")

abs_path = (tmp / "abs.txt")
check("resolve_path returns absolute unchanged (resolved)",
      resolve_path(tmp, str(abs_path)) == abs_path.resolve())

# ---- ensure_parent_directory ----
target = tmp / "a" / "b" / "c.txt"
ensure_parent_directory(target)
check("ensure_parent_directory creates parents", target.parent.is_dir())

# ---- is_binary_file ----
text_file = tmp / "t.txt"
text_file.write_text("hello world\nsecond line\n", encoding="utf-8")
check("text file is not binary", is_binary_file(text_file) is False)

bin_file = tmp / "b.bin"
bin_file.write_bytes(b"abc\x00def")
check("file with NUL byte is binary", is_binary_file(bin_file) is True)

check("missing file is not binary (no crash)", is_binary_file(tmp / "nope") is False)

# ---- count_tokens / estimate_tokens ----
check("count_tokens > 0 for text", count_tokens("hello world") > 0)
check("count_tokens('') == 0", count_tokens("") == 0)
check("estimate_tokens floor is 1", estimate_tokens("") == 1)

# ---- truncate_text ----
long = "\n".join(f"line {i}" for i in range(2000))
short_out = truncate_text(long, max_tokens=50, suffix="\n...[cut]")
check("truncate_text shrinks token count", count_tokens(short_out) <= 60)
check("truncate_text keeps suffix", "[cut]" in short_out)
check("truncate_text no-ops when under budget",
      truncate_text("tiny", max_tokens=1000) == "tiny")

print("\n=== SUMMARY ===")
failed = [l for l, ok in results if not ok]
print(f"{len(results)-len(failed)}/{len(results)} passed")
if failed:
    print("FAILED:", failed)
sys.exit(1 if failed else 0)
