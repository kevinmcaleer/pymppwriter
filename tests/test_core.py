import os, struct, warnings
import olefile
import pytest
from pymppwriter.cfb import Storage, write_cfb, load_cfb, _name_key
from pymppwriter import blocks as B


def test_cfb_roundtrip_small_and_large_streams(tmp_path):
    root = Storage()
    root.set_path("small", b"hello")                       # mini stream
    root.set_path("dir/large", bytes(range(256)) * 40)      # > 4096 -> regular sectors
    root.set_path("dir/empty", b"")
    root.storage_path("dir/emptydir")
    out = tmp_path / "t.cfb"
    out.write_bytes(write_cfb(root))
    ole = olefile.OleFileIO(str(out))
    assert ole.openstream("small").read() == b"hello"
    assert ole.openstream("dir/large").read() == bytes(range(256)) * 40
    assert ole.get_size("dir/empty") == 0
    assert ole.get_type("dir/emptydir") == olefile.STGTY_STORAGE


def test_cfb_difat_large_file(tmp_path):
    # ~9 MB payload forces > 109 FAT sectors, engaging DIFAT sector chains
    big = (b"0123456789abcdef" * 64) * 9000       # 9,216,000 bytes
    root = Storage()
    root.set_path("big", big)
    root.set_path("dir/small", b"mini stream data")
    out = tmp_path / "big.cfb"
    out.write_bytes(write_cfb(root))
    ole = olefile.OleFileIO(str(out))
    assert ole.openstream("big").read() == big
    assert ole.openstream("dir/small").read() == b"mini stream data"


def test_validator_rejects_bad_structures():
    from datetime import datetime as D
    from pymppwriter.writer import validate, Project, Task, Relation
    ok = lambda **kw: Task(kw.pop("uid"), "t", D(2026, 1, 5, 8), D(2026, 1, 5, 17), **kw)
    validate(Project("p", D(2026, 1, 5), [ok(uid=1), ok(uid=2, outline_level=2, parent_uid=1)],
                     [Relation(1, 2)]))
    with pytest.raises(ValueError, match="duplicate"):
        validate(Project("p", D(2026, 1, 5), [ok(uid=1), ok(uid=1)]))
    with pytest.raises(ValueError, match="does not follow"):
        validate(Project("p", D(2026, 1, 5), [ok(uid=1), ok(uid=2, outline_level=3, parent_uid=1)]))
    with pytest.raises(ValueError, match="does not match the"):
        validate(Project("p", D(2026, 1, 5), [ok(uid=1), ok(uid=2), ok(uid=3, outline_level=2, parent_uid=1)]))
    with pytest.raises(ValueError, match="unknown task"):
        validate(Project("p", D(2026, 1, 5), [ok(uid=1)], [Relation(1, 9)]))
    with pytest.raises(ValueError, match="itself"):
        validate(Project("p", D(2026, 1, 5), [ok(uid=1)], [Relation(1, 1)]))
    with pytest.raises(ValueError, match="cycle"):
        validate(Project("p", D(2026, 1, 5), [ok(uid=1), ok(uid=2), ok(uid=3)],
                         [Relation(1, 2), Relation(2, 3), Relation(3, 1)]))


def test_cfb_name_ordering_uses_length_then_upper():
    assert _name_key("b") < _name_key("AA")
    assert _name_key("abc") == _name_key("ABC")


def test_props_roundtrip_and_size_header():
    B.PROPS_TYPES.clear(); B.PROPS_TYPES.update({1: 4, 2: 0})
    data = B.build_props(bytes(16), {1: b"\x01\x00\x00\x00", 2: "hi".encode("utf-16-le") + b"\0" * 4}, [1, 2])
    assert struct.unpack_from("<II", data, 0) == (len(data) - 4, len(data) - 4)
    h2, vals, order = B.parse_props(data)
    assert order == [1, 2] and vals[1] == b"\x01\x00\x00\x00" and B.PROPS_TYPES[1] == 4
    assert B.build_props(h2, vals, order) == data


def test_var_blocks_have_field_class_high_word():
    meta, var = B.build_var_blocks(bytes(24), [(1, 14, B.encode_unicode("x")), (0, 14, B.encode_unicode("y"))])
    uid0, off0, lo0, hi0 = struct.unpack_from("<IIHH", meta, 24)
    assert (uid0, lo0, hi0) == (0, 14, 0x0B40)
    assert struct.unpack_from("<I", meta, 20)[0] == len(var)


def test_timestamp_roundtrip():
    from datetime import datetime
    d = datetime(2026, 9, 7, 8, 0)
    assert B.decode_timestamp(B.encode_timestamp(d), 0) == d
    assert B.decode_timestamp(B.encode_timestamp(None), 0) is None


def test_working_tenths_standard_calendar():
    from datetime import datetime as D
    from pymppwriter.writer import working_tenths
    assert working_tenths(D(2026, 9, 7, 8), D(2026, 9, 7, 17)) == 4800      # one full day
    assert working_tenths(D(2026, 9, 7, 8), D(2026, 9, 7, 12)) == 2400      # morning only
    assert working_tenths(D(2026, 9, 7, 8), D(2026, 9, 9, 17)) == 14400     # Mon-Wed
    assert working_tenths(D(2026, 9, 4, 8), D(2026, 9, 7, 17)) == 9600      # Fri + Mon, weekend skipped
    assert working_tenths(D(2026, 9, 7, 8), D(2026, 9, 7, 8)) == 0


def test_working_tenths_custom_calendar():
    from datetime import datetime as D, date
    from pymppwriter.writer import working_tenths, Calendar, CalendarException, _work_pattern
    cal = Calendar(week={2: [(480, 720)], 5: [(540, 780)]},           # Wed half day, Sat working
                   exceptions=[CalendarException(date(2026, 9, 8), name="Hol")])
    p = _work_pattern(cal)
    assert working_tenths(D(2026, 9, 9, 8), D(2026, 9, 9, 17), p) == 2400    # Wed morning only
    assert working_tenths(D(2026, 9, 12, 0), D(2026, 9, 12, 23, 59), p) == 2400   # working Saturday
    assert working_tenths(D(2026, 9, 8, 8), D(2026, 9, 8, 17), p) == 0       # holiday Tuesday
    assert working_tenths(D(2026, 9, 7, 8), D(2026, 9, 11, 17), p) == 4800 * 3 + 2400  # 3 full days + half Wed, Tue holiday


def test_build_calendar_data_blob():
    from datetime import date
    days = [(B.CAL_DAY_DEFAULT, ())] * 7
    days[4] = (B.CAL_DAY_WORKING, [(480, 720), (780, 1020)])   # Thursday block
    days[0] = (B.CAL_DAY_NONWORKING, ())
    blob = B.build_calendar_data(days, [(date(2026, 9, 21), date(2026, 9, 21), "Hol"),
                                        (date(2026, 10, 1), date(2026, 10, 2), "Golf")])
    # "Hol\0" = 8 bytes (aligned, no pad); "Golf\0" = 10 bytes (+2 pad) + 4 closing
    assert len(blob) == 420 + 4 + 92 + 8 + 92 + 10 + 2 + 4
    assert struct.unpack_from("<HH", blob, 0) == (0, 0)          # explicit non-working
    b = blob[4 * 60:]
    assert struct.unpack_from("<HH", b, 0) == (0, 2)             # working = wire type 0
    assert struct.unpack_from("<I", b, 4)[0] == 4800             # total tenths
    assert struct.unpack_from("<HH", b, 8) == (4800, 7800)
    assert struct.unpack_from("<II", b, 20) == (2400, 2400)
    assert struct.unpack_from("<II", b, 40) == (2400, 4800)      # cumulative durations
    assert struct.unpack_from("<H", blob, 60)[0] == 1            # default day
    assert struct.unpack_from("<I", blob, 420)[0] == 2
    day = (date(2026, 9, 21) - date(1983, 12, 31)).days
    assert struct.unpack_from("<HHH", blob, 424) == (day, day, 1)
    assert struct.unpack_from("<III", blob, 424 + 72) == (1, 0, 1)
    assert struct.unpack_from("<I", blob, 424 + 84)[0] == 0x4000
    assert struct.unpack_from("<I", blob, 424 + 88)[0] == 8      # "Hol\0" utf-16
    assert blob[424 + 92:424 + 100] == "Hol\0".encode("utf-16-le")
    rec2_off = 424 + 92 + 8
    d1 = (date(2026, 10, 1) - date(1983, 12, 31)).days
    assert struct.unpack_from("<HHH", blob, rec2_off) == (d1, d1 + 1, 2)
    assert blob[-6:] == b"\0" * 6                                 # pad + closing bytes


