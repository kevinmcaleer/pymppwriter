# MPP14 format notes (dirty-room output)

Derived from: the public [MS-CFB] spec, the LGPL MPXJ reader's observable behaviour,
and byte-diffing of MPP14 files. No proprietary code was consulted.

## Container
OLE2 / MS-CFB v3: 512-byte sectors, 64-byte mini sectors, 4096-byte mini-stream cutoff.
Root entry CLSID = `74B78F3A-C8C8-11D1-BE11-00C04FB6FAF1` (Project). Project detects the
file by this CLSID + the `Props14` stream, not by extension.

```
\x01CompObj, \x05SummaryInformation (title/author), \x05DocumentSummaryInformation
Props14                      version header (492 bytes)
   114/                      "project" storage  (name is 3 spaces + 114)
   114/Props                 project properties (~85 KB) incl. FIELD MAPS (see below)
   114/TBkndTask/            tasks
   114/TBkndRsc/             resources
   114/TBkndAssn/            assignments
   114/TBkndCal/             calendars
   114/TBkndCons/            dependencies ("constraints" = links)
   114/TBkndOutlCode/        outline codes / lookup tables
   214/                      "view" storage: CV_iew, CTable, CFilter, CGrouping, CEdl, CReport, CMap, CUdm, CCommandBar, CVba, Props
```
Each `TBknd*` storage holds the same six streams:
`FixedMeta`, `FixedData`, `Fixed2Meta`, `Fixed2Data`, `VarMeta`, `Var2Data` (+ optional `Props`).

## Props stream
16-byte header: `uint32 (streamLen-4), uint32 (streamLen-4), uint32 unk, uint16 entryCount, uint16 unk`.
**Both size dwords must be updated when any entry changes length** — Project rejects the file otherwise.
Entries: `uint32 size, uint32 key, uint32 typeCode, bytes[size]`, 2-byte aligned. typeCode (0/2/4/9 observed)
**must be preserved** — Project rejects the file if it is zeroed. Type-0 strings are UTF-16LE + **4** NUL bytes.
Keys of interest:

| key       | meaning |
|-----------|---------|
| 131092    | TASK_FIELD_MAP (977 × 28-byte entries) |
| 131093    | RESOURCE_FIELD_MAP |
| 131094    | RELATION_FIELD_MAP |
| 131095    | ASSIGNMENT_FIELD_MAP |
| 16777217  | task record count (uint32, incl. deleted-task stubs and the uid-0 summary) |
| 16777218  | resource record count |
| 16777220  | assignment record count |
| 16777221  | relation record count |
| 37748738  | PROJECT_START_DATE (4-byte timestamp) |
| 37748744  | TITLE |

**The record counts must match the streams**: Project sizes its tables from them on load and
silently drops records beyond the count (verified in Project M365 — the last task vanished
while the count was one short).

## Field map entry (28 bytes)
`+0 uint32 mask | +4 uint16 fixedOffset (65535 = not in fixed) | +6 byte varKey | +12 uint32 nativeFieldId | +20 uint16 category`

Native field ID = `0x0B40xxxx` (task), `0x0C40xxxx` (resource), `0x0F40xxxx` (assignment); low 16 bits index
`native_fields.json`. Category: `02` uint16, `03` int32, `05` double, `13` timestamp, `48` GUID, `65` double (work/cost),
`0B`/`64` = boolean stored as a bit in FixedMeta/Fixed2Meta (mask column), `08` string (in Var2Data).
A drop in fixedOffset marks the switch from FixedData (block 0) to Fixed2Data (block 1).
**The writer reads the template's own field map, so offsets are never hard-coded.**

## Fixed blocks
`FixedMeta`: `uint32 magic 0xFADFADBA, uint32 4, uint32 itemCount, uint32 fixedDataByteLen` then
itemCount × N-byte items. **Both count and data-length dwords must be updated** when records change.
Item bytes +4..+8 = uint32 offset of the record in `FixedData`.
Item sizes vary by Project vintage — derive them from `(streamLen - 16) / itemCount` (exact division;
fall back to defaults when trailing slack makes it inexact). 2010-era: task 47 / 92 (meta2),
resource 37 / 50, assignment 34 / 53, relation 10 / **9**, calendar 10 / 9. M365: task Fixed2Meta
**96**, resource Fixed2Meta **51**, calendar Fixed2Meta **10**; the rest unchanged
(the 9-byte relation meta2 item is offset dword + one trailing byte, 0x07 observed).
`FixedData` is the concatenation of records; record size = next offset − this offset.

