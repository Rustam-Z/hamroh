"""Memory write/append: path safety, size cap, read-before-write rule."""

from __future__ import annotations

from pathlib import Path

import pytest

from hamroh.storage.memory_store import MAX_MEMORY_BYTES, MemoryPathError, MemoryStore
from hamroh.tools.base import ToolContext
from hamroh.tools.memory import (
    AppendMemoryArgs,
    AppendMemoryTool,
    ListMemoriesArgs,
    ListMemoriesTool,
    ReadMemoryArgs,
    ReadMemoryTool,
    WriteMemoryArgs,
    WriteMemoryTool,
)


@pytest.fixture()
def store(tmp_path: Path) -> MemoryStore:
    s = MemoryStore(tmp_path / "memories")
    s.ensure_root()
    return s


def mem(body: str = "", *, name: str = "note", desc: str = "a test memory") -> str:
    """A minimal templated memory file: frontmatter + body.

    Memory writes are now rejected unless they carry name/description
    frontmatter, so every write test wraps its body through this helper.
    """
    return f"---\nname: {name}\ndescription: {desc}\n---\n\n{body}"


# ---------------------------------------------------------------------------
# write — happy path
# ---------------------------------------------------------------------------


def test_write_creates_new_file(store: MemoryStore) -> None:
    content = mem("Alice loves cats", name="alice", desc="Alice's profile")
    n = store.write("memories/notes/users/alice.md", content)
    assert n == len(content.encode("utf-8"))
    assert (store.root / "notes" / "users" / "alice.md").read_text() == content


def test_write_creates_parent_dirs(store: MemoryStore) -> None:
    store.write("memories/a/b/c/deep.md", mem("x"))
    assert (store.root / "a" / "b" / "c" / "deep.md").exists()


def test_write_rejects_content_without_frontmatter(store: MemoryStore) -> None:
    """The template is mandatory — bare content is refused."""
    with pytest.raises(MemoryPathError, match="frontmatter"):
        store.write("memories/notes/bad.md", "just a plain note, no frontmatter")
    assert not (store.root / "notes" / "bad.md").exists()


# ---------------------------------------------------------------------------
# read-before-write enforcement
# ---------------------------------------------------------------------------


def test_overwrite_without_read_is_rejected(store: MemoryStore) -> None:
    """Pre-existing operator notes must not be silently destroyed."""
    operator_note = store.root / "policy.md"
    operator_note.write_text("CRITICAL: do not delete this")
    with pytest.raises(MemoryPathError, match="read-before-write"):
        store.write("memories/policy.md", mem("lol replaced"))
    # Original content untouched
    assert operator_note.read_text() == "CRITICAL: do not delete this"


def test_overwrite_after_read_is_allowed(store: MemoryStore) -> None:
    operator_note = store.root / "policy.md"
    operator_note.write_text("v1")
    assert "v1" in store.read("memories/policy.md")
    store.write("memories/policy.md", mem("v2"))
    assert operator_note.read_text() == mem("v2")


def test_second_overwrite_in_same_session_does_not_need_reread(
    store: MemoryStore,
) -> None:
    """Once we've written it we know its content; further writes are fine."""
    store.write("memories/journal.md", mem("entry 1"))
    store.write(
        "memories/journal.md", mem("entry 2")
    )  # we wrote it, so the read flag is set
    assert (store.root / "journal.md").read_text() == mem("entry 2")


def test_read_paths_resets_on_new_store_instance(tmp_path: Path) -> None:
    """Process restart = empty read_paths set, so a new instance must
    re-read before overwriting."""
    root = tmp_path / "memories"
    root.mkdir()

    s1 = MemoryStore(root)
    s1.write("memories/doc.md", mem("first run wrote this"))
    assert s1.read_paths_snapshot == {s1.root / "doc.md"}

    s2 = MemoryStore(root)
    assert s2.read_paths_snapshot == frozenset()
    with pytest.raises(MemoryPathError, match="read-before-write"):
        s2.write("memories/doc.md", mem("second run blindly overwrites"))


def test_read_records_in_read_paths(store: MemoryStore) -> None:
    (store.root / "x.md").write_text("hi")
    assert (store.root / "x.md") not in store.read_paths_snapshot
    store.read("memories/x.md")
    assert (store.root / "x.md") in store.read_paths_snapshot


def test_read_failure_does_not_credit_read_paths(store: MemoryStore) -> None:
    """If the read raises (file doesn't exist), don't unlock writes."""
    with pytest.raises(MemoryPathError):
        store.read("memories/does_not_exist.md")
    assert store.read_paths_snapshot == frozenset()


# ---------------------------------------------------------------------------
# size cap
# ---------------------------------------------------------------------------


def test_write_rejects_too_large(store: MemoryStore) -> None:
    big = mem("x" * (MAX_MEMORY_BYTES + 1))
    with pytest.raises(MemoryPathError, match="too large"):
        store.write("memories/huge.md", big)
    assert not (store.root / "huge.md").exists()


def test_write_accepts_exactly_at_cap(store: MemoryStore) -> None:
    base = mem("")
    at_cap = base + "x" * (MAX_MEMORY_BYTES - len(base.encode("utf-8")))
    n = store.write("memories/ceiling.md", at_cap)
    assert n == MAX_MEMORY_BYTES


# ---------------------------------------------------------------------------
# append — grows the body and refreshes the frontmatter description
# ---------------------------------------------------------------------------


def test_append_to_new_file_adds_frontmatter(store: MemoryStore) -> None:
    store.append("memories/journal.md", "first line\n", "my journal")
    text = (store.root / "journal.md").read_text()
    assert text.startswith("---\n"), "append must add frontmatter to a new file"
    assert "first line" in text, "appended body must be present"
    [listed] = store.list()
    assert listed.description == "my journal", "list must surface the new description"