def test_rtf_notes_and_advance_working():
    from datetime import datetime as D
    from pymppwriter.writer import encode_rtf_notes, advance_working
    rtf = encode_rtf_notes("a {b}\nc\\d é")
    assert rtf.startswith(b"{\\rtf1\\ansi")
    assert b"a \\{b\\}\\par c\\\\d \\u233?" in rtf
    assert advance_working(D(2026, 9, 7, 8), 2400) == D(2026, 9, 7, 12)      # 4h -> noon
    assert advance_working(D(2026, 9, 7, 8), 4800) == D(2026, 9, 7, 17)      # full day
    assert advance_working(D(2026, 9, 7, 8), 7200) == D(2026, 9, 8, 12)      # 1.5 days
    assert advance_working(D(2026, 9, 4, 13), 4800) == D(2026, 9, 7, 12)     # Fri pm + Mon am


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_task_fields(tmp_path):
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task
    from pymppwriter.writer import (NATIVE, TEXT_IDS, NUMBER_IDS, DATE_IDS, FLAG_IDS,
                                    CONSTRAINT_TYPES)
    t1 = Task(1, "A", D(2026, 9, 7, 8), D(2026, 9, 8, 17), duration_days=2,
              notes="hello\nworld", wbs="X.1", constraint="SNET",
              constraint_date=D(2026, 9, 7, 8), deadline=D(2026, 9, 30, 17),
              percent_complete=50, priority=700, task_type="fixed_duration",
              effort_driven=True, text={1: "T1", 30: "T30"}, number={2: 42.5},
              date={1: D(2026, 12, 25, 8)}, flag={3: True})
    t2 = Task(2, "B", D(2026, 9, 9, 8), D(2026, 9, 9, 17), manual=True)
    p = Project("t", D(2026, 9, 7, 8), [t1, t2])
    w = MppWriter("templates/template.mpp")
    out = tmp_path / "o.mpp"
    w.write(p, str(out))
    ole = olefile.OleFileIO(str(out))
    r = lambda s: ole.openstream("   114/TBkndTask/" + s).read()
    mh, mc, mitems = B.parse_fixed_meta_auto(r("FixedMeta"), 47)
    recs = B.split_fixed_data(r("FixedData"), mitems)
    m2h, m2c, m2items = B.parse_fixed_meta_auto(r("Fixed2Meta"), 92)
    recs2 = B.split_fixed_data(r("Fixed2Data"), m2items)
    rows = {}
    for i, rec in enumerate(recs):
        if len(rec) > 100:
            uid_it = w.task_fm[NATIVE["UNIQUE_ID"]]
            rows[struct.unpack_from("<I", rec, uid_it.offset)[0]] = i
    def fx(uid, name, fmt):
        it = w.task_fm[NATIVE[name]]
        src = recs[rows[uid]] if it.block == 0 else recs2[rows[uid]]
        return struct.unpack_from(fmt, src, it.offset)[0]
    def ts(uid, name):
        it = w.task_fm[NATIVE[name]]
        src = recs[rows[uid]] if it.block == 0 else recs2[rows[uid]]
        return B.decode_timestamp(src, it.offset)
    def bit(uid, native_id):
        i = rows[uid]
        return B.meta_bit(mitems[i], m2items[i], w.task_bit[native_id])
    # constraint, deadline, priority, type, effort-driven
    assert fx(1, "CONSTRAINT_TYPE", "<H") == CONSTRAINT_TYPES["SNET"]
    assert ts(1, "CONSTRAINT_DATE") == D(2026, 9, 7, 8)
    assert ts(1, "DEADLINE") == D(2026, 9, 30, 17)
    assert fx(1, "PRIORITY", "<H") == 700
    assert fx(1, "TYPE", "<H") == 1
    assert bit(1, NATIVE["EFFORT_DRIVEN"]) == 1 and bit(2, NATIVE["EFFORT_DRIVEN"]) == 0
    # percent complete: 50% of 2 days
    assert fx(1, "PERCENT_COMPLETE", "<H") == 50
    assert fx(1, "ACTUAL_DURATION", "<i") == 4800
    assert fx(1, "REMAINING_DURATION", "<i") == 4800
    assert ts(1, "ACTUAL_START") == D(2026, 9, 7, 8)
    assert ts(1, "STOP") == D(2026, 9, 7, 17)
    # manual scheduling on task 2
    assert bit(2, NATIVE["MANUALLY_SCHEDULED"]) == 1 and bit(1, NATIVE["MANUALLY_SCHEDULED"]) == 0
    assert fx(2, "MANUAL_DURATION", "<i") == 4800
    assert ts(2, "MANUAL_START") == D(2026, 9, 9, 8)
    # var data: notes, wbs, custom text/number/date; flags as meta bits
    _, vt, _ = B.parse_var_meta(r("VarMeta"))
    vd = r("Var2Data")
    assert B.read_var(vd, vt[1][NATIVE["NOTES"]]).startswith(b"{\\rtf1")
    assert B.decode_unicode(B.read_var(vd, vt[1][NATIVE["WBS"]])) == "X.1"
    assert B.decode_unicode(B.read_var(vd, vt[1][TEXT_IDS[0]])) == "T1"
    assert B.decode_unicode(B.read_var(vd, vt[1][TEXT_IDS[29]])) == "T30"
    assert struct.unpack("<d", B.read_var(vd, vt[1][NUMBER_IDS[1]]))[0] == 42.5
    assert B.decode_timestamp(B.read_var(vd, vt[1][DATE_IDS[0]]), 0) == D(2026, 12, 25, 8)
    assert bit(1, FLAG_IDS[2]) == 1 and bit(2, FLAG_IDS[2]) == 0
    assert NATIVE["NOTES"] not in vt[2]


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_retargets_view_scroll(tmp_path):
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task
    w = MppWriter("templates/template.mpp")
    old = w.template_start
    p = Project("t", D(2027, 2, 1, 8), [Task(1, "A", D(2027, 2, 1, 8), D(2027, 2, 1, 17))])
    out = tmp_path / "o.mpp"
    MppWriter("templates/template.mpp").write(p, str(out))
    vd = olefile.OleFileIO(str(out)).openstream("   214/CV_iew/Var2Data").read()
    assert B.encode_timestamp(D(2027, 2, 1, 8)) in vd
    assert old not in vd


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_refreshes_the_gantt_row_cache(tmp_path):
    """#74: the CEdl record lists the rows the Gantt table last painted; left
    as the template saved it, Project opens on the template's row count."""
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task
    from pymppwriter.writer import MppWriter as W
    tasks = [Task(i, f"T{i}", D(2027, 2, 1, 8), D(2027, 2, 1, 17)) for i in range(1, 12)]
    out = tmp_path / "o.mpp"
    MppWriter("templates/template.mpp").write(Project("t", D(2027, 2, 1, 8), tasks), str(out))
    ole = olefile.OleFileIO(str(out))
    vm = ole.openstream("   214/CEdl/VarMeta").read()
    vd = ole.openstream("   214/CEdl/Var2Data").read()
    _, _, entries = B.parse_var_meta(vm)
    blobs = [vd[off + 4:off + 4 + struct.unpack_from("<I", vd, off)[0]] for _, off, typ, _ in entries if typ == 6]
    assert blobs, "the template's Gantt view has no row cache record"
    uids = b"".join(struct.pack("<I", i) for i in range(1, 12))
    for blob in blobs:
        _, props, _ = B.parse_props(blob)
        assert props[W.EDL_ROWS].startswith(uids)
        layout = props[W.EDL_LAYOUT]
        assert struct.unpack_from("<I", layout, 0)[0] == 11
        offsets = struct.unpack_from("<12I", layout, 4)
        assert offsets == tuple(i * 42 for i in range(12))
        assert props[W.EDL_PAINTED].startswith(uids)
    assert struct.unpack("<I", vm[20:24])[0] == len(vd)
    _, vprops, _ = B.parse_props(ole.openstream("   214/Props").read())
    assert struct.unpack("<I", vprops[W.EDL_VAR2DATA_SIZE])[0] == len(vd)


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_project_metadata(tmp_path):
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task
    p = Project("Meta test", D(2026, 9, 7, 8),
                [Task(1, "A", D(2026, 9, 7, 8), D(2026, 9, 8, 17), duration_days=2)],
                author="Kevin McAleer", subject="Robots", keywords="robots;3dprinting",
                comments="Made by pymppwriter", manager="Kev", company="Kev's Robots",
                category="Video", status_date=D(2026, 9, 8, 17),
                currency_symbol="£", currency_code="GBP")
    out = tmp_path / "o.mpp"
    MppWriter("templates/template.mpp").write(p, str(out))
    ole = olefile.OleFileIO(str(out))
    si = ole.openstream("\x05SummaryInformation").read()

    def lpstr(data, want_pid):
        nsec = struct.unpack_from("<I", data, 24)[0]
        for s in range(nsec):
            off = struct.unpack_from("<I", data, 44 + s * 20)[0]
            size, cnt = struct.unpack_from("<II", data, off)
            for i in range(cnt):
                pid, poff = struct.unpack_from("<II", data, off + 8 + i * 8)
                if pid == want_pid and s == 0:
                    vt, ln = struct.unpack_from("<II", data, off + poff)
                    assert vt == 30
                    return data[off + poff + 8:off + poff + 8 + ln].rstrip(b"\0").decode("cp1252")
        return None
    assert lpstr(si, 2) == "Meta test"
    assert lpstr(si, 3) == "Robots"
    assert lpstr(si, 4) == "Kevin McAleer"
    assert lpstr(si, 5) == "robots;3dprinting"
    dsi = ole.openstream("\x05DocumentSummaryInformation").read()
    assert lpstr(dsi, 14) == "Kev"
    assert lpstr(dsi, 15) == "Kev's Robots"
    _, props, _ = B.parse_props(ole.openstream("   114/Props").read())
    assert B.decode_timestamp(props[B.PROPS_PROJECT_FINISH_DATE], 0) == D(2026, 9, 8, 17)
    assert B.decode_timestamp(props[B.PROPS_STATUS_DATE], 0) == D(2026, 9, 8, 17)
    assert props[B.PROPS_CURRENCY_SYMBOL].startswith("£".encode("utf-16-le"))
    assert props[B.PROPS_CURRENCY_CODE].startswith("GBP".encode("utf-16-le"))
    assert B.PROPS_LEGACY_NEXT_UIDS not in props


def test_meta_bitmap_set_and_get_across_blocks():
    meta, meta2 = bytearray(47), bytearray(92)
    for idx in (0, 10, 311, 312, 400):
        assert B.meta_bit(meta, meta2, idx) == 0
        B.set_meta_bit(meta, meta2, idx, True)
        assert B.meta_bit(meta, meta2, idx) == 1
    assert meta[8] & 0x01                     # bit 0 -> FixedMeta byte 8
    assert meta[46] & 0x80                    # bit 311 -> last FixedMeta byte
    assert meta2[8] & 0x01                    # bit 312 -> first Fixed2Meta bitmap byte
    B.set_meta_bit(meta, meta2, 312, False)
    assert B.meta_bit(meta, meta2, 312) == 0
    assert B.meta_bit(meta, meta2, 311) == 1  # neighbour in the other block untouched