**Stale and deleted entries in a long-edited file.** The meta stream can be longer than the table:
the `itemCount` header dword and Props key 16777217 (tasks; 16777218 resources, 16777220
assignments, 16777221 relations) both give the number of live items, and Project ignores the rest.
The extra items at the end are an earlier generation of the table — they repeat records already listed
(same offset, same UID, different meta bits) and their offsets run *backwards*, so "next item's offset"
is no longer a record's end; use the next larger offset (`split_fixed_data(..., by_offset=True)`).
Inside the live range, an item whose flags dword has any of its **low 16 bits set** (0x2, 0x4, 0x6
observed; live items have byte 2 only) is a deleted row: it keeps its old data — empty name, parent 0
or a stale parent, an ID that a live row also has — and a deleted task's assignment rows carry
resource UID −65535. Records are listed in creation order, not row order; the task `ID` field is the
row number, and outline levels/parents only make sense in that order. Seen in two Project-saved files
of 83 and 2,377 task entries (10 and 11 repeated UIDs); both read as consistent outlines once the rules above are applied.
Because the header count leaves the stale items out, stream length ÷ count is not the item size in
such a file (it is not a whole number, or it is a whole number that is wrong), so
`parse_fixed_meta_auto` checks a derived size against the offsets it produces and otherwise takes
the size nearest the default that cuts the stream into whole items pointing inside FixedData. That
rule follows from the layout above and is exercised on a synthetic file (`tests/stale_fixture.py`
gives a clean file out-of-order rows, a deleted row and stale tails); it has not yet been checked
against a Project-written file whose counts happen to divide.

**Meta item bitmap** (the bytes after the offset dword): one bit per TASK_FIELD_MAP *entry*,
little-endian bit order, indexed by the entry's position in the field map. The task FixedMeta item
carries entries 0..311 ((47−8)×8), Fixed2Meta continues at 312. Boolean fields (category 0x0B/0x64 —
MILESTONE, SUMMARY, ESTIMATED, TASK_MODE, FLAG1-20…) store their **value** in their entry's bit; for
value fields the bit appears to mark the field as populated. Verified on three Project-written files
(entry order differs per file — Project reorders the field map — and the bits follow the entries:
e.g. NAME was entry 100 with bit 100 set in all files; SUMMARY at entry 10/35 matched summary rows;
MILESTONE at entry 5/17 matched milestone rows). Because entry order is file-specific, bit positions
must be derived from the file's own field map, never hard-coded.
Meta item bytes +0..+4: unknown flags (byte 2 varies per file: 0x0A–0x17 observed); cloned verbatim.

Task record (block 0, 206 bytes in the reference) — key offsets from the field map (file-specific;
heavily edited files lay these out differently):
`0 UID, 4 ID, 8 EarlyFinish, 12 LateStart, 24 FreeSlack, 36 ParentUID, 40 OutlineLevel(u16), 42 Duration,
46 ActualDurationUnits, 48 ActualDuration, 52 RemainingDuration, 56 ConstraintType, 64 Start, 68 Finish,
72 ActualStart, 80 ConstraintDate, 88 Priority, 94 Type, 98 Created, 106 EarlyStart, 110 LateFinish,
126 Work(double), 150 Cost(double)`.
The units word at +46 (ACTUAL_DURATION_UNITS): unit code 3 min / 5 h / 7 d / 9 w / 11 mo, +0x20 =
estimated (the "?" suffix); summary rows carry 0x15 instead of a unit code.
Block 1 (64 bytes): `0 GUID, 16 double position, 24 ParentGUID, 50 Start(rollup), 54 Finish(rollup),
58 ManualDuration, 62 ManualDurationUnits`. Summary/milestone/estimated flags are meta bitmap bits
(see above), not Fixed2Data bytes.
Manual vs auto scheduling: the flag M365 Project actually reads is **native id 1408's** bitmap bit
(1 = manually scheduled); the classic id 1280 "TASK_MODE" bit stays set in both modes. Auto tasks
carry -1/null in the block-1 manual start/finish/duration fields. M365 templates default new tasks
to manually scheduled, so a writer must clear 1408's bit explicitly. ESTIMATED (396) has no entry in
M365 field maps — the estimated flag lives in the units word alone there.
Deleted tasks are 16-byte stubs (`UID 0xFFFF0000+n`) kept at the front of the block.

## Var blocks
`VarMeta`: 24-byte header (`magic, 0, entryCount, 0, 0, var2DataSize`) then 12-byte entries `uint32 uid, uint32 offset, uint16 fieldLo, uint16 fieldHi`
where fieldHi is the class prefix (**0x0B40 tasks**, 0x0C40 resources, 0x0F40 assignments) — Project ignores the entry
(names vanish) if this is 0. Entries are sorted by (uid, field).
`Var2Data`: at each offset `uint32 size, bytes[size]`. Strings are UTF-16LE, NUL-terminated. Task name key = 14.
Project writes 10 var entries per task (baseline/deliverable placeholders); the writer clones them.

