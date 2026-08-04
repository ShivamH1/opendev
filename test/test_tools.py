"""tools/builtin — exercise each built-in tool's execute() against a temp dir."""
import os, sys, asyncio, tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.chdir(REPO)

from config.config import Config
from tools.base import ToolInvocation
from tools.builtin.read_file import ReadFileTool
from tools.builtin.write_file import WriteFileTool
from tools.builtin.edit_file import EditTool
from tools.builtin.list_dir import ListDirTool
from tools.builtin.glob import GlobTool
from tools.builtin.grep import GrepTool
from tools.builtin.todo import TodosTool
import tools.builtin.memory as memory_mod
from tools.builtin.memory import MemoryTool

results = []
def check(label, cond):
    results.append((label, bool(cond)))
    print(("PASS" if cond else "FAIL"), "-", label)

tmp = Path(tempfile.mkdtemp(prefix="opendev_tools_"))
cfg = Config(cwd=tmp)

def inv(**params):
    return ToolInvocation(params=params, cwd=tmp)


async def main():
    # ---- write_file ----
    wf = WriteFileTool(cfg)
    r = await wf.execute(inv(path="hello.py", content="print('hi')\n"))
    check("write_file creates file", r.success and (tmp / "hello.py").read_text() == "print('hi')\n")
    check("write_file reports created", "Created" in r.output)

    # ---- write_file.WriteFileTool.get_confirmation (diff preview, no write) ----
    conf = await wf.get_confirmation(inv(path="hello.py", content="print('bye')\n"))
    check("get_confirmation shows diff for overwrite",
          conf is not None and conf.diff is not None
          and conf.diff.old_content == "print('hi')\n"
          and conf.diff.new_content == "print('bye')\n"
          and conf.diff.is_new_file is False)
    check("get_confirmation overwrite preview does not touch the file",
          (tmp / "hello.py").read_text() == "print('hi')\n")

    conf = await wf.get_confirmation(inv(path="brand_new_wf.py", content="x = 1\n"))
    check("get_confirmation shows new-file diff",
          conf is not None and conf.diff is not None
          and conf.diff.old_content == "" and conf.diff.is_new_file is True)
    check("get_confirmation new-file preview does not create the file",
          not (tmp / "brand_new_wf.py").exists())

    latin1_wf_path = tmp / "latin1_write.txt"
    latin1_wf_path.write_bytes("café\n".encode("latin-1"))  # invalid UTF-8 bytes
    conf = await wf.get_confirmation(inv(path="latin1_write.txt", content="CAFE\n"))
    check("write_file get_confirmation previews a latin-1 file via fallback",
          conf is not None and conf.diff is not None and conf.diff.new_content == "CAFE\n")

    # ---- read_file ----
    rf = ReadFileTool(cfg)
    r = await rf.execute(inv(path="hello.py"))
    check("read_file returns content with line numbers", r.success and "print('hi')" in r.output and "1|" in r.output)
    r = await rf.execute(inv(path="missing.py"))
    check("read_file missing -> error", r.success is False and "not found" in r.error.lower())

    # ---- edit: create via empty old_string ----
    ed = EditTool(cfg)
    r = await ed.execute(inv(path="note.txt", old_string="", new_string="alpha\nbeta\n"))
    check("edit creates new file", r.success and (tmp / "note.txt").read_text() == "alpha\nbeta\n")
    # ---- edit: unique replace ----
    r = await ed.execute(inv(path="note.txt", old_string="alpha", new_string="ALPHA"))
    check("edit replaces unique string", r.success and (tmp / "note.txt").read_text() == "ALPHA\nbeta\n")
    # ---- edit: no match ----
    r = await ed.execute(inv(path="note.txt", old_string="zzz", new_string="x"))
    check("edit no-match -> error", r.success is False and "not found" in r.error.lower())

    # ---- edit_file.compute_edit (pure function, no I/O) ----
    from tools.builtin.edit_file import compute_edit, EditError

    result = compute_edit("alpha\nbeta\n", "alpha", "ALPHA", False)
    check("compute_edit replaces unique string", result == ("ALPHA\nbeta\n", 1))

    result = compute_edit("a b b\n", "b", "B", True)
    check("compute_edit replace_all replaces every occurrence", result == ("a B B\n", 2))

    result = compute_edit("same\n", "same\n", "same\n", False)
    check("compute_edit identical strings -> EditError",
          isinstance(result, EditError) and "identical" in result.message)

    result = compute_edit("hello\n", "zzz", "x", False)
    check("compute_edit no match -> EditError",
          isinstance(result, EditError) and "not found" in result.message.lower())

    result = compute_edit("b b\n", "b", "B", False)
    check("compute_edit ambiguous match -> EditError",
          isinstance(result, EditError) and "matches 2 times" in result.message)

    # ---- edit_file.EditTool.get_confirmation (diff preview, no write) ----
    before = (tmp / "note.txt").read_text()  # "ALPHA\nbeta\n" from the edit test above

    conf = await ed.get_confirmation(inv(path="note.txt", old_string="ALPHA", new_string="OMEGA"))
    check("get_confirmation returns a diff for an in-scope edit",
          conf is not None and conf.diff is not None
          and conf.diff.new_content == "OMEGA\nbeta\n")
    check("get_confirmation does not write the file",
          (tmp / "note.txt").read_text() == before)

    conf = await ed.get_confirmation(inv(path="brand_new.txt", old_string="", new_string="hi\n"))
    check("get_confirmation shows a new-file diff for edit-as-create",
          conf is not None and conf.diff is not None
          and conf.diff.is_new_file and conf.diff.old_content == "")
    check("get_confirmation new-file preview does not create the file",
          not (tmp / "brand_new.txt").exists())

    conf = await ed.get_confirmation(inv(path="note.txt", old_string="", new_string="x"))
    check("get_confirmation: old_string='' on existing file -> no diff",
          conf is not None and conf.diff is None)

    conf = await ed.get_confirmation(inv(path="does_not_exist.txt", old_string="a", new_string="b"))
    check("get_confirmation: missing path -> no diff",
          conf is not None and conf.diff is None)

    conf = await ed.get_confirmation(inv(path="note.txt", old_string="zzz_no_match", new_string="x"))
    check("get_confirmation: no-match -> no diff", conf is not None and conf.diff is None)

    latin1_path = tmp / "latin1_edit.txt"
    latin1_path.write_bytes("café\n".encode("latin-1"))  # invalid UTF-8 bytes
    conf = await ed.get_confirmation(inv(path="latin1_edit.txt", old_string="caf", new_string="CAF"))
    check("get_confirmation previews a latin-1 file via fallback",
          conf is not None and conf.diff is not None and "CAF" in conf.diff.new_content)

    # ---- list_dir ----
    (tmp / "subdir").mkdir(exist_ok=True)
    ld = ListDirTool(cfg)
    r = await ld.execute(inv(path="."))
    check("list_dir lists entries", r.success and "hello.py" in r.output)
    check("list_dir marks directories with /", "subdir/" in r.output)

    # ---- glob ----
    gl = GlobTool(cfg)
    r = await gl.execute(inv(pattern="*.py"))
    check("glob finds .py files", r.success and "hello.py" in r.output)
    r = await gl.execute(inv(pattern="*.nomatch"))
    check("glob no match -> message", r.success and "No files match" in r.output)

    # ---- grep ----
    gp = GrepTool(cfg)
    r = await gp.execute(inv(pattern="beta", path="."))
    check("grep finds a match", r.success and "beta" in r.output and r.metadata.get("matches", 0) >= 1)
    r = await gp.execute(inv(pattern="zzz_no_such", path="."))
    check("grep no match -> 0", r.success and r.metadata.get("matches") == 0)
    r = await gp.execute(inv(pattern="[", path="."))
    check("grep invalid regex -> error", r.success is False and "Invalid regex" in r.error)

    # ---- todos ----
    td = TodosTool(cfg)
    r = await td.execute(inv(action="add", content="write tests"))
    check("todos add", r.success and "write tests" in r.output)
    todo_id = r.metadata["id"]
    r = await td.execute(inv(action="list"))
    check("todos list shows item", "write tests" in r.output)
    r = await td.execute(inv(action="complete", id=todo_id))
    check("todos complete", r.success and r.metadata["count"] == 0)
    r = await td.execute(inv(action="add", content="x"))
    r = await td.execute(inv(action="clear"))
    check("todos clear", r.success and r.metadata["cleared"] == 1)

    # ---- memory (redirect the data dir to tmp) ----
    memory_mod.get_data_dir = lambda: tmp
    mem = MemoryTool(cfg)
    r = await mem.execute(inv(action="set", key="editor", value="vim"))
    check("memory set", r.success)
    r = await mem.execute(inv(action="get", key="editor"))
    check("memory get returns value", r.success and "vim" in r.output)
    r = await mem.execute(inv(action="list"))
    check("memory list shows entry", "editor" in r.output)
    check("load_user_memory_text reflects store", "editor: vim" in (memory_mod.load_user_memory_text() or ""))
    r = await mem.execute(inv(action="delete", key="editor"))
    check("memory delete", r.success)
    r = await mem.execute(inv(action="get", key="editor"))
    check("memory get after delete -> error", r.success is False)

    # ---- shell (import here so a missing dep doesn't block the rest) ----
    from tools.builtin.shell import ShellTool
    sh = ShellTool(cfg)
    r = await sh.execute(inv(command="echo opendev_ok"))
    check("shell echo runs", r.success and "opendev_ok" in r.output)
    r = await sh.execute(inv(command="rm -rf /"))
    check("shell blocks destructive command", r.success is False and r.metadata.get("blocked") is True)

    print("\n=== SUMMARY ===")
    failed = [l for l, ok in results if not ok]
    print(f"{len(results)-len(failed)}/{len(results)} passed")
    if failed:
        print("FAILED:", failed)
    return 1 if failed else 0


sys.exit(asyncio.run(main()))
