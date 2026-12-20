"""FX6 (ILME-FX6) firmware 6.02: apply, or put back, the open-gate state in the camera's MEMORY.

  python fx6_apply.py apply    [--screen] [--alt-memory] [--no-meta] [--dry-run | --selftest] [--replug] [--movie-check]
  python fx6_apply.py putback  [--no-screen] [--dry-run | --selftest] [--replug]
  python fx6_apply.py screen | screen-putback  [--dry-run | --selftest] [--replug]

ONE USB SESSION (2026-11-29): every step of a run goes to the camera in ONE service session (one_session.py): one wait for the camera as a
USB drive, no unplugging between steps. An apply (and screen) starts that session with the kit's READ-ONLY check (check_readonly's
library): nothing is written unless it says VERDICT READY, so no separate check_readonly run is needed first. Each step is still the pinned
library, run by fx6_run.py's own per-library code; the session stops at the first step that does not end in DONE or NOTHING TO DO. Before
the camera, the whole plan runs on the simulated camera. The picture stays stopped for the whole session and restarts once, at the unplug,
with every step written. NOT RUN ON AN FX6 YET (it ran on an A7 IV and an FX2).
  --replug       the old way: each step in its own USB session, with an unplug and replug in between (and the newest saved
                 check_readonly must say READY first); the picture restarts after each step, as on the testers' FX6s
  --movie-check  after apply or screen: the closing read-only session, the debug dump (a second connection). Off by default.
  --dry-run / --selftest also run the whole plan as ONE simulated session (not with --replug).

The FX6 counterpart of fx3_apply.py: the FX3's open-gate state (which records a true 3840x2560 file of the whole sensor area on two
FX3s, 2026-11-24) ported to the FX6 6.02. The FX6's coprocessor software carries the FX3's imager code and tables at other addresses;
every design here is the FX3's (sensor and output size) or its FX6 counterpart (encoder, screen), checked against the FX6's own code in
emulation (modding/FX6_PORT.md).

RUN ON TWO FX6s (2026-11-25/26, repo issues 1 and 2). What they showed, and what changed here on 2026-11-26:
- The FX6 needs a memory step the FX3 does not: its output planes hold 3840 x 2304 (13,271,040 bytes at 1.5 bytes per pixel). Without it
  the output-size step stopped clips being written and locked USB (issue 1), or the last 256 rows repeated the top (issue 2). A tester
  found the fix and ran it: ten words of the camera's DmmCfg table (issue 2, Mininoob). It is step D16 here, and it goes first.
- With D16 first, then L5, L19, S16, L16, that FX6 recorded clean 3840x2560 XAVC-I 23.98p clips. The MXF header reads 3840x2560, 3:2.
- The LCD step S16 gave a broken preview on both cameras (jitter; the picture in three sections). It is now left out unless --screen is
  given. Without it the LCD shows the 3:2 picture stretched to 16:9: usable for framing, not for judging shapes.
- E95-311 (beeps, blinking record lamp; latched until power-off) comes with the SENSOR step, not the memory step: one FX6 showed it
  straight after L5 (picture black until the next step), the other after ~10 s of recording with L5 alone (no memory step at all), and
  again after the full apply with the memory variant R16 (2026-11-26, issue 1). Its source is not known. The FX6's own firmware never
  runs the sensor's full-height mode (only the stills mode 0xe011 uses it, and the FX6 has no stills), so this state is new to it.
- XAVC-L: with the variant R16 one FX6 crashed on REC and wrote no clip; the same camera with D16 (the default) recorded XAVC-L
  (6 s, 37 s) and XAVC-I (79 s) at 3840x2560, E95-311 showing throughout (2026-11-26, issue 1). R16 is withdrawn (no launcher).
- That run's clips have the top ~260 rows BLACK on half the frames, in a fixed 2-on-2-off pattern (two frames clean, two banded).
  Tester 2's clips (D16, L5, L19, S16, L16; 180 degrees, ISO 800) had no band in 72 consecutive frames. The cause is not known; what
  differs is the screen step and the camera's settings.

  apply    four steps (after the read-only check, in one USB session):
             D16  output-plane memory (dmm7slot_fx6_v1; --alt-memory: R16, dmm7slot_fx6_v2, withdrawn: XAVC-L crashed on REC with it)
             L5   sensor side (ogsq_fx6_v1)
             L19  encoder side (ogfile2560_xavc_fx6_v2: XAVC-I QFHD and XAVC-L QFHD 4:2:0 8-bit at 23.98p / 25p record 3840x2560 and the MXF
                  picture descriptor says 3840x2560, 3:2; NOT XAVC-L 4:2:2 10-bit. --no-meta: N19, the header keeps 3840x2160, 16:9)
             L16  output size (outsz2560_fx6_v1). Last: it needs the planes of D16 and the encoder of L19.
           --screen adds S16 (the LCD words) after them. With --movie-check, then one read-only session (the debug dump) after the
           picture has restarted.
           A step that finds its bytes already applied says NOTHING TO DO and counts as passed.
  putback  the reverse: S17, L17, L20, L6, D17 (--no-screen leaves out S17; on a camera without the screen step S17 says NOTHING TO DO).
           D17 puts back either memory variant. A cold boot (battery out for 10 seconds) also undoes everything.
  screen / screen-putback   only the screen step (S16) or its put back (S17).

The FX6 has no stills mode. During every USB session the camera's picture is stopped (on the A7S III and FX3, whose coprocessor
software this is, the sensor sleeps during a session and the picture is started afresh when it ends), so each step writes while the
picture is stopped, and the next unplug starts it with what was written. (In one session, the default since 2026-11-29: once, at the
end, with every step written.)

Rules it keeps:
- It writes only after the read-only check of this kit says VERDICT READY: in the same session (the default), or, with --replug, the
  newest saved check_readonly.
- It stops at the first step that does not end in DONE or NOTHING TO DO, and says what state that leaves.
- Each step is one pinned library; the runner (fx6_run.py) refuses any other bytes (in one session: each write must be that step's
  pinned library, in the planned order).
Nothing is written to a firmware file or to the camera's settings. What is written lives in the running camera's memory. A cold
boot (battery out for 10 seconds) removes it. On the A7S III the power switch removed it as well, so keep the FX6 switched on from
the first step to the last.
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "CT1_usb_first_contact"))
sys.path.insert(0, str(HERE))
import ct1_common as c  # noqa: E402
import fx6_run  # noqa: E402

FIRMWARE = fx6_run.FIRMWARE
# The order is the one that ran on an FX6 (repo issue 2): memory first, the output size last. The earlier order (L5, L16, L19) put the
# output size in before its planes and its encoder, which is what stopped clips being written in issue 1. The put back is the mirror.
STEPS = {
    "apply": ("D16", "L5", "L19", "L16"),
    "putback": ("L17", "L20", "L6", "D17"),
    "screen": ("S16",),
    "screen-putback": ("S17",),
    "fix": ("F16",),
    "fix-putback": ("F17",),
    # Wave 18 RAM-only suites (OFFLINE-EMULATED ONLY — not yet tested on physical hardware)
    "screen-v2": ("S16v2",),
    "screen-v2-putback": ("S17v2",),
    "playback": ("P29",),
    "playback-putback": ("P30",),
    "apply-v2": ("D16", "V5", "L19", "V19", "L16"),
    "putback-v2": ("L17", "V20", "L20", "V6", "D17"),
    "sq60": ("Q5", "Q19"),
    "sq60-putback": ("Q20", "Q6"),
    "apply-42k-6slot": ("M6D16", "L5", "M6L19", "M6L16"),
    "putback-42k-6slot": ("M6L17", "M6L20", "L6", "M6D17"),
    "apply-42k-5slot": ("M5D16", "L5", "M5L19", "M5L16"),
    "putback-42k-5slot": ("M5L17", "M5L20", "L6", "M5D17"),
}
E95 = ("This step puts the sensor in its full-height mode. On FX6s that has brought up E95-311 (beeps, blinking record lamp, the code stays",
       "until power-off): on one camera at once (picture black until the next step), on another only after the last step or ~10 s into a recording.",
       "If you see it: carry on with the next step. Do NOT pull the battery. Please note when it appeared and which Rec Format was set.")
RUNNER = HERE / "fx6_run.py"
LISTER = HERE.parent / "CT1_usb_first_contact" / "ct1_stage2_service.py"
SHOOT = ("the normal shooting screen (not playback, not a menu), Imager Scan Mode FF, Rec Format 3840x2160 (QFHD) at 23.98p "
         "in XAVC-I or XAVC-L 4:2:0 8-bit (NOT XAVC-L 4:2:2 10-bit), S&Q Motion off, Proxy Rec off")
USB = "connect the USB cable to this computer and, when the camera asks 'Connect USB Now?', choose Execute (Mass Storage)"


def say(text=""):
    print(text, flush=True)


def sessions():
    """Saved sessions of this kit, newest first: (folder, manifest)."""
    root = c.PRIVATE_ROOT
    out = []
    if root.is_dir():
        for folder in sorted((p for p in root.iterdir() if p.is_dir() and p.name.startswith("CT6_")), reverse=True):
            try:
                out.append((folder, json.loads((folder / "manifest.json").read_text(encoding="utf8"))))
            except (OSError, ValueError):
                continue
    return out


def last_check():
    """The newest saved read-only check of this kit that fetched a result: (folder name, ready?) or None. A check that stopped before the
    camera answered says nothing and is skipped. A check made with another kit (the FX3's fx3read, the A7S III's s3read) or with this kit's
    earlier helper does not count."""
    for folder, man in sessions():
        res = man.get("results", {})
        f = (res.get("ct6", {}).get("result") or {}).get("s3")
        if res.get("which") in ("check", "dump") and f:       # a dump makes every check the check makes, and gives the same verdict
            # this kit's helper version only: an earlier one (fx6read_v1) did not read the output-plane memory words
            current = fx6_run.LABELS[-1] + " " in f.get("header", "") and "ILME-FX6 6.02" in f.get("header", "")
            return folder.name, current and bool(f.get("ready")) and not f.get("identity_differs")
    return None


def last_result_sha():
    """The SHA-256 of the result the newest session fetched: the runner deletes a result left on the RAM disk only if it has this hash."""
    for _, man in sessions():
        try:
            return man["results"]["ct6"]["result"]["sha256"]
        except (KeyError, TypeError):
            continue
    return None


def usb_state():
    r = subprocess.run([sys.executable, "-I", "-B", str(LISTER), "--list"], capture_output=True, text=True, encoding="utf8", errors="replace", cwd=str(LISTER.parent))
    import re
    m = re.search(r"libusb sees: (\d+) Sony mass-storage device\(s\).*?, (\d+) Sony service device\(s\)", r.stdout)
    if not m:
        return "other"
    return "drive" if int(m.group(1)) == 1 and int(m.group(2)) == 0 else "service" if int(m.group(2)) else "other"


def wait_for_drive(first, timeout=600):
    asked, end = False, time.time() + timeout
    while usb_state() != "drive":
        if not asked:
            say()
            if first:
                say("The camera is not showing as a USB drive. Turn it on, set %s, then %s." % (SHOOT, USB))
            else:
                say(">>> Unplug the USB cable from the camera and plug it in again (choose Execute when it asks 'Connect USB Now?').")
                say(">>> Do NOT power the camera off or pull the battery: that would leave the steps half done.")
            say("Waiting for the camera (Ctrl+C to stop) ...")
            asked = True
        if time.time() > end:
            return False
        time.sleep(2)
    return True


def wait_for_replug(timeout=900):
    """Wait until the camera has been unplugged and shows up as a USB drive again. False on timeout."""
    end = time.time() + timeout
    while usb_state() != "other":                    # still plugged in, as a drive or in service mode
        if time.time() > end:
            return False
        time.sleep(1)
    while usb_state() != "drive":
        if time.time() > end:
            return False
        time.sleep(2)
    return True


def movie_session():
    """The closing read-only session (the debug dump): taken after the camera has restarted its picture with the patch."""
    say()
    say("=" * 78)
    say("One more session, and it only READS: the debug dump. It records what the camera ran after the apply (drive mode, sensor")
    say("registers, scaler) so the result can be checked.")
    say(">>> 1. Unplug the USB cable. The camera starts its picture again, now with the open-gate state.")
    say(">>> 2. Look at the LCD for five seconds (and point it at something with straight lines): what does it show?")
    say("       Write it down: the whole picture stretched sideways to fill the LCD (expected without the screen step) / the whole picture")
    say("       at 3:2 with black bars left and right (the screen step) / jitter, bands or anything else wrong / an error code (which one?).")
    say("       Do NOT press REC yet, even if an error code is showing: on one FX6 REC then crashed the camera before its dump was taken.")
    say(">>> 3. Plug the USB cable in again and choose Execute when the camera asks 'Connect USB Now?'.")
    say(">>> Do NOT switch the camera off: on the A7S III the power switch removed the patch.")
    say("Waiting for the unplug and the replug (Ctrl+C to stop; the patch stays applied either way) ...")
    if not wait_for_replug():
        say("The camera did not come back as a USB drive. The steps are applied all the same.")
        say("Run dump_info later (camera on, not switched off since the apply) and send camera_private.")
        return
    cmd = [sys.executable, "-I", "-B", str(RUNNER), "dump", "--go", "--firmware-shown", FIRMWARE]
    clear = last_result_sha()
    if clear:
        cmd += ["--clear-result", clear]
    rc = subprocess.run(cmd).returncode
    which, f = step_outcome()
    say()
    if rc or which != "dump" or not f:
        say("The read-only session did not finish. The steps are applied all the same.")
        return
    decoded = f.get("decoded") or {}
    column = (decoded.get("sensor_registers") or {}).get("closest_column")
    mode = (decoded.get("core_log_record") or {}).get("drive_mode")
    if column != 1:                                  # the open-gate 4K 24p mode runs sensor register column 1 (as on the A7S III and FX3)
        say("NOTE: before this session the sensor was not in the open-gate mode (register column %s, not 1; drive mode %s)." % (column, mode))
        say("      Was the camera at FF, QFHD 23.98p (drive mode 0x8c0)? If not: set it, unplug, look at the LCD, replug, and run dump_info once more.")
    else:
        say("The sensor ran the open-gate full-height mode before this session (register column 1, drive mode %s)." % mode)
    say(">>> Unplug USB now. Then record a short test clip and check it on a computer (MediaInfo: 3840x2560).")


def step_outcome():
    for _, man in sessions():
        f = man.get("results", {}).get("ct6", {}).get("result", {}).get("s3")
        return (man.get("results", {}).get("which"), f) if f else (None, None)
    return None, None


# ------------------------------------------------------------ one USB session (one_session.py, 2026-11-29)

NOT_READY_TEXT = b"fx6read fx6read_v2 check for ILME-FX6 6.02; read-only\n== summary\nVERDICT NOT READY (simulated)\n== done\n"


def check_ready(facts):
    """The read-only check as last_check() reads a saved one: this kit's current helper, this camera's software, VERDICT READY. (ok, text)"""
    f = facts.get("s3") or {}
    head = f.get("header", "")
    current = fx6_run.LABELS[-1] + " " in head and "ILME-FX6 6.02" in head
    ok = bool(facts.get("header_ok")) and current and bool(f.get("ready")) and not f.get("identity_differs")
    return ok, "%s%s" % (f.get("verdict", "no verdict line"), "" if ok else ": nothing is written unless the read-only check says READY")


def one_session_plan(steps, applying):
    """The read-only check first for an apply (nothing is written unless it says READY), then the steps."""
    return (("check",) if applying else ()) + tuple(steps)


def kit_adapter(plan):
    import one_session as osn
    return osn, osn.KitAdapter(fx6_run.R, fx6_run.c, fx6_run, check_ok=check_ready, name="fx6_one_session_%dsteps" % len(plan))


def one_session_selftest(plan):
    """The whole plan as ONE session on the simulated camera (one_session.selftest). Nothing is sent to any device."""
    osn, ad = kit_adapter(plan)
    libs = osn.libraries(plan, ad)
    good, bad = osn.selftest(plan, libs, ad)
    if plan[0] == "check":                                         # this kit's gate: a check that says NOT READY stops before any write
        keep = fx6_run.run_helper
        fx6_run.run_helper = lambda data: (NOT_READY_TEXT, "canned") if fx6_run.WHICH == "check" else keep(data)   # use() puts it in the runner
        try:
            s, sim, stopped = osn.simulate(plan, libs, ad)
        finally:
            fx6_run.run_helper = keep
        writes = [e["name"] for e in s.events if e["kind"] == "service_out"].count("SET_FILE2")
        (good if stopped and writes == 1 else bad).append("the read-only check says NOT READY: the session stops after it, no write step is sent")
    for line in good:
        say("PASS  one session: " + line)
    for line in bad:
        say("FAIL  one session: " + line)
    if bad:
        raise SystemExit("STOP: the one-session self-test failed. Nothing was sent to any device.")
    say("The %d steps in ONE session on the simulated camera: every check passed. Nothing was sent to any device." % len(plan))


def one_session_apply(what, plan, shown, applying):
    """Every step in ONE USB session: one wait for the camera, the read-only check first (an apply), no replug. Stops at the first step that
    is not done; a step whose undo did not complete always stops. The picture is stopped for the whole session, so it restarts once, at the
    unplug, with every step written (with --replug it restarted after each step)."""
    try:
        ready = wait_for_drive(True)
    except KeyboardInterrupt:
        ready = False
    if not ready:
        say()
        say("STOPPED: the camera did not show up as a USB drive. Nothing was sent.")
        raise SystemExit(1)
    osn, ad = kit_adapter(plan)
    libs = osn.libraries(plan, ad)
    say()
    say("All %d steps in ONE USB connection (no replug)%s. Each library is the pinned one; the session stops at the first step that is not"
        % (len(plan), ", the read-only check first" if plan[0] == "check" else ""))
    say("done. Before it, the whole plan runs on the simulated camera, and each library passes its own refusals and self-test.")
    import platform
    res = osn.run_live(plan, libs, ad, shown, first_clear=last_result_sha(),
                       record={"which": "one_session", "model": fx6_run.MODEL, "what": what,
                               "pc": {"platform": platform.platform(), "python": sys.version.split()[0]}})
    rec = res.get("one_session") or {}
    for n, e in enumerate(rec.get("steps", []), 1):
        say("Step %d (%s): %s." % (n, e.get("step"), e.get("text")))
    if rec.get("done") == len(plan):
        return
    n = rec.get("stopped_at")
    say()
    say("STOPPED %s: %s." % ("at step %d (%s)" % (n, plan[n - 1]) if n else "before the first step", res.get("one_session_stop") or "see the lines above"))
    last = (rec.get("steps") or [{}])[-1]
    f = ((last.get("ct6") or {}).get("result") or {}).get("s3") or {}
    for ln in (f.get("problem_lines") or [])[:3]:
        say("  " + ln)
    if last.get("step") in ("D16", "R16") and f.get("outcome") == "NOTHING WRITTEN":
        say("  The memory step found its table not as expected and wrote nothing. If the other memory variant is applied, run the put back first.")
    checked = plan[0] == "check" and rec.get("done", 0) >= 1
    written = rec.get("done", 0) - (1 if checked else 0)          # write steps that passed
    if plan[0] == "check" and not checked:
        say("The read-only check did not say READY (or did not finish): NOTHING WAS WRITTEN. Its lines are above.")
        say("Cold boot the camera (battery out for 10 seconds), set %s, and run this again." % SHOOT)
        say("(If the open-gate state is applied in this power-on, the check says NOT READY: put it back, or pull the battery, first.)")
    elif written == 0:
        say("No step of this run was %s. To be sure of the camera's state: cold boot it (battery out for 10 seconds)." % ("applied" if applying else "put back"))
    else:
        say("Steps before it are %s, the rest are not. To be sure of the camera's state: cold boot it (battery out for 10 seconds)."
            % ("applied" if applying else "put back"))
        say("If the camera does not take a second library in one session, run this again after a cold boot with --replug.")
    ct6 = last.get("ct6") or {}
    if ct6.get("library_sent") and ct6.get("library_on_camera_after") is not False:
        say("This step's library may still be on the camera's service partition (a cold boot does not remove it). It is not loaded again")
        say("  by itself, and the next run of any launcher of this kit deletes it before doing anything else.")
    say("Please send the newest folders in camera_private.")
    raise SystemExit(1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=sorted(STEPS))
    ap.add_argument("--dry-run", action="store_true", help="show the steps and what each would send; nothing is sent")
    ap.add_argument("--screen", action="store_true", help="with apply: add the screen step S16 (it gave a broken preview on two FX6s; for testing)")
    ap.add_argument("--no-screen", action="store_true", help="with putback: leave out S17 (with apply it is the default and changes nothing)")
    ap.add_argument("--alt-memory", action="store_true", help="with apply: WITHDRAWN memory variant R16 (dmm7slot_fx6_v2) instead of D16. With it XAVC-L crashed on REC; the same camera recorded with D16")
    ap.add_argument("--selftest", action="store_true", help="each step's self-test on the simulated camera, and the whole run as ONE simulated session; nothing is sent")
    ap.add_argument("--replug", action="store_true", help="the old way: each step in its own USB session, with an unplug and replug in between "
                                                          "(and the newest saved check_readonly must say READY first)")
    ap.add_argument("--movie-check", action="store_true", help="with apply or screen: end with the read-only session, the debug dump (a second connection)")
    ap.add_argument("--no-movie-session", action="store_true", help="without the closing read-only session: the default since 2026-11-29 (kept for old launchers)")
    ap.add_argument("--no-meta", action="store_true", help="with apply: the encoder step without the MXF header sites (N19): the files' MXF header keeps saying 3840x2160, 16:9")
    ap.add_argument("--fix", action="store_true", help="with apply or putback: include F16/F17 (fx6_fix_e95_dist_v1: suppress E95-311 at 0x00e4f278 and bypass forced lens distortion warp at 0x01626dc0; runs before D16/L5)")
    a = ap.parse_args()
    if a.movie_check and a.no_movie_session:
        raise SystemExit("--movie-check and --no-movie-session say opposite things. Nothing was sent.")
    steps = STEPS[a.what]
    if a.no_screen and a.what not in ("apply", "putback"):
        raise SystemExit("--no-screen goes with apply or putback. Nothing was sent.")
    if a.fix and a.what not in ("apply", "putback"):
        raise SystemExit("--fix goes with apply or putback. Nothing was sent.")
    if (a.screen or a.alt_memory) and a.what != "apply":
        raise SystemExit("--screen and --alt-memory go with apply. Nothing was sent.")
    if a.screen and a.no_screen:
        raise SystemExit("--screen and --no-screen together. Nothing was sent.")
    if a.alt_memory:
        steps = tuple("R16" if k == "D16" else k for k in steps)
    if a.no_meta and a.what != "apply":
        raise SystemExit("--no-meta goes with apply (the put back L20 puts back either encoder step). Nothing was sent.")
    if a.no_meta:
        steps = tuple("N19" if k == "L19" else k for k in steps)
    # apply: the screen step only when asked for; putback: its put back unless left out (on a camera without it, it says NOTHING TO DO)
    with_screen = (a.screen if a.what == "apply" else not a.no_screen) and "S16" in fx6_run.WRITE_STEPS
    if a.what in ("apply", "putback") and with_screen:
        steps = steps + STEPS["screen"] if a.what == "apply" else STEPS["screen-putback"] + steps
    if a.fix:
        steps = STEPS["fix"] + steps if a.what == "apply" else steps + STEPS["fix-putback"]
    with_screen = with_screen or a.what in ("screen", "screen-putback")
    applying = a.what in ("apply", "screen", "fix", "screen-v2", "playback", "apply-v2", "sq60", "apply-42k-6slot", "apply-42k-5slot")
    closing = a.what in ("apply", "screen", "screen-v2", "apply-v2", "apply-42k-6slot", "apply-42k-5slot")
    for k in steps:                                  # every library must be the pinned one before anything starts
        if k not in fx6_run.WRITE_STEPS:
            raise SystemExit("Step %s is not in this kit. Nothing was sent." % k)
        name, sha, _ = fx6_run.WRITE_STEPS[k]
        p = fx6_run.S3 / name
        if not p.is_file() or c.sha256(p.read_bytes()) != sha:
            raise SystemExit("%s is missing or is not the pinned build. Nothing was sent." % name)
    movie = closing and a.movie_check
    plan = one_session_plan(steps, applying)
    say("FX6 6.02, %s: %d steps, %s" % (a.what, len(steps), "one USB session per step, with a replug in between" if a.replug else
                                         "all in ONE USB session" + (", after the read-only check in the same session" if applying else "")))
    if not a.replug and applying:
        say("  0. check  %s  (library %s...)" % ("the read-only check: nothing is written unless it says VERDICT READY", fx6_run.PINS["check"][1][:16]))
    for n, k in enumerate(steps, 1):
        say("  %d. %s  %s  (library %s...)" % (n, k, fx6_run.WRITE_STEPS[k][2], fx6_run.WRITE_STEPS[k][1][:16]))
    if movie:
        say("  then one read-only session (the debug dump) after the camera has restarted its picture. Nothing is written in it.")
    elif a.movie_check:
        say("  (--movie-check goes with apply or screen: there is no closing session after %s)" % a.what)
    if a.dry_run or a.selftest:
        mode = "--selftest" if a.selftest else "--dry-run"
        for k in (plan if not a.replug else steps):
            say()
            say("--- %s, %s:" % (k, "its self-test on the simulated camera" if a.selftest else "what the session would send"))
            r = subprocess.run([sys.executable, "-I", "-B", str(RUNNER), k, mode], capture_output=True, text=True, encoding="utf8", errors="replace")
            out = (r.stdout.rstrip() or r.stderr.rstrip()).splitlines()
            say("\n".join(out[-4:] if a.selftest else out))
            if r.returncode or (a.selftest and not any("all checks passed" in x for x in out)):
                raise SystemExit("STOP: %s's %s failed:\n%s" % (k, mode, (r.stderr or r.stdout)[-1200:]))
        if not a.replug:
            say()
            one_session_selftest(plan)
        say()
        say("Self-test only: nothing was sent to any device." if a.selftest else "Dry run only: nothing was sent to any device.")
        return
    chk = last_check()
    if a.replug and applying and (chk is None or not chk[1]):     # in one session the check runs first in the same connection instead
        raise SystemExit("The newest saved read-only check of this kit %s. Run check_readonly first and get VERDICT READY. Nothing was sent."
                         % ("does not exist" if chk is None else "(%s) does not say READY" % chk[0]))
    say()
    say("This WRITES into the running camera's memory (not its firmware, not its settings).")
    if applying:
        say("Two FX6s have run this apply (2026-11-26). Both recorded 3840x2560 (XAVC-I; XAVC-L on one), with E95-311 showing.")
        say("  On one camera, without the screen step, the top ~260 rows were black on half the frames (two clean, two banded). The")
        say("  other, with the screen step, had no band. Please report whether yours shows it, with your shutter, ISO and Shooting Mode.")
        if a.alt_memory:
            say("  WITHDRAWN: the memory variant R16 ran on one FX6 (XAVC-L): every step DONE, then E95-311 and a crash on REC, no clip.")
            say("  The same camera recorded with D16 (the default). Use it only to reproduce that crash.")
        if a.screen:
            say("  The screen step gave a broken LCD preview on both FX6s (jitter; the picture in three sections). The recording was not affected.")
    else:
        say("It has to follow an apply of this kit.")
    say("A cold boot (battery out for 10 seconds) returns the camera to stock. On the A7S III the power switch did too:")
    say("so KEEP THE CAMERA SWITCHED ON from now until the script says it is finished.")
    say("Before you go on: a charged battery (or the AC adaptor), and %s." % SHOOT)
    if a.what == "apply":
        say("(If the open-gate state is already applied in this power-on, its steps will say NOTHING TO DO: that is fine.)")
    if input("Firmware version in the camera's menu: ").strip() != FIRMWARE:
        raise SystemExit("Not %s. Nothing was sent." % FIRMWARE)
    if input("Type YES to write to the camera's memory: ").strip() != "YES":
        raise SystemExit("Not confirmed. Nothing was sent.")
    if not a.replug:
        one_session_apply(a.what, plan, FIRMWARE, applying)
        if "L5" in steps and applying:                             # the picture restarts with every step at the unplug: E95-311 may come then
            say()
            for ln in E95:
                say("NOTE  " + ln.replace("carry on with the next step", "note it"))
    for n, k in enumerate(steps if a.replug else (), 1):
        if not wait_for_drive(n == 1):
            raise SystemExit("The camera did not show up as a USB drive. Stopped before step %d (%s)." % (n, k))
        say()
        say("=" * 78)
        say("Step %d of %d: %s, %s" % (n, len(steps), k, fx6_run.WRITE_STEPS[k][2]))
        cmd = [sys.executable, "-I", "-B", str(RUNNER), k, "--go", "--writes-memory", "--firmware-shown", FIRMWARE]
        clear = last_result_sha()
        if clear:
            cmd += ["--clear-result", clear]
        rc = subprocess.run(cmd).returncode
        which, f = step_outcome()
        if rc or which != k or not f or not f.get("ok"):
            say()
            say("STOPPED at step %d (%s): %s" % (n, k, "the session did not finish" if rc or which != k or not f else "outcome " + f["outcome"]))
            for ln in ((f or {}).get("problem_lines") or [])[:3]:
                say("  " + ln)
            if k in ("D16", "R16") and f and f.get("outcome") == "NOTHING WRITTEN":
                say("  The memory step found its table not as expected and wrote nothing. If the other memory variant is applied, run the put back first.")
            say("Steps before it are %s. To be sure of the camera's state: cold boot it (battery out for 10 seconds)." % ("applied" if applying else "put back"))
            say("Please send the newest folders in camera_private.")
            raise SystemExit(1)
        if k == "L5" and applying and n < len(steps):
            say()
            for ln in E95:
                say("NOTE  " + ln)
    say()
    say("All %d steps passed (%s)." % (len(steps), a.what))
    if a.what == "apply":
        say("XAVC-I QFHD and XAVC-L QFHD 4:2:0 8-bit at 23.98p now record a 3840x2560 picture.")
        say("  (Seen on two FX6s at 23.98p, XAVC-I on both and XAVC-L on one. 25p has not been shot.)")
        say("  If E95-311 is on the screen, it stays there with beeps and a blinking lamp until the camera is switched off. Both testers'")
        say("  cameras recorded through it. Take the debug dump %s BEFORE pressing REC, so the camera's state is on record."
            % ("below" if movie else "(dump_info, after an unplug and replug)"))
        say("  Check the clip for a black band at the top of some frames (see the README): please report it either way.")
        if a.no_meta:
            say("  The MXF header says 3840x2160, 16:9 (--no-meta): if an editor opens a clip squeezed, set it to 3840x2560 with square pixels.")
        else:
            say("  The MXF header (picture descriptor) now says 3840x2560 and 3:2, so editors should open the files at 3:2. Sony's XML (in the")
            say("  file and the M01.XML sidecar) still says 3840x2160, 16:9. Please report what MediaInfo says and how your editor opens them.")
        say("DO NOT RECORD XAVC-L 4:2:2 10-bit while it is applied: its encoder is still opened for 2160 rows (on the A7 IV that stopped a recording")
        say("  after about a second). XAVC-L 4:2:0 8-bit and XAVC-I are the formats this kit changes.")
        say("DO NOT PLAY CLIPS BACK ON THE CAMERA while it is applied: on two FX3s an open-gate clip showed 'unable to display' and a second try")
        say("  froze the camera until the battery was pulled. The FX6's playback with these clips has not been tried. Check the clips on a computer.")
    if with_screen and a.what in ("apply", "screen"):
        say("The screen step: the LCD was meant to show the whole picture at 3:2, with black bars left and right (the FX6's LCD is 16:9).")
        say("  On two FX6s it showed a broken preview instead (jitter; the picture in three sections). If yours does too: screen_putback removes it.")
        say("  Please report what the LCD, and an SDI or HDMI monitor if one is connected, show.")
    elif a.what == "apply":
        say("The LCD: without the screen step it shows the whole 3:2 picture stretched sideways to fill the 16:9 panel (a circle looks wide).")
        say("  The file is not stretched.")
    if closing:
        if not movie:
            say(">>> Unplug USB now: the camera restarts its picture with the open-gate state.")
        else:
            movie_session()
        say()
        say("Use only FF, QFHD 3840x2160 at 23.98p, XAVC-I or XAVC-L 4:2:0 8-bit, while it is applied: other frame rates use drive modes this")
        say("  kit does not change (on the A7S III 60p distorted the picture and crashed the camera; 29.97p/50p/59.94p QFHD find no encoder")
        say("  entry and are refused), S35 and DCI 4K stay 16:9 (S35 QFHD would come out stretched), XAVC-L 4:2:2 10-bit is not changed.")
        say("  The memory step leaves 14 output planes instead of 17 and has only been run in QFHD: switch the camera off (battery out for")
        say("  10 seconds) before using HD, DCI 4K or S&Q.")
        say("If the camera stops or restarts: do NOT pull the battery yet. Replug USB and run dump_info, then send camera_private.")
        say("To return to stock: battery out for 10 seconds.")


if __name__ == "__main__":
    main()