## Primitives
* Timestamp (4 bytes): `uint16 tenthsOfMinute, uint16 daysSince1983-12-31`; `FFFFFFFF` = null.
* Duration: int32 in tenths of a minute (1 day = 4800). Unit codes: 3 min, 5 h, 7 d, 9 w, 11 mo (+1 = elapsed).
* Work: double in **thousandths of a minute** (1 day = 480000.0) — task and assignment records alike
  (verified against a Project-saved file; an earlier note claiming tenths was wrong). Cost: double.
* Percent-style values (max units, assignment units): double, 10000.0 = 100%.
* GUID: 16 bytes little-endian (Python `uuid.bytes_le`).

## Dependencies (TBkndCons)
FixedData record 20 bytes: `uint32 uid, uint32 predUID, uint32 succUID, uint16 type (0 FF,1 FS,2 SF,3 SS), uint16 lagUnits, int32 lag`.
Fixed2Data record 48 bytes: `GUID link, GUID pred, GUID succ`.

## Resources (TBkndRsc)
Layout from RESOURCE_FIELD_MAP (native class 0x0C40). Record ~188 bytes; key fields:
`0 UNIQUE_ID, 4 ID, 44 MAX_UNITS (double, 10000.0 = 100%), 28 STANDARD_RATE (double)`, plus the work/cost
doubles; block 1 (40 bytes): `0 GUID, 16 double position (row order, uid 0 = 1.0), 24 CALENDAR_GUID`.
Field id 56 (int32 at +16) = the uid of the resource's calendar record in TBkndCal.
Name (id 1), initials (2), email (35) are Var2Data strings keyed by native id.
Every project — even a blank one — contains 3 deleted stubs plus a full-size **uid-0 "Unassigned"
resource record**, which is the writer's prototype. A resource's GUID, its CALENDAR_GUID and its
calendar record's GUID are all the same GUID.

## Assignments (TBkndAssn)
Layout from ASSIGNMENT_FIELD_MAP (0x0F40). FixedData record 110 bytes:
`0 UNIQUE_ID, 4 TASK_UNIQUE_ID, 8 RESOURCE_UNIQUE_ID (int32; 0xFFFF0001 = unassigned), 12 Start, 16 Finish,
20 Resume, 36 Stop, 46 ASSIGNMENT_UNITS (double, 10000.0 = 100%), 54 WORK (double, minutes × 1000 =
duration tenths × 100), 70 REGULAR_WORK, 78 REMAINING_WORK`.
Fixed2Data record 48 bytes: `GUID assignment, GUID task, GUID resource` — the join keys Project uses.
Meta item sizes 34 / 53. **Project schedules an assigned task from its assignment records** (joined by
task unique id), *not* from the task's own duration/work fields — which is why the template's phantom
unassigned records (one per task, all 1 day) must never be cloned unpatched. On save Project recreates
one phantom (resource uid 0xFFFF0001, units 100%, work = task duration × 100) per unassigned task, and
an all-zero assignment uid 1 for the project summary; omitting them is tolerated.
Var entries per assignment: keys 16, 32 (baseline work/cost), 146, 147 (baseline start/finish),
267, 665, 634 = creation timestamp, and **49 = the planned-work contour Project actually schedules
from**: `+8 double = units × 16` (160000.0 at 100%), `+16 double = total work (milli-minutes)`,
`+24 uint32 = elapsed assignment duration in tenths × 8`, `+32 uint32 = contour block count (1)`.
Getting +24 wrong (e.g. work×0.08, which coincides at 100% units) makes Project display and reschedule
the task to the wrong duration.

## Calendars (TBkndCal)
FixedData: 16-byte deleted stubs, then 12-byte records of three int32 columns: calendar uid, base
calendar uid, owning resource uid (-1s — or 0 for the base column in fresh M365 files — for a base
calendar like Standard). **Column order varies by Project version** — (uid, base, resource) in
2010-era files, (base, resource, uid) in M365 files — so detect it from the uid-0 resource's calendar
row: its three values (its own calendar uid from the resource record's CALENDAR_UID field, the
Standard uid, and resource uid 0) are distinct and identify every column.
Fixed2Data record 48 bytes: `GUID calendar (= the owning resource's GUID), GUID calendar again, GUID of
the base calendar` (zeros for Standard's own row beyond the first). Meta items 10 / 9-10 bytes.
Each resource needs its own calendar record (base = Standard); new base calendars use -1 for both the
base and resource columns.

Var2Data per calendar: **key 1 = name** (UTF-16), **key 8 = the definition blob**. A calendar with no
blob uses Project's built-in defaults (Mon-Fri 08:00-12:00, 13:00-17:00). Blob layout (the dialect
Project M365 writes and reads; an older form using day type 2 for working days is readable by MPXJ
but **ignored by Project**):
* 7 × 60-byte day blocks, **Sunday first**: `uint16 dayType (1 = default, 0 = explicit — working vs
  non-working decided by the range count), uint16 rangeCount, uint32 total working tenths at +4`,
  range start times as uint16 tenths-of-a-minute from midnight at +8 (stride 2), range durations as
  uint32 tenths at +20 (stride 4) and cumulative durations at +40. Up to 5 ranges.