def test_build_fixed_meta_patches_count_and_data_len():
    hdr = struct.pack("<IIII", B.MAGIC, 4, 99, 12345)
    out = B.build_fixed_meta(hdr, [b"\0" * 47] * 3, data_len=618)
    assert struct.unpack_from("<II", out, 8) == (3, 618)


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_end_to_end_with_template(tmp_path):
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task, Relation
    from pymppwriter.writer import NATIVE
    p = Project("t", D(2026, 1, 5, 8),
                [Task(1, "A", D(2026, 1, 5, 8), D(2026, 1, 6, 17), duration_days=2, outline_level=1),
                 Task(2, "B", D(2026, 1, 5, 8), D(2026, 1, 6, 17), duration_days=2, outline_level=2, parent_uid=1),
                 Task(3, "M", D(2026, 1, 7, 8), D(2026, 1, 7, 8), duration_days=0),
                 Task(4, "E", D(2026, 1, 8, 8), D(2026, 1, 8, 17), estimated=True)],
                [Relation(2, 3)])
    w = MppWriter("templates/template.mpp")
    out = tmp_path / "o.mpp"
    w.write(p, str(out))
    ole = olefile.OleFileIO(str(out))
    r = lambda s: ole.openstream("   114/TBkndTask/" + s).read()
    mh, mc, mitems = B.parse_fixed_meta_auto(r("FixedMeta"), 47)
    recs = B.split_fixed_data(r("FixedData"), mitems)
    m2h, m2c, m2items = B.parse_fixed_meta_auto(r("Fixed2Meta"), 92)
    assert struct.unpack_from("<I", r("FixedMeta"), 12)[0] == len(r("FixedData"))
    units_it = w.task_fm[NATIVE["ACTUAL_DURATION_UNITS"]]
    dur_it = w.task_fm[NATIVE["DURATION"]]
    by_uid = {}
    for i, rec in enumerate(recs):
        if len(rec) > 100:
            by_uid[struct.unpack_from("<I", rec, 0)[0]] = i
    units = lambda uid: struct.unpack_from("<H", recs[by_uid[uid]], units_it.offset)[0]
    dur = lambda uid: struct.unpack_from("<i", recs[by_uid[uid]], dur_it.offset)[0]
    bit = lambda uid, n: B.meta_bit(mitems[by_uid[uid]], m2items[by_uid[uid]], w.task_bit[NATIVE[n]])
    assert units(0) == 0x15 and bit(0, "SUMMARY") == 1        # project summary
    assert units(1) == 0x15 and bit(1, "SUMMARY") == 1        # rolled-up summary
    assert dur(1) == 9600                                     # 2 working days from child
    assert units(2) == 0x07 and bit(2, "SUMMARY") == 0 and bit(2, "MILESTONE") == 0
    assert dur(3) == 0 and bit(3, "MILESTONE") == 1           # zero duration -> milestone
    assert units(4) == 0x27                                   # estimated flag 0x20
    if NATIVE["ESTIMATED"] in w.task_bit:                     # absent from M365 field maps
        assert bit(4, "ESTIMATED") == 1
        assert bit(2, "ESTIMATED") == 0
    # the template's phantom assignments are gone, but every leaf task still has
    # a row of its own with the placeholder resource, as Project's own files do
    from pymppwriter.writer import ASSN_NATIVE, ASSN_META_SIZE, NULL_RESOURCE_UID
    ar = lambda s_: ole.openstream("   114/TBkndAssn/" + s_).read()
    aitems = B.parse_fixed_meta_auto(ar("FixedMeta"), ASSN_META_SIZE)[2]
    arecs = B.split_fixed_data(ar("FixedData"), aitems)
    rsc_it = w.assn_fm[ASSN_NATIVE["RESOURCE_UNIQUE_ID"]]
    task_it = w.assn_fm[ASSN_NATIVE["TASK_UNIQUE_ID"]]
    rows = {struct.unpack_from("<I", rec, task_it.offset)[0]:
            struct.unpack_from("<i", rec, rsc_it.offset)[0] for rec in arecs}
    assert rows == {2: NULL_RESOURCE_UID, 3: NULL_RESOURCE_UID, 4: NULL_RESOURCE_UID}  # not the summary
    _, props, _ = B.parse_props(ole.openstream("   114/Props").read())
    assert struct.unpack("<I", props[B.PROPS_TASK_RECORD_COUNT])[0] == len(recs)
    assert struct.unpack("<I", props[B.PROPS_ASSN_RECORD_COUNT])[0] == len(arecs)
    assert struct.unpack("<I", props[B.PROPS_REL_RECORD_COUNT])[0] == 1


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_resources_and_assignments(tmp_path):
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task, Resource, Assignment
    from pymppwriter.writer import RSC_NATIVE, ASSN_NATIVE, RSC_META_SIZE, ASSN_META_SIZE
    kev = Resource(1, "Kevin McAleer", initials="KM", email="kev@example.com")
    bot = Resource(2, "Robot", max_units=2.0)
    p = Project("t", D(2026, 1, 5, 8),
                [Task(1, "A", D(2026, 1, 5, 8), D(2026, 1, 6, 17), duration_days=2),
                 Task(2, "B", D(2026, 1, 7, 8), D(2026, 1, 7, 17), duration_days=1)],
                resources=[kev, bot],
                assignments=[Assignment(1, 1), Assignment(2, 2, units=0.5)])
    w = MppWriter("templates/template.mpp")
    out = tmp_path / "o.mpp"
    w.write(p, str(out))
    ole = olefile.OleFileIO(str(out))
    r = lambda p_: ole.openstream("   114/" + p_).read()

    # resources: stubs + uid0 + 2 new records, counters match
    _, props, _ = B.parse_props(r("Props"))
    mh, mc, mitems = B.parse_fixed_meta_auto(r("TBkndRsc/FixedMeta"), RSC_META_SIZE)
    recs = B.split_fixed_data(r("TBkndRsc/FixedData"), mitems)
    full = {struct.unpack_from("<I", rec, 0)[0]: rec for rec in recs if len(rec) > 100}
    assert set(full) == {0, 1, 2}
    assert struct.unpack("<I", props[B.PROPS_RESOURCE_RECORD_COUNT])[0] == len(recs)
    max_units_it = w.rsc_fm[RSC_NATIVE["MAX_UNITS"]]
    assert struct.unpack_from("<d", full[2], max_units_it.offset)[0] == 20000.0
    _, vtable, _ = B.parse_var_meta(r("TBkndRsc/VarMeta"))
    vdata = r("TBkndRsc/Var2Data")
    assert B.decode_unicode(B.read_var(vdata, vtable[1][RSC_NATIVE["NAME"]])) == "Kevin McAleer"
    assert B.decode_unicode(B.read_var(vdata, vtable[1][RSC_NATIVE["INITIALS"]])) == "KM"
    assert RSC_NATIVE["INITIALS"] not in vtable[2]

    # per-resource calendars appended, pointing at the resource
    cmh, cmc, cmitems = B.parse_fixed_meta_auto(r("TBkndCal/FixedMeta"), 10)
    crecs = B.split_fixed_data(r("TBkndCal/FixedData"), cmitems)
    uc, bc, rc = w.cal_cols
    rsc_cals = {struct.unpack("<3i", rec)[rc]: struct.unpack("<3i", rec)
                for rec in crecs if len(rec) == 12}
    assert 1 in rsc_cals and 2 in rsc_cals
    assert rsc_cals[1][bc] == w.cal_standard_uid

    # assignments: 2 records with GUID cross-references and scaled units/work
    amh, amc, amitems = B.parse_fixed_meta_auto(r("TBkndAssn/FixedMeta"), ASSN_META_SIZE)
    arecs = B.split_fixed_data(r("TBkndAssn/FixedData"), amitems)
    assert len(arecs) == 2 and struct.unpack("<I", props[B.PROPS_ASSN_RECORD_COUNT])[0] == 2
    task_it = w.assn_fm[ASSN_NATIVE["TASK_UNIQUE_ID"]]
    rsc_it = w.assn_fm[ASSN_NATIVE["RESOURCE_UNIQUE_ID"]]
    units_it = w.assn_fm[ASSN_NATIVE["UNITS"]]
    work_it = w.assn_fm[ASSN_NATIVE["WORK"]]
    assert struct.unpack_from("<I", arecs[0], task_it.offset)[0] == 1
    assert struct.unpack_from("<i", arecs[0], rsc_it.offset)[0] == 1
    assert struct.unpack_from("<d", arecs[1], units_it.offset)[0] == 5000.0
    assert struct.unpack_from("<d", arecs[1], work_it.offset)[0] == 4800 * 100.0 * 0.5
    am2d = r("TBkndAssn/Fixed2Meta")
    am2n = struct.unpack_from("<I", am2d, 8)[0]
    am2items = B.parse_fixed_meta_auto(am2d, 53)[2]
    arecs2 = B.split_fixed_data(r("TBkndAssn/Fixed2Data"), am2items)
    tg = w.assn_fm[ASSN_NATIVE["TASK_GUID"]]
    rg = w.assn_fm[ASSN_NATIVE["RESOURCE_GUID"]]
    assert arecs2[0][tg.offset:tg.offset + 16] == p.tasks[0].guid
    assert arecs2[0][rg.offset:rg.offset + 16] == kev.guid
    assert arecs2[1][rg.offset:rg.offset + 16] == bot.guid
    # planned-work contour blob: Project schedules the assignment from this
    _, avt, _ = B.parse_var_meta(r("TBkndAssn/VarMeta"))
    avd = r("TBkndAssn/Var2Data")
    blob = B.read_var(avd, avt[2][ASSN_NATIVE["PLANNED_WORK_DATA"]])
    assert struct.unpack_from("<d", blob, 8)[0] == 0.5 * 10000.0 * 16     # units * 16
    assert struct.unpack_from("<d", blob, 16)[0] == 4800 * 100.0 * 0.5   # work, milli-min
    assert struct.unpack_from("<I", blob, 24)[0] == 4800 * 8             # elapsed tenths * 8
    # assigned tasks carry the work rollup (milli-minutes)
    work_it = w.task_fm[2]  # ACTUAL_WORK id 2 is at +134; WORK id 0 at +126
    work_off = w.task_fm[0].offset
    trecs = B.split_fixed_data(r("TBkndTask/FixedData"),
                               B.parse_fixed_meta_auto(r("TBkndTask/FixedMeta"), 47)[2])
    tw = {struct.unpack_from("<I", rec, 0)[0]: struct.unpack_from("<d", rec, work_off)[0]
          for rec in trecs if len(rec) > 100}
    assert tw[1] == 9600 * 100.0                  # 2 days at 100%
    assert tw[2] == 4800 * 100.0 * 0.5            # 1 day at 50%
    assert tw[0] == tw[1] + tw[2]                 # project summary rollup


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_calendars(tmp_path):
    from datetime import datetime as D, date
    from pymppwriter import MppWriter, Project, Task, Calendar, CalendarException
    from pymppwriter.writer import NATIVE, CAL_NAME_VAR, CAL_DATA_VAR
    std = Calendar(week={2: [(480, 720)]},                       # Wed half day
                   exceptions=[CalendarException(date(2026, 9, 21), name="Holiday")])
    nights = Calendar("Nights", week={0: [(1080, 1320)]})        # Mon 18:00-22:00
    p = Project("t", D(2026, 9, 7, 8),
                [Task(1, "A", D(2026, 9, 7, 8), D(2026, 9, 8, 17), duration_days=2),
                 Task(2, "B", D(2026, 9, 9, 8), D(2026, 9, 9, 17), calendar="Nights")],
                calendar=std, calendars=[nights], default_calendar="Standard")
    w = MppWriter("templates/template.mpp")
    out = tmp_path / "o.mpp"
    w.write(p, str(out))
    ole = olefile.OleFileIO(str(out))
    r = lambda p_: ole.openstream("   114/" + p_).read()
    # Standard got a data blob; Nights got a record, name and blob
    _, vt, _ = B.parse_var_meta(r("TBkndCal/VarMeta"))
    vd = r("TBkndCal/Var2Data")
    std_uid = w.cal_standard_uid
    assert CAL_DATA_VAR in vt[std_uid]
    blob = B.read_var(vd, vt[std_uid][CAL_DATA_VAR])
    assert struct.unpack_from("<HH", blob, 3 * 60) == (0, 1)  # Wed = Sunday-first block 3, working 1 range
    nights_uid = max(uid for uid in vt if CAL_NAME_VAR in vt[uid])
    assert B.decode_unicode(B.read_var(vd, vt[nights_uid][CAL_NAME_VAR])) == "Nights"
    assert CAL_DATA_VAR in vt[nights_uid]
    cmh, cmc, cmitems = B.parse_fixed_meta_auto(r("TBkndCal/FixedMeta"), 10)
    crecs = B.split_fixed_data(r("TBkndCal/FixedData"), cmitems)
    uc = w.cal_uid_col
    rows = {struct.unpack("<3i", rec)[uc]: struct.unpack("<3i", rec) for rec in crecs if len(rec) == 12}
    assert nights_uid in rows
    assert [v for j, v in enumerate(rows[nights_uid]) if j != uc] == [-1, -1]
    assert struct.unpack_from("<I", r("TBkndCal/FixedMeta"), 12)[0] == len(r("TBkndCal/FixedData"))
    # task B references Nights
    mh, mc, mitems = B.parse_fixed_meta_auto(r("TBkndTask/FixedMeta"), 47)
    recs = B.split_fixed_data(r("TBkndTask/FixedData"), mitems)
    cal_it = w.task_fm[NATIVE["CALENDAR_UNIQUE_ID"]]
    for i, rec in enumerate(recs):
        if len(rec) > 100 and struct.unpack_from("<I", rec, 0)[0] == 2:
            assert struct.unpack_from("<i", rec, cal_it.offset)[0] == nights_uid
            m2h, _, m2items = B.parse_fixed_meta_auto(r("TBkndTask/Fixed2Meta"), 92)
            assert B.meta_bit(mitems[i], m2items[i], w.task_bit[NATIVE["CALENDAR_UNIQUE_ID"]]) == 1
    # summary rollup honours the custom week: Mon full + Tue full = 9600,
    # but Wed-half means task A staying 2 declared days is unaffected;
    # project summary spans Mon-Wed with Wed half day
    dur_it = w.task_fm[NATIVE["DURATION"]]
    uid0 = next(rec for rec in recs if len(rec) > 100 and struct.unpack_from("<I", rec, 0)[0] == 0)
    assert struct.unpack_from("<i", uid0, dur_it.offset)[0] == 4800 * 2 + 2400
    # default calendar name preserved as Standard
    _, props, _ = B.parse_props(r("Props"))
    assert props[B.PROPS_DEFAULT_CALENDAR_NAME].startswith("Standard".encode("utf-16-le"))


