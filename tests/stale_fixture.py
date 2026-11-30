"""Turn a file this library wrote into one that looks long-edited.

Microsoft Project leaves old data behind in a file that has been edited for a
while (docs/FORMAT_NOTES.md, "Stale and deleted entries"). Real files like that
cannot be committed, so this builds the same shapes from a clean one:

* two task rows swap places in the meta streams, so the table is no longer in
  row order and its offsets no longer ascend;
* a deleted copy of a task row sits inside the live range;
* every table ends with an earlier generation of itself, which the record
  counts in the stream header and in Props leave out.

A reader that handles all three returns exactly what it returns for the clean
file. Used by tests/test_core.py and, as a script, by the TypeScript parity
test:  python tests/stale_fixture.py <repo root> <clean.mpp> <stale.mpp>
"""
import struct
import sys


def _restamp(item: bytes, low_word: int = 0, offset=None) -> bytes:
    """The item with a different flags dword — byte 2 changed, as an earlier
    generation has it, and the given bits set in the low word — and, when
    given, pointing at another record."""
    flags, old_offset = struct.unpack_from("<II", item, 0)
    return struct.pack("<II", (flags ^ 0x00010000) | low_word,
                       old_offset if offset is None else offset) + item[8:]


def _with_stale_tail(header: bytes, items, live: int) -> bytes:
    """The meta stream for `items`, declaring only the first `live` of them."""
    hdr = bytearray(header)
    struct.pack_into("<I", hdr, 8, live)
    return bytes(hdr) + b"".join(items)


def make_stale(root) -> None:
    """Rewrite the tables of a loaded compound file (a cfb.Storage) in place."""
    from pymppwriter import blocks as B
    from pymppwriter.writer import (PRJ, TASK_META_SIZE, TASK_META2_SIZE, RSC_META_SIZE,
                                    ASSN_META_SIZE, REL_META_SIZE)
    prj = root.children[PRJ]

    task = prj.children["TBkndTask"].children
    header, _, metas = B.parse_fixed_meta_auto(task["FixedMeta"], TASK_META_SIZE)
    header2, _, metas2 = B.parse_fixed_meta_auto(task["Fixed2Meta"], TASK_META2_SIZE)
    assert len(metas) == len(metas2)
    datas = [task["FixedData"], task["Fixed2Data"]]
    records = [B.split_fixed_data(d, m) for d, m in zip(datas, (metas, metas2))]
    full = [i for i, rec in enumerate(records[0]) if len(rec) > 100]
    a, b = full[-2], full[-1]                  # the last two real rows (the first is the project summary)
    for k, items in enumerate((metas, metas2)):
        # a deleted row inside the live range: its own copy of a live row's record, so the same UID and ID
        deleted = _restamp(items[b], low_word=0x2, offset=len(datas[k]))
        datas[k] += records[k][b]
        items[a], items[b] = items[b], items[a]
        items.insert(a, deleted)
    live = len(metas)
    task["FixedData"], task["Fixed2Data"] = datas
    for name, hdr, items, data in (("FixedMeta", header, metas, datas[0]),
                                   ("Fixed2Meta", header2, metas2, datas[1])):
        hdr = hdr[:12] + struct.pack("<I", len(data))
        task[name] = _with_stale_tail(hdr, items + [_restamp(m) for m in items], live)

    props_header, props, order = B.parse_props(prj.children["Props"])
    props[B.PROPS_TASK_RECORD_COUNT] = struct.pack("<I", live)
    prj.children["Props"] = B.build_props(props_header, props, order)

    for storage, size in (("TBkndRsc", RSC_META_SIZE), ("TBkndAssn", ASSN_META_SIZE),
                          ("TBkndCons", REL_META_SIZE)):
        streams = prj.children[storage].children
        header, _, metas = B.parse_fixed_meta_auto(streams["FixedMeta"], size)
        if metas:
            streams["FixedMeta"] = _with_stale_tail(
                header, metas + [_restamp(m) for m in metas], len(metas))


if __name__ == "__main__":
    sys.path.insert(0, sys.argv[1])          # the repo root
    from pymppwriter.cfb import load_cfb, write_cfb
    tree = load_cfb(sys.argv[2])
    make_stale(tree)
    with open(sys.argv[3], "wb") as out:
        out.write(write_cfb(tree))