* then optionally `uint32 exceptionCount` and per exception: a 92-byte record — `uint16 fromDay,
  uint16 toDay` (days since 1983-12-31), `uint16 dayCount`, recurrence dwords `1, 0, 1, 0x4000` at
  +72 (zeroes make readers reject the exception), `uint32 nameByteLen` at +88 — followed by the
  UTF-16 name, zero-padded so the next record starts 4-byte aligned, with 4 closing zero bytes after
  the last. Exceptions are sorted by date; only non-working exceptions are understood so far.

**Three gates decide whether Project reads a base calendar's blob at all** (each was found the hard
way; without any one of them the file opens but shows default working time):
1. the record's meta item: flags byte 2 = the record's var entry count, and the trailing byte must
   carry the has-data flag — **0x80 in 2010-era metas, 0x40 in M365 ones** (name-plus-data is 0xCF
   in both, so OR 0xC0);
2. Props key 65539 (0x10003) = the TBkndCal Var2Data byte length — Project truncates its var-data
   read at the declared length (keys 65537/65538/65540 do the same for tasks/resources/assignments);
3. Props key 8388609 (0x800001) = count of base calendars with custom working time (resource-calendar
   blobs load regardless of it).
The default project calendar is referenced **by name** in Props key 37748750 (UTF-16 + 4 NUL).
A task's calendar is CALENDAR_UNIQUE_ID (native id 401, int32) in its fixed record plus the presence
bit; -1/absent = project default. Props key 37753736 (0x2401388) holds a static 420-byte default-week
definition (identical in every file observed; not where edits go).

## Verified against Microsoft Project (M365, Sep 2026)
Container writer, task records, hierarchy, FS links, Props start date and title all open cleanly by double-click.
Durations verified correct, including display units (days/weeks), the estimated "?" flag, 0-day milestones and
working-time summary rollups.

The "every task shows 1 day?" defect had three causes, found by A/B tests in Project:
1. **Phantom assignments**: the template's TBkndAssn records (one per template task, 1 day of work each) are
   joined to tasks by task unique id, and Project overrides the task's duration from the assignment. MPXJ
   ignores them, which is why the MPXJ oracle always read the written durations correctly while Project did
   not. The writer now empties TBkndAssn.
2. **Stale record counts** in Props (see table above) made Project drop task records beyond the template's
   count and load the template's relation/assignment counts.
3. The units word / estimated flag and the boolean meta-bitmap bits (milestone/summary/estimated) had to be
   written per task — Project honours them exactly as described above.

## Project properties and document metadata
Props stream keys: 0x2400002 project start, **0x2400003 project finish**, 0x2400006 creation date,
0x2400007 last-saved date, **0x2400045 status date** (0xFFFFFFFF = NA; located by fuzzing every NA
key with distinct timestamps and reading the result back), 0x2400010 currency symbol and 0x24013BB
currency code (UTF-16 short strings), 37748750 default calendar name.
**0x24000AE (2010-era only)** holds legacy next-unique-id counters; stale values make Project
renumber task uids on open (observed: uid 10 → 7), and M365 deletes the key on save — so the writer
drops it. M365 files carry no next-uid counters at all: Project derives them from the loaded records.
Document metadata lives in the root `\x05SummaryInformation` property set (MS-OLEPS, VT_LPSTR
cp1252): pid 2 title, 3 subject, 4 author, 5 keywords, 6 comments, 8 last author, 12/13 created/saved
FILETIMEs — and `\x05DocumentSummaryInformation` section 0: pid 14 manager, 15 company, 2 category.
`Props14` (root stream) is the provenance/version block: length-prefixed UTF-16 entries with the
creating and saving application versions ("16,0,20326,20112" = M365; "14,0,4751,1000" = Project
2010), the username and the original file title. Kept verbatim from the template — it is what
declares the file's era, which several structures' dialects key off.

## Round-trip fidelity
Two engine behaviours matter when Project recalculates an opened file:
* an auto-scheduled ASAP task snaps back to its earliest date, so the writer pins declared starts
  with a Start-No-Earlier-Than constraint — the same thing Project does when a user types a start
  date. Only dates the links do not already produce are pinned: `link_driven_start()` works out
  where each predecessor puts its successor (FS to the next working moment after the finish, or
  onto the finish itself for a zero-duration milestone; SS to the predecessor's start; FF and SF
  drive the finish, not the start), and a task sitting exactly there is left ASAP so the plan stays
  link-driven the way a hand-built one is;