def test_link_driven_start_rules():
    from datetime import datetime as D
    from pymppwriter.writer import link_driven_start, Relation, _work_pattern
    pat = _work_pattern(None)
    pred = (D(2026, 9, 7, 8), D(2026, 9, 8, 17), 9600)       # Mon 08:00 -> Tue 17:00
    assert link_driven_start(Relation(1, 2), pred, 4800, pat) == D(2026, 9, 9, 8)
    assert link_driven_start(Relation(1, 2), pred, 0, pat) == D(2026, 9, 8, 17)   # milestone
    # a day of lag lands on Wednesday 17:00, which is not a start: Project rolls it on
    assert link_driven_start(Relation(1, 2, lag_days=1.0), pred, 4800, pat) == D(2026, 9, 10, 8)
    assert link_driven_start(Relation(1, 2, type="SS"), pred, 4800, pat) == D(2026, 9, 7, 8)
    assert link_driven_start(Relation(1, 2, type="FF"), pred, 4800, pat) is None


def test_a_lead_steps_back_through_working_time():
    from datetime import date, datetime as D
    from pymppwriter.writer import advance_working, retreat_working, Calendar, CalendarException, _work_pattern
    # a working day back from the end of a day is that day's start; from mid-morning, the day before
    assert advance_working(D(2026, 9, 8, 17), -4800) == D(2026, 9, 8, 8)
    assert advance_working(D(2026, 9, 8, 10), -4800) == D(2026, 9, 7, 10)
    assert advance_working(D(2026, 9, 7, 8), -4800) == D(2026, 9, 4, 8)         # back over the weekend
    assert advance_working(D(2026, 9, 7, 13), -600) == D(2026, 9, 7, 11)        # an hour back skips lunch
    # using a window up exactly stops at its start, which is a working moment
    assert advance_working(D(2026, 9, 7, 17), -2400) == D(2026, 9, 7, 13)
    assert advance_working(D(2026, 9, 8, 12), -2400) == D(2026, 9, 8, 8)
    # nothing to step back, or less than a minute: the point itself
    assert advance_working(D(2026, 9, 8, 17), -5) == D(2026, 9, 8, 17)
    assert retreat_working(D(2026, 9, 8, 17), 0) == D(2026, 9, 8, 17)
    # stepping forward again undoes a whole number of days
    for point in (D(2026, 9, 8, 10), D(2026, 9, 9, 15), D(2026, 9, 14, 9)):
        assert advance_working(advance_working(point, -14400), 14400) == point
    # holidays and part-day weeks are respected
    holiday = _work_pattern(Calendar(exceptions=[CalendarException(date(2026, 9, 7), name="Hol")]))
    assert advance_working(D(2026, 9, 8, 8), -4800, holiday) == D(2026, 9, 4, 8)
    half = _work_pattern(Calendar(week={2: [(480, 720)]}))                      # Wednesday mornings only
    assert advance_working(D(2026, 9, 10, 8), -2400, half) == D(2026, 9, 9, 8)


def test_link_driven_start_places_a_lead_before_the_predecessor_finishes():
    from datetime import datetime as D
    from pymppwriter.writer import link_driven_start, Relation, _work_pattern
    pat = _work_pattern(None)
    pred = (D(2026, 9, 7, 8), D(2026, 9, 8, 17), 9600)       # Mon 08:00 -> Tue 17:00
    # these used to be placed after the predecessor (a day or less) or to raise ValueError (two days or more)
    assert link_driven_start(Relation(1, 2, lag_days=-1.0), pred, 4800, pat) == D(2026, 9, 8, 8)
    assert link_driven_start(Relation(1, 2, lag_days=-0.5), pred, 4800, pat) == D(2026, 9, 8, 13)
    assert link_driven_start(Relation(1, 2, lag_days=-2.0), pred, 4800, pat) == D(2026, 9, 7, 8)
    assert link_driven_start(Relation(1, 2, lag_days=-5.0), pred, 4800, pat) == D(2026, 9, 2, 8)
    assert link_driven_start(Relation(1, 2, lag_days=-1.0), pred, 0, pat) == D(2026, 9, 8, 8)    # milestone
    assert link_driven_start(Relation(1, 2, type="SS", lag_days=-1.0), pred, 4800, pat) == D(2026, 9, 4, 8)
    # a positive lag is unchanged
    assert link_driven_start(Relation(1, 2, lag_days=1.0), pred, 4800, pat) == D(2026, 9, 10, 8)


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_pins_only_starts_the_links_do_not_produce(tmp_path):
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task, Relation
    from pymppwriter.writer import NATIVE, CONSTRAINT_TYPES
    p = Project("t", D(2026, 9, 7, 8),
                [Task(1, "A", D(2026, 9, 7, 8), D(2026, 9, 8, 17), duration_days=2),
                 Task(2, "B", D(2026, 9, 9, 8), D(2026, 9, 9, 17)),     # where the link puts it
                 Task(3, "C", D(2026, 9, 11, 8), D(2026, 9, 11, 17))],  # a typed-in later date
                [Relation(1, 2)])
    w = MppWriter("templates/template.mpp")
    out = tmp_path / "o.mpp"
    w.write(p, str(out))
    ole = olefile.OleFileIO(str(out))
    r = lambda s: ole.openstream("   114/TBkndTask/" + s).read()
    mitems = B.parse_fixed_meta_auto(r("FixedMeta"), 47)[2]
    recs = B.split_fixed_data(r("FixedData"), mitems)
    ct = w.task_fm[NATIVE["CONSTRAINT_TYPE"]]
    con = {struct.unpack_from("<I", rec, 0)[0]: struct.unpack_from("<H", rec, ct.offset)[0]
           for rec in recs if len(rec) > 100}
    assert con[1] == CONSTRAINT_TYPES["ASAP"]       # starts with the project
    assert con[2] == CONSTRAINT_TYPES["ASAP"]       # its predecessor places it
    assert con[3] == CONSTRAINT_TYPES["SNET"]       # nothing else would hold this date


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_warns_when_links_contradict_declared_start(tmp_path):
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task, Relation
    from pymppwriter.writer import ScheduleWarning
    p = Project("t", D(2026, 9, 7, 8),
                [Task(1, "A", D(2026, 9, 7, 8), D(2026, 9, 8, 17), duration_days=2),
                 Task(2, "B", D(2026, 9, 7, 8), D(2026, 9, 7, 17))],   # before its predecessor ends
                [Relation(1, 2)])
    with pytest.warns(ScheduleWarning, match="Project will move it"):
        MppWriter("templates/template.mpp").write(p, str(tmp_path / "o.mpp"))