def test_append_preserves_body_and_updates_description(store: MemoryStore) -> None:
    store.write(
        "memories/journal.md", mem("entry 1\n", name="diary", desc="old summary")
    )
    store.read("memories/journal.md")
    store.append("memories/journal.md", "entry 2\n", "new summary")
    text = (store.root / "journal.md").read_text()
    assert "entry 1" in text and "entry 2" in text, "both entries must survive"
    [listed] = store.list()
    assert listed.description == "new summary", "description must be refreshed"


def test_append_migrates_legacy_file(store: MemoryStore) -> None:
    """A frontmatter-less file gains frontmatter on first append."""
    (store.root / "journal.md").write_text("entry 1\n")
    store.read("memories/journal.md")
    store.append("memories/journal.md", "entry 2\n", "journal summary")
    text = (store.root / "journal.md").read_text()
    assert text.startswith("---\n"), "legacy file must be migrated onto the template"
    assert "entry 1" in text and "entry 2" in text, "old + new body must both survive"


def test_append_without_read_keeps_existing_text(store: MemoryStore) -> None:
    """Given a note never read this session, appending to it saves a model step."""
    # Given an existing note.
    store.write("memories/journal.md", mem("entry 1\n"))
    fresh = MemoryStore(store.root)  # a new session: nothing read yet

    # When the model appends without reading first.
    fresh.append("memories/journal.md", "entry 2\n", "journal summary")

    # Then both entries are there.
    text = (store.root / "journal.md").read_text()
    assert "entry 1" in text and "entry 2" in text, f"append lost text: {text!r}"


def test_append_respects_total_cap(store: MemoryStore) -> None:
    store.write("memories/file.md", mem("x" * (MAX_MEMORY_BYTES - 200)))
    store.read("memories/file.md")
    with pytest.raises(MemoryPathError, match="cap"):
        store.append("memories/file.md", "y" * 300, "desc")


# ---------------------------------------------------------------------------
# path safety still applies to writes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "hostile",
    [
        "../../../etc/passwd",
        "/etc/passwd",
        "memories/../../../etc/passwd",
        "",
    ],
)
def test_write_rejects_hostile_paths(store: MemoryStore, hostile: str) -> None:
    with pytest.raises(MemoryPathError):
        store.write(hostile, mem("pwned"))


def test_write_rejects_symlinked_target(store: MemoryStore, tmp_path: Path) -> None:
    import os

    outside = tmp_path / "secret.txt"
    outside.write_text("operator data")
    link = store.root / "shortcut.md"
    os.symlink(outside, link)
    with pytest.raises(MemoryPathError):
        store.write("memories/shortcut.md", mem("pwned"))
    # The real file outside is untouched
    assert outside.read_text() == "operator data"


# ---------------------------------------------------------------------------
# Tool wrappers (the actual MCP-facing surface)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_memory_write_tool_happy_path(store: MemoryStore) -> None:
    ctx = ToolContext(memory_store=store)
    tool = WriteMemoryTool(ctx)
    content = mem("hi")
    result = await tool.run(
        WriteMemoryArgs(path="memories/notes/test.md", content=content)
    )
    assert result.is_error is False
    assert "wrote" in result.content
    assert result.data == {
        "path": "memories/notes/test.md",
        "bytes": len(content.encode()),
    }


@pytest.mark.asyncio
async def test_memory_write_tool_returns_error_on_overwrite_without_read(
    store: MemoryStore,
) -> None:
    (store.root / "policy.md").write_text("careful")
    tool = WriteMemoryTool(ToolContext(memory_store=store))
    result = await tool.run(
        WriteMemoryArgs(path="memories/policy.md", content=mem("oops"))
    )
    assert result.is_error is True
    assert "read-before-write" in result.content


@pytest.mark.asyncio
async def test_full_round_trip_via_tools(store: MemoryStore) -> None:
    """Read → write → read → append using only the tool interface."""
    (store.root / "diary.md").write_text("Day 1: hello\n")
    ctx = ToolContext(memory_store=store)
    read = ReadMemoryTool(ctx)
    write = WriteMemoryTool(ctx)
    append = AppendMemoryTool(ctx)
    list_tool = ListMemoriesTool(ctx)

    # 1. List shows the file
    listing = await list_tool.run(ListMemoriesArgs())
    assert "memories/diary.md" in listing.content

    # 2. Read the file (this unlocks writes/appends to it)
    r1 = await read.run(ReadMemoryArgs(path="memories/diary.md"))
    assert "Day 1" in r1.content

    # 3. Append to it (refreshing the description)
    a = await append.run(
        AppendMemoryArgs(
            path="memories/diary.md", content="Day 2: more\n", description="diary"
        )
    )
    assert a.is_error is False
    assert "Day 2" in (store.root / "diary.md").read_text()

    # 4. Overwrite (allowed because we read it earlier this session)
    w = await write.run(WriteMemoryArgs(path="memories/diary.md", content=mem("reset")))
    assert w.is_error is False
    assert (store.root / "diary.md").read_text() == mem("reset")


@pytest.mark.asyncio
async def test_memory_write_tool_creates_new_file_without_read(
    store: MemoryStore,
) -> None:
    """A brand-new file is allowed without a prior read, since there's
    nothing to lose."""
    tool = WriteMemoryTool(ToolContext(memory_store=store))
    content = mem("fresh")
    result = await tool.run(
        WriteMemoryArgs(path="memories/brand_new.md", content=content)
    )
    assert result.is_error is False
    assert (store.root / "brand_new.md").read_text() == content