* the unmapped relation-record trailer moved between eras: 2010 files use `type@12, lagUnits@14,
  lag@16`, M365 files `type@12, lag@14, lagUnits@18` (writing the 2010 shape into an M365 file put
  the units code 7 into the lag field = 42-second successor slips). The era is detected from the
  relation field map (native id 9 at offset 0 = 2010).
Three more came out of the first full golden round (a file exercising every feature, resaved in
Project M365):
* **task starts must be working moments.** A start of 12:00 (the end of the morning window) or the
  end of a half day is not a start Project accepts — it rolls the task on to 13:00 or the next
  morning. `next_working_moment()` normalises link-derived starts, and a declared start in
  non-working time raises a `ScheduleWarning`.
* **progress marks are an era pair.** M365 keeps the task's own start in native 387 and the working
  moment before it in native 1255; 2010-era files map only 387, holding that earlier moment.
  Summary rows carry neither. Cloning the template's values instead put the day the template was
  saved on every row.
* **an assignment's stop/resume follow the work.** Project's own files put `STOP`/`RESUME` (ids
  264/24) at the point work has reached — the finish on a completed assignment — where we left
  both at the task's start.
`scripts/roundtrip_check.py` compares a generated file against a Project-resaved copy through MPXJ
(tasks, resources, assignments; rows added in Project are allowed) — both findings above came out of
its first run. The Gantt scroll position is a timestamp inside `214/CV_iew/Var2Data` equal to the
template's project start; the writer retargets it to the new start so files open on the schedule.
Two disagreements with the scheduling engine are caught before Project sees them, as
`ScheduleWarning`s: a declared start *earlier* than the links allow (Project moves it on the next
recalculation — no constraint can hold a task before its predecessor), and a task calendar sharing
no working time with its assigned resources' calendars (Project opens with "Not enough common
working time" and schedules the task ignoring the resource calendar).
Templates of different Project vintages are handled by deriving meta item sizes from stream headers,
reading every layout from the file's own field maps, and era-detecting the calendar record columns,
calendar flag bits and the relation trailer; 2010-era and current M365 templates are round-trip
tested, and 2013-2021 files share the same MPP14 structures between those two points. Point the
suite at any other vintage with `PYMPP_TEMPLATES=/path/a.mpp:/path/b.mpp pytest`.

### Baselines live in var data
Setting a baseline in Project writes **variable-data entries**, not the fixed record fields — the 176
baseline entries in the task field map are almost all var, and the fixed ones stay empty in files
Project writes (only `BASELINE_FIXED_COST_ACCRUAL` carries a value, and it is a default present
before any baseline).

Per task, slot 0 (the unnumbered Baseline) is ids 43 start, 44 finish, 27 duration in tenths, 179
duration units, 1 work in milli-minutes, 6 cost, plus deliverable dates (1174/1175) and budget
work/cost (1176/1177) that Project leaves at NA. Slots 1-10 mirror those at their own ids — 482-492
for Baseline1 and so on, with an irregular stride (slot 6 jumps from 526 to 544), so the ids are
tabulated in `writer.py` rather than computed.

Assignments carry the same snapshot without a duration: 146 start, 147 finish, 16 work, 32 cost,
then a regular stride of 9 for the numbered slots (295/296/289/290 for Baseline1). **Resources carry
only work and cost** — Project writes no baseline start or finish on a resource — at 15 and 17, with
a stride of 10 (342/343 for Baseline1). The field map shows that stride in its own gaps: 344-349 and
354-359 are unused. Every baseline on all three classes also gets an unset budget work/cost pair
(task 1176/1177, resource 756/757, assignment 673/674, stepping by 4 for the numbered slots).

Alongside every baseline Project also writes deliverable dates (1174/1175, always NA) and budget
work/cost (1176/1177, its own "no value" double `8dedb5a0f7c6b0be`); this library writes them too, so
its baseline entries match Project's field for field apart from the timephased pair below.

Two entries per task (173, 174), two per resource (68, 69) and two per assignment (52
`RAW_TIMEPHASED_BASELINE_WORK`, 53 `RAW_TIMEPHASED_BASELINE_COST`) hold the timephased baseline, and
they are **the only ones Clear Baseline removes**: clearing leaves every scalar entry in place with
its dates at NA and its numbers at zero. `Props 0x2401395` records when the baseline was saved, and
goes back to NA on clear.

This library does not write the timephased pair, and that is a deliberate limit rather than an
omission: Project resaved a file of ours that had none and **did not add them**, while the baseline
columns, the "last saved on" menu entry and the variance columns were all correct. They hold the
*spread* of baseline work over time, which only the usage views show.