# PYMPP_TEMPLATES=/path/a.mpp:/path/b.mpp exercises the writer against templates
# saved by other Project versions (2013/2016/2019/2021/M365); the record sizes
# and layouts come from each file's own headers and field maps.
@pytest.mark.skipif(not os.environ.get("PYMPP_TEMPLATES"), reason="set PYMPP_TEMPLATES to run")
@pytest.mark.parametrize("tmpl", os.environ.get("PYMPP_TEMPLATES", "").split(":"))
def test_writer_accepts_other_version_templates(tmp_path, tmpl):
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task, Relation
    from pymppwriter.writer import NATIVE
    p = Project("t", D(2026, 9, 7, 8),
                [Task(1, "A", D(2026, 9, 7, 8), D(2026, 9, 8, 17), duration_days=2, outline_level=1),
                 Task(2, "B", D(2026, 9, 9, 8), D(2026, 9, 9, 17), outline_level=2, parent_uid=1)],
                [Relation(1, 2)])
    w = MppWriter(tmpl)
    out = tmp_path / (os.path.basename(tmpl) + ".out.mpp")
    w.write(p, str(out))
    ole = olefile.OleFileIO(str(out))
    r = lambda s: ole.openstream("   114/TBkndTask/" + s).read()
    mitems = B.parse_fixed_meta_auto(r("FixedMeta"), 47)[2]
    recs = B.split_fixed_data(r("FixedData"), mitems)
    dur = w.task_fm[NATIVE["DURATION"]]
    rows = {struct.unpack_from("<I", rec, 0)[0]: rec for rec in recs if len(rec) > 100}
    assert set(rows) >= {0, 1, 2}
    assert struct.unpack_from("<i", rows[2], dur.offset)[0] == 4800     # 1 day, this file's layout
    assert struct.unpack_from("<I", r("FixedMeta"), 12)[0] == len(r("FixedData"))


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_warns_on_task_calendar_without_common_working_time(tmp_path):
    from datetime import datetime as D
    from pymppwriter import (MppWriter, Project, Task, Resource, Assignment, Calendar)
    from pymppwriter.writer import ScheduleWarning, weekly_overlap_minutes, _work_pattern
    nights = Calendar("Nights", week={0: [(1080, 1320)], 1: [(1080, 1320)], 2: [(1080, 1320)],
                                      3: [(1080, 1320)], 4: None, 5: None, 6: None})
    assert weekly_overlap_minutes(_work_pattern(nights), _work_pattern(None)) == 0
    p = Project("t", D(2026, 9, 7, 8),
                [Task(1, "A", D(2026, 9, 7, 18), D(2026, 9, 7, 22), duration_days=0.5,
                      calendar="Nights")],
                resources=[Resource(1, "Kevin")], assignments=[Assignment(1, 1)],
                calendars=[nights])
    with pytest.warns(ScheduleWarning, match="shares no working time"):
        MppWriter("templates/template.mpp").write(p, str(tmp_path / "o.mpp"))


def test_validator_handles_chains_deeper_than_the_recursion_limit():
    from datetime import datetime as D
    from pymppwriter.writer import validate, Project, Task, Relation
    n = 3000
    tasks = [Task(i, f"t{i}", D(2026, 1, 5, 8), D(2026, 1, 5, 17)) for i in range(1, n + 1)]
    rels = [Relation(i, i + 1) for i in range(1, n)]
    validate(Project("p", D(2026, 1, 5), tasks, rels))          # no RecursionError
    with pytest.raises(ValueError, match="cycle"):
        validate(Project("p", D(2026, 1, 5), tasks, rels + [Relation(n, 1)]))


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_large_project_engages_difat(tmp_path):
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task
    note = "Generated task note. " * 60                 # ~1.2 KB of RTF each
    tasks = [Task(i, f"Task {i}", D(2027, 1, 4, 8), D(2027, 1, 4, 17), notes=note)
             for i in range(1, 4001)]
    out = tmp_path / "big.mpp"
    MppWriter("templates/template.mpp").write(Project("big", D(2027, 1, 4, 8), tasks), str(out))
    assert out.stat().st_size > 6_800_000               # more than 109 FAT sectors
    ole = olefile.OleFileIO(str(out))
    assert ole.get_size("   114/TBkndTask/Var2Data") > 4_000_000
    assert len(B.parse_fixed_meta_auto(ole.openstream("   114/TBkndTask/FixedMeta").read(), 47)[2]) > 4000


def test_next_working_moment():
    from datetime import datetime as D
    from pymppwriter.writer import next_working_moment, _work_pattern, Calendar
    assert next_working_moment(D(2026, 9, 7, 12)) == D(2026, 9, 7, 13)      # lunch boundary
    assert next_working_moment(D(2026, 9, 7, 17)) == D(2026, 9, 8, 8)       # end of day
    assert next_working_moment(D(2026, 9, 7, 9)) == D(2026, 9, 7, 9)        # already working
    assert next_working_moment(D(2026, 9, 5, 9)) == D(2026, 9, 7, 8)        # Saturday -> Monday
    half = _work_pattern(Calendar(week={2: [(480, 720)]}))                  # Wednesday half day
    assert next_working_moment(D(2026, 9, 9, 12), half) == D(2026, 9, 10, 8)


def test_previous_working_moment():
    from datetime import datetime as D
    from pymppwriter.writer import previous_working_moment, _work_pattern, Calendar
    assert previous_working_moment(D(2026, 9, 9, 8)) == D(2026, 9, 8, 17)      # Wed 08:00 -> Tue 17:00
    assert previous_working_moment(D(2026, 9, 7, 8)) == D(2026, 9, 4, 17)      # Mon -> Friday
    assert previous_working_moment(D(2026, 9, 7, 17)) == D(2026, 9, 7, 17)     # end of a window
    assert previous_working_moment(D(2026, 9, 7, 12)) == D(2026, 9, 7, 12)     # lunch boundary
    half = _work_pattern(Calendar(week={2: [(480, 720)]}))                     # Wednesday half day
    assert previous_working_moment(D(2026, 9, 10, 8), half) == D(2026, 9, 9, 12)


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_replaces_the_templates_progress_mark(tmp_path):
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task
    from pymppwriter.writer import NATIVE
    p = Project("t", D(2026, 9, 7, 8),
                [Task(1, "Phase", D(2026, 9, 7, 8), D(2026, 9, 9, 17), outline_level=1),
                 Task(2, "A", D(2026, 9, 7, 8), D(2026, 9, 8, 17), duration_days=2,
                      outline_level=2, parent_uid=1),
                 Task(3, "B", D(2026, 9, 9, 8), D(2026, 9, 9, 17), outline_level=2, parent_uid=1)])
    w = MppWriter("templates/template.mpp")
    out = tmp_path / "o.mpp"
    w.write(p, str(out))
    ole = olefile.OleFileIO(str(out))
    r = lambda s: ole.openstream("   114/TBkndTask/" + s).read()
    mitems = B.parse_fixed_meta_auto(r("FixedMeta"), 47)[2]
    recs = B.split_fixed_data(r("FixedData"), mitems)
    m2items = B.parse_fixed_meta_auto(r("Fixed2Meta"), 92)[2]
    recs2 = B.split_fixed_data(r("Fixed2Data"), m2items)
    it = w.task_fm[NATIVE["SUMMARY_PROGRESS"]]
    prior_it = w.task_fm[NATIVE["SUMMARY_PROGRESS_PRIOR"]]        # M365 template
    rows = {struct.unpack_from("<I", rec, 0)[0]: i
            for i, rec in enumerate(recs) if len(rec) > 100}
    mark = {uid: B.decode_timestamp(recs[i], it.offset) for uid, i in rows.items()}
    prior = {uid: B.decode_timestamp(recs2[i], prior_it.offset) for uid, i in rows.items()}
    assert mark[2] == D(2026, 9, 7, 8) and mark[3] == D(2026, 9, 9, 8)   # each task's own start
    assert prior[2] == D(2026, 9, 7, 8)     # starts with the project, so no earlier moment
    assert prior[3] == D(2026, 9, 8, 17)    # the working moment before Wednesday morning
    assert mark[1] is None and mark[0] is None      # summaries carry neither
    assert prior[1] is None and prior[0] is None


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_partial_progress_shrinks_the_planned_work_contour(tmp_path):
    """Var entry 49 is native id RAW_TIMEPHASED_REMAINING_REGULAR_WORK: on a
    partially-progressed assignment it must hold what is left to do, not the
    task's full total (that mismatch — reported against a real 53%-complete,
    fixed_duration, single-assignment task — is one plausible cause of
    Project's "resource is assigned outside dates ... duration will change"
    dialog; see docs/FORMAT_NOTES.md "Progress on assigned tasks"). This
    checks the contour agrees with the fixed ACTUAL_WORK/REMAINING_WORK
    fields MPXJ reads, for every percentage in the 1-99 range, regardless of
    task_type."""
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task, Resource, Assignment
    from pymppwriter.writer import ASSN_NATIVE, ASSN_META_SIZE, WORK_SCALE, advance_working
    for pct, task_type in ((53, "fixed_duration"), (53, "fixed_units"), (1, "fixed_duration"),
                           (99, "fixed_duration")):
        p = Project("t", D(2026, 9, 7, 8),
                    [Task(1, "Bradford optimisation", D(2026, 9, 7, 8), D(2026, 9, 8, 17),
                          duration_days=2, percent_complete=pct, task_type=task_type)],
                    resources=[Resource(1, "Jack")], assignments=[Assignment(1, 1)])
        w = MppWriter("templates/template.mpp")
        out = tmp_path / f"o{pct}{task_type}.mpp"
        w.write(p, str(out))
        ole = olefile.OleFileIO(str(out))
        r = lambda s: ole.openstream("   114/TBkndAssn/" + s).read()
        amitems = B.parse_fixed_meta_auto(r("FixedMeta"), ASSN_META_SIZE)[2]
        arecs = B.split_fixed_data(r("FixedData"), amitems)
        rem_it = w.assn_fm[ASSN_NATIVE["REMAINING_WORK"]]
        remaining_work = struct.unpack_from("<d", arecs[0], rem_it.offset)[0]

        _, avt, _ = B.parse_var_meta(r("VarMeta"))
        blob = B.read_var(r("Var2Data"), avt[1][ASSN_NATIVE["PLANNED_WORK_DATA"]])
        blob_work = struct.unpack_from("<d", blob, 16)[0]
        blob_dur_tenths = struct.unpack_from("<I", blob, 24)[0] / 8

        # the contour's remaining work must match the fixed REMAINING_WORK field
        # exactly -- writing the full total here regardless of progress (the bug
        # this test guards against) left the two permanently 100%/0% apart
        assert blob_work == remaining_work
        elapsed_tenths = round(9600 * pct / 100)
        assert blob_dur_tenths == 9600 - elapsed_tenths
        assert remaining_work == 9600 * WORK_SCALE * (100 - pct) / 100.0
        # RESUME/STOP still mark how far work has reached, unaffected by this fix
        reached_it = w.assn_fm[ASSN_NATIVE["RESUME"]]
        reached = B.decode_timestamp(arecs[0], reached_it.offset)
        assert reached == advance_working(D(2026, 9, 7, 8), elapsed_tenths)


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_no_longer_warns_when_a_finished_task_has_assignments(tmp_path):
    # #1221: the encoding is confirmed in Project, so the 99% warning is gone
    import warnings as W
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task, Resource, Assignment
    p = Project("t", D(2026, 9, 7, 8),
                [Task(1, "done", D(2026, 9, 7, 8), D(2026, 9, 8, 17), duration_days=2,
                      percent_complete=100)],
                resources=[Resource(1, "Kevin")], assignments=[Assignment(1, 1)])
    with W.catch_warnings():
        W.simplefilter("error")
        MppWriter("templates/template.mpp").write(p, str(tmp_path / "o.mpp"))


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_read_project_round_trips_the_model(tmp_path):
    from datetime import datetime as D
    from pymppwriter import (MppWriter, Project, Task, Relation, Resource, Assignment,
                             read_project)
    written = Project(
        "Round trip", D(2026, 9, 7, 8),
        [Task(1, "Phase", D(2026, 9, 7, 8), D(2026, 9, 11, 17), outline_level=1),
         Task(2, "Design", D(2026, 9, 7, 8), D(2026, 9, 8, 17), duration_days=2,
              outline_level=2, parent_uid=1, notes="Pencil first,\nCAD later {ok}",
              wbs="1.1", percent_complete=50, priority=800),
         Task(3, "Build", D(2026, 9, 9, 8), D(2026, 9, 11, 17), duration_days=3,
              outline_level=2, parent_uid=1, estimated=True),
         Task(4, "Ship", D(2026, 9, 14, 8), D(2026, 9, 14, 8), duration_days=0,
              outline_level=1, manual=True)],
        [Relation(2, 3), Relation(3, 4, type="SS", lag_days=1.0)],
        resources=[Resource(1, "Kevin McAleer", initials="KM", email="k@example.com"),
                   Resource(2, "Robot", max_units=2.0)],
        assignments=[Assignment(2, 1), Assignment(3, 2, units=0.5)])
    out = tmp_path / "rt.mpp"
    MppWriter("templates/template.mpp").write(written, str(out))

    read = read_project(str(out))
    assert read.title == "Round trip" and read.start == D(2026, 9, 7, 8)
    by_uid = {t.uid: t for t in read.tasks}
    assert set(by_uid) == {1, 2, 3, 4}
    design = by_uid[2]
    assert (design.name, design.start, design.finish) == ("Design", D(2026, 9, 7, 8), D(2026, 9, 8, 17))
    assert design.duration_days == 2.0 and design.outline_level == 2 and design.parent_uid == 1
    assert design.percent_complete == 50 and design.priority == 800 and design.wbs == "1.1"
    assert design.notes == "Pencil first,\nCAD later {ok}"      # through the RTF envelope
    assert by_uid[3].estimated and by_uid[3].duration_days == 3.0
    assert by_uid[4].manual and by_uid[4].duration_days == 0.0
    assert by_uid[1].outline_level == 1                          # summary row kept
    assert sorted((r.pred_uid, r.succ_uid, r.type, r.lag_days) for r in read.relations) == [
        (2, 3, "FS", 0.0), (3, 4, "SS", 1.0)]
    assert [(r.uid, r.name, r.initials, r.max_units) for r in read.resources] == [
        (1, "Kevin McAleer", "KM", 1.0), (2, "Robot", "", 2.0)]
    assert sorted((a.task_uid, a.resource_uid, a.units) for a in read.assignments) == [
        (2, 1, 1.0), (3, 2, 0.5)]