One baseline-related assignment entry is still unidentified: id 267, eight zero bytes on every row,
appears when a baseline is set. It is not written here, and Project's resave of a file without it did
not add it.

Because a resource baseline is two numbers and clearing zeroes them, a resource with nothing assigned
is indistinguishable from a cleared slot. `read_project()` reports a resource baseline only when it
is non-zero; the ambiguity is in the format, not the reader.

### An assignment row per leaf task
Project keeps one `TBkndAssn` record for **every leaf task**, not just the assigned ones: where nobody
is assigned it writes a placeholder with `RESOURCE_UNIQUE_ID = -65535` and the constant resource GUID
`788bcba08c2a6d4300000000000000ff`, plus var 667 (16 zero bytes) alongside the usual 49/634/665. The
placeholder carries the task's own duration as work, through the same formulas a real assignment uses
— a milestone's zeros are just its zero duration. Summary rows get nothing.

The template's copies of these records cannot be reused (Project joins them to tasks by unique id and
they override the task's duration), which is why an early version dropped them entirely; they have to
be regenerated per task instead.

### Files open on the template's row count (#74, fixed)
Every file this library wrote opened in Project showing only as many rows as the template had (three),
until the view was switched, at which point all rows appeared. The data was correct throughout — only the
first paint was wrong.