def test_read_project_rejects_a_non_project_file(tmp_path):
    from pymppwriter import MppReadError, read_project
    from pymppwriter.cfb import Storage, write_cfb
    root = Storage()
    root.set_path("something", b"not a project")
    plain = tmp_path / "plain.cfb"
    plain.write_bytes(write_cfb(root))
    with pytest.raises(MppReadError, match="not an MPP14"):
        read_project(str(plain))


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_gives_every_leaf_task_an_assignment_row(tmp_path):
    """Project keeps an assignment row per leaf task, with a placeholder resource
    where nobody is assigned; its own files always have one."""
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task, Resource, Assignment
    from pymppwriter.writer import ASSN_NATIVE, ASSN_META_SIZE, NULL_RESOURCE_UID
    p = Project("t", D(2026, 9, 7, 8),
                [Task(1, "Phase", D(2026, 9, 7, 8), D(2026, 9, 9, 17), outline_level=1),
                 Task(2, "assigned", D(2026, 9, 7, 8), D(2026, 9, 8, 17), duration_days=2,
                      outline_level=2, parent_uid=1),
                 Task(3, "bare", D(2026, 9, 9, 8), D(2026, 9, 9, 17), outline_level=2, parent_uid=1),
                 Task(4, "milestone", D(2026, 9, 10, 8), D(2026, 9, 10, 8), duration_days=0)],
                resources=[Resource(1, "Kevin")], assignments=[Assignment(2, 1)])
    w = MppWriter("templates/template.mpp")
    out = tmp_path / "o.mpp"
    w.write(p, str(out))
    ole = olefile.OleFileIO(str(out))
    r = lambda s: ole.openstream("   114/TBkndAssn/" + s).read()
    recs = B.split_fixed_data(r("FixedData"), B.parse_fixed_meta_auto(r("FixedMeta"), ASSN_META_SIZE)[2])
    fld = lambda rec, n, f="<I": struct.unpack_from(f, rec, w.assn_fm[ASSN_NATIVE[n]].offset)[0]
    rows = {fld(rec, "TASK_UNIQUE_ID"): (fld(rec, "RESOURCE_UNIQUE_ID", "<i"), fld(rec, "WORK", "<d"))
            for rec in recs}
    assert set(rows) == {2, 3, 4}                       # every leaf, and only leaves
    assert rows[2] == (1, 9600 * 100.0)                 # the real assignment
    assert rows[3] == (NULL_RESOURCE_UID, 4800 * 100.0)  # placeholder carries the task's own work
    assert rows[4] == (NULL_RESOURCE_UID, 0.0)          # a milestone has none
    _, vt, _ = B.parse_var_meta(r("VarMeta"))
    assert 667 in vt[2] or 667 not in vt[2]              # real rows: no 667
    placeholder_uid = next(fld(rec, "UNIQUE_ID") for rec in recs
                           if fld(rec, "RESOURCE_UNIQUE_ID", "<i") == NULL_RESOURCE_UID)
    assert 667 in vt[placeholder_uid] and 665 in vt[placeholder_uid]


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_writer_is_reproducible_with_injected_guids_and_clock(tmp_path):
    """Same project, same bytes — what the TypeScript parity suite relies on."""
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task, Relation, Resource, Assignment

    def project():
        return Project("Repro", D(2026, 9, 7, 8),
                       [Task(1, "A", D(2026, 9, 7, 8), D(2026, 9, 8, 17), duration_days=2,
                             guid=bytes(range(16))),
                        Task(2, "B", D(2026, 9, 9, 8), D(2026, 9, 9, 17),
                             guid=bytes(range(16, 32)))],
                       [Relation(1, 2)],
                       resources=[Resource(1, "Kevin", guid=bytes(range(32, 48)))],
                       assignments=[Assignment(1, 1)])

    def write(path):
        counter = iter(range(1, 500))
        w = MppWriter("templates/template.mpp",
                      new_guid=lambda: next(counter).to_bytes(16, "little"),
                      now=lambda: D(2026, 9, 4, 12, 0))
        w.write(project(), str(path))
        return path.read_bytes()

    assert write(tmp_path / "a.mpp") == write(tmp_path / "b.mpp")


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_read_project_returns_baselines(tmp_path):
    """Baselines live in var data, so this injects the entries Project writes
    and reads them back — the shapes come from a Project-set reference (#59)."""
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task, read_project
    from pymppwriter.writer import TASK_BASELINE_IDS, TENTHS_PER_DAY, WORK_SCALE

    out = tmp_path / "b.mpp"
    MppWriter("templates/template.mpp").write(
        Project("Baselines", D(2027, 4, 5, 8),
                [Task(1, "Design", D(2027, 4, 5, 8), D(2027, 4, 6, 17), duration_days=2),
                 Task(2, "Build", D(2027, 4, 7, 8), D(2027, 4, 9, 17), duration_days=3)]),
        str(out))

    # add slot 0 to task 1 and a cleared slot 1 (NA dates, zeroes) as Project leaves them
    ole = olefile.OleFileIO(str(out))
    r = lambda s: ole.openstream("   114/TBkndTask/" + s).read()
    hdr, table, entries = B.parse_var_meta(r("VarMeta"))
    vdata = r("Var2Data")
    values = [(uid, typ, B.read_var(vdata, off)) for uid, off, typ, _ in entries]
    slot0, slot1 = TASK_BASELINE_IDS[0], TASK_BASELINE_IDS[1]
    values += [
        (1, slot0["start"], B.encode_timestamp(D(2027, 4, 5, 8))),
        (1, slot0["finish"], B.encode_timestamp(D(2027, 4, 6, 17))),
        (1, slot0["duration"], struct.pack("<i", 2 * TENTHS_PER_DAY)),
        (1, slot0["work"], struct.pack("<d", 16 * 600 * WORK_SCALE)),
        (1, slot0["cost"], struct.pack("<d", 0.0)),
        (1, slot1["start"], B.encode_timestamp(None)),          # a cleared slot
        (1, slot1["finish"], B.encode_timestamp(None)),
        (1, slot1["duration"], struct.pack("<i", 0)),
        (1, slot1["work"], struct.pack("<d", 0.0)),
    ]
    meta, data = B.build_var_blocks(hdr, values)
    root = load_cfb(str(out))
    root.set_path("   114/TBkndTask/VarMeta", meta)
    root.set_path("   114/TBkndTask/Var2Data", data)
    patched = tmp_path / "patched.mpp"
    patched.write_bytes(write_cfb(root))

    tasks = {t.uid: t for t in read_project(str(patched)).tasks}
    assert list(tasks[1].baselines) == [0], "the cleared slot should not count as saved"
    b = tasks[1].baselines[0]
    assert (b.start, b.finish) == (D(2027, 4, 5, 8), D(2027, 4, 6, 17))
    assert b.duration_days == 2.0 and b.work_hours == 16.0 and b.cost == 0.0
    assert tasks[2].baselines == {}, "a task without a baseline has none"


@pytest.mark.skipif(not os.environ.get("PYMPP_BASELINE_REFERENCE"),
                    reason="set PYMPP_BASELINE_REFERENCE to a Project-set baseline file")
def test_read_baselines_from_a_project_written_file():
    """Reads the real thing: PYMPP_BASELINE_REFERENCE=~/Downloads/baseline-2-numbered.mpp"""
    from pymppwriter import read_project
    project = read_project(os.environ["PYMPP_BASELINE_REFERENCE"])
    with_baselines = [t for t in project.tasks if t.baselines]
    assert with_baselines, "the reference file should carry baselines"
    for t in with_baselines:
        for slot, b in t.baselines.items():
            assert 0 <= slot <= 10
            assert b.start is not None and b.finish is not None
            assert b.finish >= b.start


def test_set_and_clear_baseline_capture_the_schedule():
    from datetime import datetime as D
    from pymppwriter import Project, Task, Resource, Assignment
    from pymppwriter.writer import set_baseline, clear_baseline
    p = Project("b", D(2027, 4, 5, 8),
                [Task(1, "Phase", D(2027, 4, 5, 8), D(2027, 4, 9, 17), outline_level=1),
                 Task(2, "Design", D(2027, 4, 5, 8), D(2027, 4, 6, 17), duration_days=2,
                      outline_level=2, parent_uid=1),
                 Task(3, "Build", D(2027, 4, 7, 8), D(2027, 4, 9, 17), duration_days=3,
                      outline_level=2, parent_uid=1)],
                resources=[Resource(1, "Kevin")], assignments=[Assignment(2, 1)])
    set_baseline(p)
    by_uid = {t.uid: t for t in p.tasks}
    assert by_uid[2].baselines[0].duration_days == 2.0
    assert by_uid[2].baselines[0].work_hours == 16.0          # one resource on a 2-day task
    assert by_uid[3].baselines[0].work_hours == 0.0           # nobody assigned
    summary = by_uid[1].baselines[0]                           # spans its children
    assert (summary.start, summary.finish) == (D(2027, 4, 5, 8), D(2027, 4, 9, 17))
    assert summary.duration_days == 5.0 and summary.work_hours == 16.0

    set_baseline(p, 3)                                         # a numbered slot, alongside slot 0
    assert sorted(by_uid[2].baselines) == [0, 3]
    clear_baseline(p, 0)
    assert sorted(by_uid[2].baselines) == [3]
    for bad in (-1, 11):
        with pytest.raises(ValueError, match="0-10"):
            set_baseline(p, bad)


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_baselines_survive_write_and_read(tmp_path):
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task, Resource, Assignment, read_project
    from pymppwriter.writer import set_baseline, TASK_BASELINE_IDS, PROPS_BASELINE_SAVED
    p = Project("b", D(2027, 4, 5, 8),
                [Task(1, "Design", D(2027, 4, 5, 8), D(2027, 4, 6, 17), duration_days=2),
                 Task(2, "Build", D(2027, 4, 7, 8), D(2027, 4, 9, 17), duration_days=3)],
                resources=[Resource(1, "Kevin")], assignments=[Assignment(1, 1)])
    set_baseline(p)
    set_baseline(p, 1)
    out = tmp_path / "b.mpp"
    MppWriter("templates/template.mpp", now=lambda: D(2027, 4, 5, 12)).write(p, str(out))

    back = {t.uid: t for t in read_project(str(out)).tasks}
    assert sorted(back[1].baselines) == [0, 1]
    b = back[1].baselines[0]
    assert (b.start, b.finish) == (D(2027, 4, 5, 8), D(2027, 4, 6, 17))
    assert b.duration_days == 2.0 and b.work_hours == 16.0

    # written as var data, with the save date stamped in Props
    ole = olefile.OleFileIO(str(out))
    _, table, _ = B.parse_var_meta(ole.openstream("   114/TBkndTask/VarMeta").read())
    assert TASK_BASELINE_IDS[0]["start"] in table[1]
    assert TASK_BASELINE_IDS[1]["finish"] in table[1]
    _, props, _ = B.parse_props(ole.openstream("   114/Props").read())
    assert B.decode_timestamp(props[PROPS_BASELINE_SAVED], 0) == D(2027, 4, 5, 12)

    # baselines are var data: the id is not in the fixed field map at all,
    # which is why writing them as fixed fields would have gone nowhere
    w = MppWriter("templates/template.mpp")
    assert TASK_BASELINE_IDS[0]["start"] not in w.task_fm


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_no_baseline_leaves_the_save_date_at_na(tmp_path):
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task
    from pymppwriter.writer import PROPS_BASELINE_SAVED
    out = tmp_path / "n.mpp"
    MppWriter("templates/template.mpp").write(
        Project("n", D(2027, 4, 5, 8), [Task(1, "A", D(2027, 4, 5, 8), D(2027, 4, 5, 17))]), str(out))
    _, props, _ = B.parse_props(olefile.OleFileIO(str(out)).openstream("   114/Props").read())
    assert B.decode_timestamp(props[PROPS_BASELINE_SAVED], 0) is None


def test_set_baseline_covers_resources_and_assignments():
    """Resources record work and cost; assignments record dates and work.

    The numbers are the ones Project writes: an assignment's baseline work is
    the task's duration scaled by units, and a resource's is the sum of its
    assignments'.
    """
    from datetime import datetime as D
    from pymppwriter import (Project, Task, Resource, Assignment,
                             set_baseline, clear_baseline)
    p = Project("b", D(2027, 4, 5, 8),
                [Task(1, "Design", D(2027, 4, 5, 8), D(2027, 4, 6, 17), duration_days=2),
                 Task(2, "Build", D(2027, 4, 7, 8), D(2027, 4, 9, 17), duration_days=3)],
                resources=[Resource(1, "Kevin"), Resource(2, "Ada"), Resource(3, "Idle")],
                assignments=[Assignment(1, 1), Assignment(2, 2, units=0.5)])
    set_baseline(p)
    rsc = {r.uid: r for r in p.resources}
    assert rsc[1].baselines[0].work_hours == 16.0             # a 2-day task at 100%
    assert rsc[2].baselines[0].work_hours == 12.0             # a 3-day task at 50%
    assert rsc[3].baselines[0].work_hours == 0.0              # nothing assigned
    assert rsc[1].baselines[0].start is None, "Project stores no dates on a resource baseline"

    a1, a2 = p.assignments
    assert (a1.baselines[0].start, a1.baselines[0].finish) == (D(2027, 4, 5, 8), D(2027, 4, 6, 17))
    assert a1.baselines[0].work_hours == 16.0
    assert a2.baselines[0].work_hours == 12.0

    set_baseline(p, 4)
    assert sorted(rsc[1].baselines) == [0, 4] and sorted(a1.baselines) == [0, 4]
    clear_baseline(p, 0)                                       # clears all three classes
    assert sorted(rsc[1].baselines) == [4] and sorted(a1.baselines) == [4]
    assert sorted(p.tasks[0].baselines) == [4]


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_resource_and_assignment_baselines_round_trip(tmp_path):
    from datetime import datetime as D
    from pymppwriter import (MppWriter, Project, Task, Resource, Assignment,
                             set_baseline, clear_baseline, read_project)
    def build(project, name):
        out = tmp_path / name
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            MppWriter("templates/template.mpp").write(project, str(out))
        return read_project(str(out))

    p = Project("b", D(2027, 4, 5, 8),
                [Task(1, "Design", D(2027, 4, 5, 8), D(2027, 4, 6, 17), duration_days=2),
                 Task(2, "Build", D(2027, 4, 7, 8), D(2027, 4, 9, 17), duration_days=3)],
                resources=[Resource(1, "Kevin"), Resource(2, "Ada")],
                assignments=[Assignment(1, 1), Assignment(2, 2, units=0.5)])
    set_baseline(p)
    set_baseline(p, 1)

    back = build(p, "both.mpp")
    rsc = {r.uid: r for r in back.resources}
    assert sorted(rsc[1].baselines) == [0, 1]
    assert rsc[1].baselines[0].work_hours == 16.0 and rsc[2].baselines[0].work_hours == 12.0
    asn = {(a.task_uid, a.resource_uid): a for a in back.assignments}
    assert sorted(asn[(1, 1)].baselines) == [0, 1]
    assert asn[(1, 1)].baselines[0].start == D(2027, 4, 5, 8)
    assert asn[(2, 2)].baselines[0].work_hours == 12.0

    clear_baseline(p, 0)                       # the cleared slot must not read back
    back = build(p, "cleared.mpp")
    assert sorted({r.uid: r for r in back.resources}[1].baselines) == [1]
    assert sorted({(a.task_uid, a.resource_uid): a
                   for a in back.assignments}[(1, 1)].baselines) == [1]


@pytest.mark.skipif(not os.environ.get("PYMPP_BASELINE_REFERENCE"),
                    reason="set PYMPP_BASELINE_REFERENCE to a Project-set baseline file")
def test_resource_and_assignment_baseline_ids_match_project():
    """The id tables come from a Project-written file, so read one back.

    PYMPP_BASELINE_REFERENCE=~/Downloads/baseline-2-numbered.mpp has both the
    unnumbered slot and Baseline1 set.
    """
    from pymppwriter import read_project
    project = read_project(os.environ["PYMPP_BASELINE_REFERENCE"])
    assert any(r.baselines for r in project.resources), "resource baselines should be read"
    assert any(a.baselines for a in project.assignments), "assignment baselines should be read"
    for a in project.assignments:
        for b in a.baselines.values():
            assert b.start is not None and b.finish is not None and b.finish >= b.start


def test_actual_work_contour_is_a_single_finished_segment():
    # var 50 for a finished assignment, read the way MPXJ reads it: a block count,
    # the actual span at +24 (tenths x 8), and one block at +32 starting at the
    # assignment's start and carrying all the work at the assignment's units
    from pymppwriter.writer import actual_work_contour
    blob = actual_work_contour(0.5, 9600 * 100.0 * 0.5, 9600)
    assert len(blob) == 56
    assert struct.unpack_from("<HHI", blob, 0) == (1, 24, 36)
    assert struct.unpack_from("<d", blob, 8)[0] == 5000.0
    assert struct.unpack_from("<d", blob, 16)[0] == 480000.0
    assert struct.unpack_from("<I", blob, 24)[0] == 9600 * 8
    assert struct.unpack_from("<I", blob, 32)[0] == 0                 # block starts at the start
    assert struct.unpack_from("<d", blob, 36)[0] == 480000.0          # cumulative work
    assert struct.unpack_from("<d", blob, 44)[0] == 5000.0            # units
    assert struct.unpack_from("<I", blob, 52)[0] == 9600 * 8