The cause is in the **view storage**, not the task or assignment tables. `   214/CEdl` holds one record per
sheet view that Project has painted (the template's "Gantt Chart" with the "Entry" table), a Props blob
(var type 6, high word `0x2040`) remembering the rows it last drew:

| key | contents |
|---|---|
| `0x26400035` | the visible rows as task uids, then a 12-byte trailer (`c0fd0f00 00000000 00000000`) |
| `0x2640003D` | row count `n`, then `n+1` pixel offsets (`0, 42, 84, …`), then `u16` row height, `u16` pane count, `u16 0`, and 30 bytes of timescale state per pane |
| `0x26400024` | the painted rows as uids, padded with `0xFFFFFFFF` to the number of row slots the window had |
| `0x26400017` | the table's columns as field ids (`0x0B40xxxx`) |
| `0x26400018`, `0x26400019` | the view and table names |
| `0x26400028` | the selected column |
| `0x26400031` | the file's path, written on save |

Project paints exactly the rows the cache lists, so a template saved with three tasks keeps painting rows
1–3 (with the new file's task names, since the uids coincide) until something forces the view to rebuild.
A resave of the same project rewrote the three lists to all eleven rows and bumped the class's Var2Data
length in `   214/Props` (`0x10007`; the view storage's Props gates each class's var read at the declared
length exactly as the `114` storage's `0x1000x` keys do — class 7 is CEdl, 1 CV_iew, 2 CFilter, 3 CTable).

The writer now rewrites those three entries for the tasks it writes (every task but the uid-0 project
summary, in ID order, at the template's row height) and updates the length gate. Templates without a
CEdl record are left alone.

Why the earlier bisection pointed at `TBkndAssn`: transplanting a Project-written assignment stream into
a generated file changes the assignment uids or var layout under the tasks, and Project then rebuilds the
whole schedule and its views on load, which repaints the rows as a side effect. The "fix" was Project's
repair path, not the assignment data. The `214` row of that table was wrong for the same reason in
reverse: a `214` storage taken from a resave of a *different* project lists that project's uids.

### Progress on assigned tasks
A task at 100% that has resource assignments does not survive a resave: Project keeps its dates but
recalculates the progress and shows the task at 99% with a zero duration. It reconciles a task's
actuals against its assignments' timephased data, and the assignment var entries are a pair — id 49
is native `RAW_TIMEPHASED_REMAINING_REGULAR_WORK`, id 50 `RAW_TIMEPHASED_ACTUAL_REGULAR_WORK` (which
we do not write).

Three verification rounds narrowed the 100% case without closing it:
* leaving 49 holding the full work and writing no 50 keeps the task's start and finish and loses
  only the percentage — the behaviour shipped before this fix, and the reason `ScheduleWarning`
  flags the 100% case;
* emptying 49 and writing 50 in Project's own shape (`<H count=1><H 24><I 36>`, then `+8` units
  x 10000, `+16` actual work in milli-minutes, `+24` actual duration in tenths x 8, repeated at
  `+36`, `+44`, `+52`; 56 bytes, structurally byte-identical to `DR&R.mpp`) makes Project accept
  100% — but it rewrites the blob's count word to 0 and collapses the task onto its start, so
  something outside the blob still tells it no work was done;
* partial progress (50%) was recorded as "round-trips exactly as written, with or without
  assignments" — **but that claim was only ever checked by reading the generated file back
  through MPXJ** (`scripts/mpxj_oracle.py`, i.e. Method 2 in CONTRIBUTING.md), never resaved in
  real Microsoft Project (Method 3). MPXJ takes the fixed `ACTUAL_WORK`/`REMAINING_WORK` fields at
  face value and never independently recomputes a schedule from var entry 49 the way Project's own
  engine does, so it could not have caught a mismatch between the two.

**The mismatch, found while investigating a downstream report (NoodlePlanner, Snakie#975) of a
single-assignment, `fixed_duration`, 53%-complete task triggering Project's "the resource is
assigned outside dates for task ... duration of this fixed duration task will change to accommodate
the resource assignment" dialog on open:** despite its name, the writer wrote the **full,
undiminished total work and duration** into var entry 49 regardless of `percent_complete` — at any
value from 1 to 99, not just 100. Meanwhile the fixed `ACTUAL_WORK`/`REMAINING_WORK` fields *were*
correctly scaled by the percentage, and `RESUME`/`STOP` correctly marked how far into the task work
had reached. So a 53%-complete assignment declared (fixed fields) "56.4 of 120 hours left, work
reached day 8" while simultaneously declaring (var 49, "Project schedules the assignment from this
blob" per the note above) "all 120 hours, over the full 15 days, still to do" — the task-level
progress and the assignment-level schedule flatly disagreeing. This reproduces at every percentage
in the 1-99 range and is independent of `task_type` (`fixed_duration`, `fixed_units` and
`fixed_work` all produce byte-identical var-49 contours, confirmed with `scripts/mpxj_oracle.py`
across `pct0`/`pct50`/`pct53`/`pct99`/`pct100` × all three types) — task_type only changes the
`TYPE` fixed field, nothing in the assignment math. The 53% case is not a distinct bug from the
documented 100% one; the whole 1-99% range has always shared the same contour-vs-fixed-fields
inconsistency the 100% case is the most visible instance of, and the "50% is fine" note above
described what MPXJ reported, not what Project's own reconciliation does with the file.

**Fix:** var entry 49 now holds `remaining` work and duration — `work * (100 - pct) / 100` and
`duration_tenths - round(duration_tenths * pct / 100)` — matching the same figures already computed
for `REMAINING_WORK` and the `RESUME`/`STOP` marks, instead of the task's full total. At 0% this is
unchanged (remaining == total, the case already known to round-trip), and the units field (`+8`)
is untouched — a resource's assigned units don't change with progress. Verified with
`scripts/mpxj_oracle.py` (dates, work, `getPercentageWorkComplete()`, `getActualWork()` and
`getRemainingWork()` all read back consistently across 0/50/53/99/100%, `fixed_duration`,
`fixed_units` and `fixed_work`) and by reading the raw var-49 bytes back out of the generated file
directly (`tests/test_core.py::test_writer_partial_progress_shrinks_the_planned_work_contour`).
**This has not been confirmed against real Microsoft Project** (Method 3 in CONTRIBUTING.md was not
available for this change) — it removes a concrete, byte-level inconsistency that is a plausible
cause of the reported dialog, and MPXJ continues to read the file exactly as intended, but whether
it actually stops Project from offering to change the duration is unconfirmed until resaved in a
real copy of Project.

At 100%, this fix incidentally changes that case too: var 49 is now emptied (0 work, 0 duration,
count word still 1) *without* writing var 50 — a fourth variant, distinct from all three rounds
above (round one never emptied 49; round two emptied 49 but also added 50, and that combination is
what corrupted the file). Whether "empty 49 alone" avoids round two's corruption or reproduces
round one's 99% rollback is unknown without a real resave; the `ScheduleWarning` on a 100%-complete
assigned task is left in place until that is checked.

**Checked since (0.4.1, opened in Project M365): it reproduces round one** — a 100%-complete
assigned task still shows 99%. So emptying 49 is not enough on its own, and together with round
two (49 emptied *plus* a 50 contour: 100% accepted, finish lost) it points outside the two blobs.
The strongest untested candidate is the assignment's own fixed fields: we have never written its
`ACTUAL_START` (22), `ACTUAL_FINISH` (23) or `PERCENT_WORK_COMPLETE` (43), only the task's. An
assignment with timephased actual work but no actual start is one Project could read as "not
started" — which would explain both round two's collapse onto the start and today's 99%.
`scripts/progress_variants.py build` writes the matrix that separates these (assignment actuals
with and without the 50 contour, and three shapes of 49 at 100%) behind private writer switches
that default to the shipped encoding; `scripts/progress_variants.py dump` prints a file's
assignment fields and contours in full, for comparing against an assignment Project itself
marked complete.

**Shipped since: variant C is the default.** A real assignment now carries its own
`ACTUAL_START` and `PERCENT_WORK_COMPLETE` at any progress, plus `ACTUAL_FINISH` at 100%. A finished
one also gets the var 50 actual-work contour, and its var 49 is emptied (count word 1). This is the
full shape Project writes for a completed assignment. Round two lacked only the assignment actuals,
and that gap explains its collapse onto the start. Placeholder rows (no resource) keep the 0.4.1
encoding, because an unassigned 100% task already round-trips. The pick has **not** been confirmed
by a Project resave, so the `ScheduleWarning` stays. If C still shows 99%, `progress_variants.py
build` still writes A (0.4.1) and B, D, E and F for comparison.

**Checked in Project (M365, #1221): variant C still showed 99% / 0 days.** A before/after pair
Project saved itself (one 2-day task, one resource, 0% then 100%) showed three things we never
wrote, and a matrix of six files (G-L, `progress_variants.py build`) isolated them:

* **var 49 at 100%** is not "emptied, count 1": Project zeroes the header words and the leading
  block (+8..+31) and leaves the trailing block at +44 holding the full work, units x 16 and
  duration x 8 (`project_remaining_at_100`).
* **var 87 (`TIMEPHASED_ACTUAL_IRREGULAR_WORK`) is written alongside var 50**: a 16-byte header
  `<count><2 x count><16>` + 8 zero bytes, then `count` records of two 4-byte timestamps. Project
  wrote the two working windows of the *first* day only (08:00-12:00, 13:00-17:00) for the 2-day
  task. **This entry is what makes the difference**: with var 49/50 in Project's shapes but no
  var 87 (G) the task opened at 0 days; with var 87 listing the first day (H) it opened at 100%,
  2 days, correct finish; the same for finished tasks of 1, 3 (over a weekend) and 5 days. A
  var 87 listing every day (I) opened at 0 days, but that file's header carried `8 x count` in the
  third word, which only equals the record offset for two records, so the rule "first day only"
  is confirmed to work and "every day" is untested with a correct header.
* **Task fields 201 (a flag bit), 1250 (set to 1) and 1255 (cleared)** also change, but H works
  without them, so they are not written (`task_marks` keeps them available).

The same screenshots showed the two remaining failures, and MPXJ's reading of the blobs
(`TimephasedDataFactory`: the leading double at +16 of var 49 is the remaining work, the
20/28-byte records after +36 / +44 are the actual and remaining segments) explains both:
**Project rebuilds an assigned task's duration from the assignment's timephased blobs** -- the
actual segment in var 50 followed by the remaining segment in var 49 -- and then its percent
complete from the task's own actual duration against that rebuilt duration.

* A **50%-complete assigned task** opened at 100% with half its duration: var 50 was only written
  at 100%, so Project saw one day of remaining work and nothing done, rebuilt the assignment as
  one day from the start, and the task's one day of actual duration made that 100%.
* An **unassigned 100% task** opened at 99% / 0 days: its placeholder row kept the 0.4.1 encoding,
  an emptied var 49 and no var 50 at all, which is a zero-length assignment.

**Shipped now: every assignment row with progress, placeholder or not, carries var 50
with the work done so far over the elapsed duration, var 49 with the remainder, and var 87 with
the first worked day's windows**; at 100% var 49 takes Project's shape above. **All of it is
confirmed in Project** (round 5, `progress_variants.py round5`): R1, this encoding, opened every
task of a six-task file (unassigned 2-day 100%, unassigned 4-day 50%, assigned 2-day 50%, 4-day
50%, 4-day 25%, assigned 2-day 100%) at its written duration, dates and percentage. The other
three files say what each piece does: without var 87 on the partial rows (R2) the 50% tasks
opened at half their duration and the 25% one at 3 days / 17%; with var 87 listing *every* day
worked, header corrected (R3), the 100% tasks opened at 0 days and the 4-day 50% ones at 2 days,
so "the first day's windows only" is Project's rule, not an artefact of the earlier header bug;
filling var 49's trailing block as well (R4) changed nothing. The earlier P1-P3 files showed the
same for placeholder rows: var 49 + var 50 without var 87 (P1) opened at 0 days, with it (P2) at
the right duration, and the task-field changes (P3) made no difference. The `ScheduleWarning` on
a 100%-complete assigned task is gone.

The TypeScript port (`js/src/writer.ts`) received the same change; `js/test/writer.parity.test.ts`
compares its output against the Python writer byte for byte on a project that includes a 50%-complete
assigned task, and the two remain identical after the fix.

## Not yet handled
Resource rates and costs, material and cost resource types, per-resource working weeks (resource
calendars are written as copies of Standard), timephased work beyond the single actual and
remaining segments progress needs (see "Progress on assigned tasks" above), baselines, other
timephased data, and subprojects.