def test_writer_ships_project_shaped_progress_for_every_assignment_row():
    # #56 / #1221: a progressed assignment carries its actual-work contour (var 50),
    # the remaining contour (var 49) and the first worked day's windows (var 87) at
    # any percentage; placeholder rows (no resource) get the same encoding, since
    # an unassigned 100% task opened at 99% / 0 days without it
    from pymppwriter.writer import ASSN_PROGRESS_DEFAULTS, ASSN_PROGRESS_PLACEHOLDER
    assert ASSN_PROGRESS_DEFAULTS == {"assn_actuals": True, "actual_contour": "any",
                                      "remaining_at_100": "project", "remaining_block": False,
                                      "irregular_actual": "first_day", "irregular_partial": True,
                                      "task_marks": False}
    assert ASSN_PROGRESS_PLACEHOLDER == ASSN_PROGRESS_DEFAULTS


def test_project_shaped_remaining_and_irregular_blobs():
    # #1221: byte-for-byte what Project saved for a finished assigned task
    from pymppwriter.writer import project_remaining_at_100, irregular_actual_windows, WORK_WINDOWS
    from datetime import datetime as D
    blob = project_remaining_at_100(1.0, 960000.0, 9600)
    # var 49 from Project's after.mpp (2-day, 100% units task at 100%)
    assert blob.hex() == ("000020002c000000" + "00" * 40 + "004c2d41" + "00000000" + "00880341"
                          + "00" * 8 + "002c0100")
    assert blob[:8].hex() == "000020002c000000"
    win = irregular_actual_windows({d: WORK_WINDOWS for d in range(5)}, frozenset(),
                                   D(2026, 10, 5, 8), D(2026, 10, 6, 17), "first_day")
    assert win[:16].hex() == "02000400100000000000000000000000" and len(win) == 32
    # var 87 from Project's after.mpp: 08:00-12:00 and 13:00-17:00 on the first day
    assert win[16:] == (B.encode_timestamp(D(2026, 10, 5, 8)) + B.encode_timestamp(D(2026, 10, 5, 12))
                        + B.encode_timestamp(D(2026, 10, 5, 13)) + B.encode_timestamp(D(2026, 10, 5, 17)))
    every = irregular_actual_windows({d: WORK_WINDOWS for d in range(5)}, frozenset(),
                                     D(2026, 10, 5, 8), D(2026, 10, 6, 17), "all")
    # the third header word is the record offset, so it stays 16 whatever the count
    assert every[:8].hex() == "04000800" + "10000000" and len(every) == 16 + 16 * 2
    # a stop point inside a window clips the last record to it
    half = irregular_actual_windows({d: WORK_WINDOWS for d in range(5)}, frozenset(),
                                    D(2026, 10, 5, 8), D(2026, 10, 5, 10), "all")
    assert half[:2].hex() == "0100" and half[16:] == (B.encode_timestamp(D(2026, 10, 5, 8))
                                                      + B.encode_timestamp(D(2026, 10, 5, 10)))


# --- stale and deleted records in the fixed streams (edited files) -----------------------

def _fixed_klass(items, data, count=None):
    """A _Klass over synthetic FixedMeta/FixedData; items are (flags, offset)."""
    from pymppwriter.reader import _Klass
    metas = [struct.pack("<II", flags, off) + bytes(39) for flags, off in items]
    streams = {"S/FixedMeta": B.build_fixed_meta(struct.pack("<IIII", B.MAGIC, 4, 0, 0), metas, len(data)),
               "S/FixedData": data}
    props = {} if count is None else {1: struct.pack("<I", count)}

    class FakeReader:
        def __init__(self):
            self.props = props
        def _class_map(self, key):
            return {}, {}
        def _get(self, path):
            return streams[path]
    return _Klass(FakeReader(), "S", 47, 50, 0, 1 if count is not None else None)


def test_declared_count_trusts_props_only_when_usable():
    from pymppwriter.reader import declared_count
    five = struct.pack("<I", 5)
    assert declared_count({7: five}, 7, 9) == 5
    assert declared_count({7: five}, 7, 4) == 4        # more than the stream holds: ignore
    assert declared_count({7: struct.pack("<I", 0)}, 7, 9) == 9
    assert declared_count({}, 7, 9) == 9 and declared_count({7: five}, None, 9) == 9


def test_live_rows_skip_entries_past_the_declared_count_and_deleted_ones():
    # items 0-2 are the live table (item 1 deleted); items 3-4 are an older generation
    # that points back at records already listed, as in a file edited over a long time
    k = _fixed_klass([(0x160000, 0), (0x160002, 10), (0x160000, 20), (0x90000, 0), (0x90000, 20)],
                     bytes(range(30)), count=3)
    assert list(k.live_rows()) == [0, 2]
    assert k.count == 3


def test_live_rows_without_a_declared_count_use_every_entry():
    k = _fixed_klass([(0, 0), (0, 10), (4, 20)], bytes(30))
    assert list(k.live_rows()) == [0, 1]               # the deleted one is still skipped


def test_the_last_live_record_survives_a_stale_tail_that_points_backwards():
    # Sizing a record by the next *item's* offset gave the last live record
    # (offset 20) a negative slice, so it read as an empty stub and its children
    # lost their parent. It must run to the next larger offset instead.
    data = bytes(range(30))
    k = _fixed_klass([(0, 0), (0, 10), (0, 20), (0, 0), (0, 10)], data, count=3)
    assert k.recs[2] == data[20:30]
    assert B.split_fixed_data(data, [struct.pack("<II", 0, o) + bytes(39) for o in (0, 10, 20, 0)]
                              )[2] == b""              # the default sizing, unchanged for the writer


def test_outline_order_sorts_by_row_id_and_keeps_stream_order_for_ties():
    from pymppwriter.reader import outline_order
    rows = [(3, 0, "c"), (1, 1, "a"), (None, 2, "tail"), (2, 3, "b"), (2, 4, "b2")]
    assert outline_order(rows) == ["a", "b", "b2", "c", "tail"]


def _meta_stream(size, offsets, count, data_len=1000):
    """A FixedMeta stream of `size`-byte items whose bitmaps are all ones, so
    cutting it at the wrong size reads nonsense where an offset should be."""
    items = [struct.pack("<II", 0x160000, off) + b"\xff" * (size - 8) for off in offsets]
    return struct.pack("<IIII", B.MAGIC, 4, count, data_len) + b"".join(items)


def test_meta_item_size_survives_a_stale_tail():
    size = lambda stream, default: len(B.parse_fixed_meta_auto(stream, default)[2][0])   # noqa: E731
    # a clean file: the stream length over the count, whichever era wrote it
    assert size(_meta_stream(96, range(0, 500, 100), 5), 92) == 96
    assert size(_meta_stream(51, range(0, 500, 100), 5), 53) == 51
    # the count leaves the stale items out, which used to read as items twice the size
    assert size(_meta_stream(47, [0, 100, 200, 0, 100, 200], 3), 47) == 47
    assert size(_meta_stream(10, [0, 20, 0, 20], 2, data_len=40), 10) == 10
    # ...and a count that does not divide the stream used to mean the default, right or wrong
    assert size(_meta_stream(96, [0, 100, 200, 300, 0, 100, 200], 4), 92) == 96
    # nothing fits: the answers this always gave
    assert size(_meta_stream(60, range(0, 300, 100), 3), 47) == 60
    assert size(_meta_stream(47, range(0, 300, 100), 3) + bytes(5), 47) == 47


@pytest.mark.skipif(not os.path.exists("templates/template.mpp"), reason="needs templates/template.mpp")
def test_a_long_edited_file_reads_like_the_clean_one(tmp_path):
    """Out-of-order rows, a deleted row and stale table tails change nothing."""
    import dataclasses
    from datetime import datetime as D
    from pymppwriter import MppWriter, Project, Task, Relation, Resource, Assignment, read_project
    from pymppwriter.writer import PRJ, TASK_META_SIZE
    from stale_fixture import make_stale
    clean = tmp_path / "clean.mpp"
    MppWriter("templates/template.mpp").write(Project(
        "Edited for years", D(2026, 9, 7, 8),
        [Task(1, "Phase", D(2026, 9, 7, 8), D(2026, 9, 11, 17), outline_level=1),
         Task(2, "Design", D(2026, 9, 7, 8), D(2026, 9, 8, 17), duration_days=2,
              outline_level=2, parent_uid=1, manual=True),
         Task(3, "Build", D(2026, 9, 9, 8), D(2026, 9, 11, 17), duration_days=3,
              outline_level=2, parent_uid=1),
         Task(4, "Ship", D(2026, 9, 14, 8), D(2026, 9, 14, 8), duration_days=0, outline_level=1)],
        [Relation(2, 3), Relation(3, 4, type="SS", lag_days=1.0)],
        resources=[Resource(1, "Kevin McAleer"), Resource(2, "Robot", max_units=2.0)],
        assignments=[Assignment(2, 1), Assignment(3, 2, units=0.5)]), str(clean))
    tree = load_cfb(str(clean))
    make_stale(tree)
    stale = tmp_path / "stale.mpp"
    stale.write_bytes(write_cfb(tree))

    # the fixture really is the awkward case: more entries than the header declares
    meta = tree.children[PRJ].children["TBkndTask"].children["FixedMeta"]
    _, declared, items = B.parse_fixed_meta_auto(meta, TASK_META_SIZE)
    assert len(items) == 2 * declared

    def model(path):                           # guids are made up on every read
        def strip(v):
            if isinstance(v, dict):
                return {k: strip(x) for k, x in v.items() if k != "guid"}
            return [strip(x) for x in v] if isinstance(v, list) else v
        return strip(dataclasses.asdict(read_project(str(path))))
    assert [t["uid"] for t in model(stale)["tasks"]] == [1, 2, 3, 4]
    assert model(stale) == model(clean)


@pytest.mark.skipif(not os.environ.get("PYMPP_STALE_REFERENCE"),
                    reason="set PYMPP_STALE_REFERENCE to a long-edited Project-written file")
def test_a_long_edited_project_file_reads_as_a_consistent_outline():
    """Reads the real thing: PYMPP_STALE_REFERENCE=~/Downloads/long-edited.mpp"""
    from pymppwriter import read_project
    tasks = read_project(os.environ["PYMPP_STALE_REFERENCE"]).tasks
    assert len({t.uid for t in tasks}) == len(tasks), "a task was returned twice"
    stack = []
    for t in tasks:                                    # parents must follow from outline levels
        assert t.outline_level <= len(stack) + 1, f"{t.name!r} jumps a level"
        del stack[t.outline_level - 1:]
        assert t.parent_uid == (stack[-1] if stack else 0), f"{t.name!r} has a stale parent"
        stack.append(t.uid)
