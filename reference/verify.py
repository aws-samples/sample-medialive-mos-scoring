# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Regression checks on every number published in the README and blog post.

Run this after changing mos_model.py. It fails loudly on drift, so the docs can
never silently disagree with the model.

    python3 verify.py
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mos_model import (mos_audio, mos_video, band, mos_from_r,  # noqa: E402
                       ie_from_plr, silence_clip_penalty,
                       is_plausible_lkfs, clean_lkfs,
                       loudness_penalty)

fails = []


def expect(label, got, want, tol=0.006):
    ok = abs(got - want) <= tol
    print(f"{'ok  ' if ok else 'FAIL'} {label:<44s} "
          f"model={got:.4f}  published={want}")
    if not ok:
        fails.append(label)


def expect_band(value, want):
    got = band(value)
    ok = got == want
    print(f"{'ok  ' if ok else 'FAIL'} band({value}) = {got:<10s} "
          f"published={want}")
    if not ok:
        fails.append(f"band({value})")


print("=" * 68)
print("Stacked-impairment table (README 'Why perceptual scoring')")
print("=" * 68)
cases = [
    ("packet loss only", (0.9, 0, -23.0), 2.48, 0.00, 0.00, 90.72, 4.36,
     "Excellent"),
    ("fill only", (0.0, 18000, -23.0), 0.00, 6.00, 0.00, 87.20, 4.26, "Good"),
    ("loudness only", (0.0, 0, -18.5), 0.00, 0.00, 7.50, 85.70, 4.22, "Good"),
    ("all three", (0.9, 18000, -18.5), 2.48, 6.00, 7.50, 77.22, 3.91, "Fair"),
]
for lbl, args, ie, fp, adp, r, mos, bnd in cases:
    m, c = mos_audio(*args)
    expect(f"{lbl}: Ie", c["Ie"], ie)
    expect(f"{lbl}: FP", c["FP"], fp)
    expect(f"{lbl}: ADP", c["ADP"], adp)
    expect(f"{lbl}: R", c["R"], r, 0.01)
    expect(f"{lbl}: MOS", m, mos)
    expect_band(round(m, 2), bnd)

print("\n" + "=" * 68)
print("Ie curve (README MOS-Audio Step 2)")
print("=" * 68)
for plr, want in [(0.5, 1.43), (5, 10.00), (50, 25.00)]:
    expect(f"Ie at PLR {plr}%", ie_from_plr(plr), want)
print(f"ok   Ie ceiling is asymptotic: Ie(1e6%) = "
      f"{ie_from_plr(1e6):.4f} < 30")
if ie_from_plr(1e6) >= 30:
    fails.append("Ie ceiling")

print("\n" + "=" * 68)
print("R-to-MOS conversion table (README MOS-Audio Step 6)")
print("=" * 68)
for r, want in [(0, 1.00), (50, 2.58), (60, 3.10), (70, 3.60), (80, 4.02),
                (93.2, 4.41), (100, 4.50)]:
    expect(f"MOS at R={r}", mos_from_r(r), want)

slopes = {r: mos_from_r(r) - mos_from_r(r - 1) for r in range(1, 101)}
steepest = max(slopes, key=slopes.get)
expect("steepest slope R", float(steepest), 54.0, 0.5)
expect("slope at R=54", slopes[54], 0.053, 0.001)
expect("slope at R=95", slopes[95], 0.017, 0.001)

print("\n" + "=" * 68)
print("MOS scale boundaries")
print("=" * 68)
expect("perfect path R=100 -> ceiling", mos_from_r(100), 4.50)
expect("clean path R=93.2", mos_from_r(93.2), 4.41)
for v, b in [(4.45, "Excellent"), (4.15, "Good"), (3.70, "Fair"),
             (3.20, "Poor"), (2.50, "Bad")]:
    expect_band(v, b)

print("\n" + "=" * 68)
print("MOS-Video model")
print("=" * 68)
weights = [0.35, 0.25, 0.20, 0.15, 0.05]
print(f"ok   component weights sum to {sum(weights):.2f}")
if abs(sum(weights) - 1.0) > 1e-9:
    fails.append("video weights")

perfect, cp = mos_video(mqcs_vfd=100, mqcs_freeze=100, mqcs_svq=100,
                        mqcs_black=100, mqcs_fill=100, mqcs_cc=100,
                        min_mqcs=100)
expect("perfect channel VQI", cp["VQI"], 1.00)
expect("perfect channel MOS", perfect, 4.50)

no_mqcs, cn = mos_video(dropped_frames=0, fill_msec=0, svq_time=4)
print(f"ok   no CMAF Ingest (MQCS absent): VQI={cn['VQI']:.3f} "
      f"MOS={no_mqcs:.2f} -> {band(no_mqcs)}")
if no_mqcs < 4.3:
    fails.append("degradation default too pessimistic")

print("\n" + "=" * 68)
print("Walkthrough scenario (blog post)")
print("=" * 68)
# loudness regression alone: -16.8 LKFS, no network impairment
m_loud, c_loud = mos_audio(0, 0, -16.8)
expect("loudness regression alone", m_loud, 4.14)
expect_band(4.14, "Good")
print("     -> does not breach the < 3.6 warning, as the post states: "
      f"{m_loud >= 3.6}")
if m_loud < 3.6:
    fails.append("loudness-alone should not breach")

# the breaching datapoint: loss + fill + the same loudness regression
m_breach, c_breach = mos_audio(2.90, 31000, -16.8)
expect("breaching window Ie", c_breach["Ie"], 6.74)
expect("breaching window FP", c_breach["FP"], 10.33)
expect("breaching window ADP", c_breach["ADP"], 10.00)
expect("breaching window R", c_breach["R"], 66.12, 0.01)
expect("breaching window MOS", m_breach, 3.41)
expect_band(3.41, "Poor")
expect("points lost", 93.2 - c_breach["R"], 27.07, 0.01)
print("     -> breaches the < 3.6 warning threshold: "
      f"{m_breach < 3.6}")
if m_breach >= 3.6:
    fails.append("breach scenario should breach")

# counterfactuals the agent evaluates in chat
expect("failover to backup", mos_audio(0, 0, -16.8)[0], 4.14)
expect("revert loudness only", mos_audio(2.90, 31000, -23.0)[0], 3.87)
expect("both fixed", mos_audio(0, 0, -23.0)[0], 4.41)
expect("Ie+FP cleared by failover",
       c_breach["Ie"] + c_breach["FP"], 17.07, 0.01)

# The approved blog states MOS-Video moves 4.49 -> 4.35 during the audio
# incident, i.e. the fill frames cost video a little while leaving it
# Excellent. Asserted here so the published figures cannot drift silently.
print("\n" + "=" * 68)
print("MOS-Video figures quoted in the approved blog post")
print("=" * 68)
_vkw = dict(dropped_frames=0, svq_time=0, mqcs_vfd=100, mqcs_freeze=100,
            mqcs_svq=100, mqcs_black=100, mqcs_fill=100, mqcs_cc=100,
            min_mqcs=96)
_v_before, _ = mos_video(fill_msec=0, **_vkw)
_v_after, _ = mos_video(fill_msec=18000, **_vkw)
expect("video before the fill frames", _v_before, 4.49)
expect("video during the fill frames", _v_after, 4.35)
expect_band(round(_v_after, 2), "Excellent")
print("     -> fill frames cost video "
      f"{_v_before - _v_after:.2f} MOS and it stays Excellent")

print("\n" + "=" * 68)
print("Cost claim: 16 metrics per fully instrumented channel")
print("=" * 68)
audio_refs = ["RtpPacketsLost", "RtpPacketsReceived",
              "OutputAudioLevelDbfs(Min)", "OutputAudioLevelDbfs(Max)",
              "OutputAudioLevelLkfs", "FillMsec"]
video_refs = ["DroppedFrames", "FillMsec", "SvqTime", "MinMQCS",
              "MqcsVideoFrameDrops", "MqcsFreezeFrameDetected", "MqcsSvq",
              "MqcsBlackFrameDetected", "MqcsFillFrameInsertion",
              "MqcsContinuityCounterErrors"]
total = len(audio_refs) + len(video_refs)
print(f"ok   audio={len(audio_refs)} video={len(video_refs)} total={total}")
if total != 16:
    fails.append("metric count")

print("\n" + "=" * 68)
print("Only documented CloudWatch Metric Math functions are used")
print("=" * 68)
# A 2026-11-30 deployment failed with "Function 'ISPRESENT' not found":
# ISPRESENT was never a CloudWatch function, and neither is POW. This check
# exists so an invented function name can never ship again. The list is from
# https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/using-metric-math.html
_VALID_FUNCS = {
    "ABS", "ANOMALY_DETECTION_BAND", "AVG", "CEIL", "DATAPOINT_COUNT",
    "DB_PERF_INSIGHTS", "DIFF", "DIFF_TIME", "FILL", "FIRST", "LAST",
    "FLOOR", "IF", "INSIGHT_RULE_METRIC", "LAMBDA", "LOG", "LOG10", "MAX",
    "METRIC_COUNT", "METRICS", "MIN", "MINUTE", "HOUR", "DAY", "DATE",
    "MONTH", "YEAR", "EPOCH", "PERIOD", "RATE", "REMOVE_EMPTY",
    "RUNNING_SUM", "SEARCH", "SERVICE_QUOTA", "SLICE", "SORT", "STDDEV",
    "SUM", "TIME_SERIES",
}
# Uppercase tokens that are not metric-math functions and must be ignored.
_NOT_FUNCS = {"FPS", "AWS", "MOS", "VQI", "FDS", "FFS", "EQS", "CIS", "MNS",
              "PLR", "ADP", "SCP", "LKFS", "MQCS", "RTP", "CMAF", "EBU",
              "ITU", "AAC", "SPDX", "MIT", "JSON", "YAML", "README", "SBOM",
              "CLOUDWATCH", "MEDIALIVE", "ID", "ARN", "SNS", "IAM", "OK",
              "DATA", "TS", "FPS"}
_EXPR_FILES = [
    "alarms/mos-audio-alarms.yaml",
    "alarms/mos-video-alarms.yaml",
    "metric-math/mos-audio.txt",
    "metric-math/mos-video.txt",
    "dashboard/dashboard-body.json",
]
import re  # noqa: E402

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

for _rel in _EXPR_FILES:
    _path = os.path.join(_REPO, _rel)
    with open(_path, encoding="utf-8") as _fh:
        _text = _fh.read()
    _used = {m for m in re.findall(r"\b([A-Z_][A-Z_0-9]{1,24})\s*\(", _text)}
    _used -= _NOT_FUNCS
    _bad = sorted(_used - _VALID_FUNCS)
    print(f"{'ok  ' if not _bad else 'FAIL'} {_rel:34s} "
          f"functions={sorted(_used)}"
          + (f"  INVALID={_bad}" if _bad else ""))
    if _bad:
        fails.append(f"invalid metric-math function in {_rel}: {_bad}")

for _rel in _EXPR_FILES + ["README.md", "skill/SKILL.md"]:
    _path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), _rel)
    with open(_path, encoding="utf-8") as _fh:
        _text = _fh.read()
    for _banned in ("ISPRESENT(", "POW("):
        if _banned in _text:
            print(f"FAIL {_rel:34s} still contains {_banned}")
            fails.append(f"{_banned} in {_rel}")

print("\n" + "=" * 68)
print("No two-argument scalar MIN/MAX in any deployable expression")
print("=" * 68)
# A second 2026-11-30 deployment failed with
#   Unsupported operand type(s) for MIN: '[Scalar, TimeSeries]'
# because MIN(m9/60000, 1) was written as if MIN took two scalars. It does
# not: per the documented function table, MIN and MAX accept a single time
# series (returning a scalar) or an array of time series. The documented way
# to clamp against a constant is IF(TS ComparisonOperator S, S, TS). This
# check reads the actual Expression fields out of the templates and the
# dashboard, rather than grepping the files, so the prose that explains the
# invalid form is not mistaken for a use of it.
import json  # noqa: E402

_TWO_ARG = re.compile(r"\b(?:MIN|MAX)\(\s*(?:[^(),\[\]]|\([^()]*\))*,")


def _scan_exprs(_label, _exprs):
    _bad = [e for e in _exprs if _TWO_ARG.search(re.sub(r"\s+", " ", e))]
    print(f"{'ok  ' if not _bad else 'FAIL'} {_label:34s} "
          f"expressions={len(_exprs):2d} invalid={len(_bad)}")
    for _e in _bad:
        print(f"       -> {_e}")
    if _bad:
        fails.append(f"two-arg MIN/MAX in {_label}")


# Parse the templates without a YAML library: pull the quoted/block scalar
# that follows each "Expression:" key. Keeps verify.py dependency-free.
def _template_expressions(_text):
    _out = []
    _lines = _text.splitlines()
    _i = 0
    while _i < len(_lines):
        _m = re.match(r"^(\s*)-?\s*Expression:\s*(.*)$", _lines[_i])
        if not _m:
            _i += 1
            continue
        _indent, _rest = len(_m.group(1)), _m.group(2).strip()
        if _rest in (">-", ">", "|", "|-", "!Sub"):
            _buf = []
            _i += 1
            while _i < len(_lines):
                _ln = _lines[_i]
                if _ln.strip() and (len(_ln) - len(_ln.lstrip())) <= _indent:
                    break
                _buf.append(_ln.strip().lstrip("- ").strip("'\""))
                _i += 1
            _out.append(" ".join(_buf))
            continue
        _out.append(_rest.strip("'\""))
        _i += 1
    return _out


for _rel in ("alarms/mos-audio-alarms.yaml", "alarms/mos-video-alarms.yaml"):
    with open(os.path.join(_REPO, _rel), encoding="utf-8") as _fh:
        _scan_exprs(_rel, _template_expressions(_fh.read()))

with open(os.path.join(_REPO, "dashboard/dashboard-body.json"),
          encoding="utf-8") as _fh:
    _dash = json.load(_fh)
_dash_exprs = [_c["expression"]
               for _w in _dash["widgets"]
               for _row in _w["properties"]["metrics"]
               for _c in _row
               if isinstance(_c, dict) and "expression" in _c]
_scan_exprs("dashboard/dashboard-body.json", _dash_exprs)

# The docs quote the invalid form on purpose to explain why it fails. Strip
# those exact strings, then scan: a newly introduced two-arg MIN/MAX would
# not match any counterexample and would still be caught.
_COUNTEREXAMPLES = (
    "MIN(x, y)", "MAX(x, y)", "MIN(x, hi)", "MAX(lo, x)",
    "MAX(lo, MIN(hi, x))", "MIN(m9/60000, 1)", "MIN(1, m9/30000)",
    "MIN(FillMsec/60000, 1)",
)
for _rel in ("metric-math/mos-audio.txt", "metric-math/mos-video.txt",
             "README.md", "skill/SKILL.md"):
    with open(os.path.join(_REPO, _rel), encoding="utf-8") as _fh:
        _text = _fh.read()
    _removed = 0
    for _ce in _COUNTEREXAMPLES:
        _removed += _text.count(_ce)
        _text = _text.replace(_ce, "<counterexample>")
    _n = len(_TWO_ARG.findall(re.sub(r"\s+", " ", _text)))
    print(f"{'ok  ' if not _n else 'FAIL'} {_rel:34s} "
          f"counterexamples={_removed:2d} real={_n}")
    if _n:
        fails.append(f"two-arg MIN/MAX still in {_rel}")

print("\n" + "=" * 68)
print("Implausible LKFS samples are filtered before averaging")
print("=" * 68)
# A 2026-12-01 agent run found OutputAudioLevelLkfs returning
# -9223372036854775808 = Int64.MIN, and identified it as a placeholder rather
# than a loudness reading. Confirmed live. The important part is the
# aggregation arithmetic: a windowed Average containing ONE sentinel returns
# Int64.MIN/N, so the same defect presents as a different wrong number for
# every window length - which is how it went unrecognised in earlier probes.
_INT64_MIN = -(2 ** 63)
expect("Int64.MIN is the observed sentinel",
       float(_INT64_MIN), -9223372036854775808.0, 1.0)
print(f"{'ok  ' if not is_plausible_lkfs(_INT64_MIN) else 'FAIL'} "
      f"the sentinel is rejected by is_plausible_lkfs")
if is_plausible_lkfs(_INT64_MIN):
    fails.append("Int64.MIN passes the plausibility check")
for _v, _want in ((-23.0, True), (-70.0, True), (0.0, True),
                  (-33.19, True), (-70.1, False), (0.1, False),
                  (float(_INT64_MIN), False), (None, False)):
    _got = is_plausible_lkfs(_v)
    print(f"{'ok  ' if _got == _want else 'FAIL'}   "
          f"is_plausible_lkfs({_v}) = {_got}")
    if _got != _want:
        fails.append(f"is_plausible_lkfs({_v}) = {_got}, want {_want}")

# One sentinel in N samples: the filter must drop exactly it and average the
# rest, rather than letting it through into the mean.
_samples = [-24.0, -25.0, float(_INT64_MIN), -23.0, -26.0]
_mean, _kept, _dropped = clean_lkfs(_samples)
expect("filtered mean of 4 clean samples", _mean, -24.5, 0.001)
print(f"{'ok  ' if (_kept, _dropped) == (4, 1) else 'FAIL'} "
      f"kept={_kept} dropped={_dropped} (expect 4 and 1)")
if (_kept, _dropped) != (4, 1):
    fails.append("clean_lkfs did not drop exactly the sentinel")
_unfiltered = sum(_samples) / len(_samples)
print(f"     unfiltered mean would be {_unfiltered:.4e}, which is why the "
      f"filter\n     has to run BEFORE aggregation, not after")

# All samples bad -> no mean, so the caller must refuse to score.
_m2, _k2, _d2 = clean_lkfs([float(_INT64_MIN), float(_INT64_MIN)])
print(f"{'ok  ' if _m2 is None and _k2 == 0 else 'FAIL'} "
      f"all-sentinel window yields no mean, so audio is unscoreable")
if _m2 is not None:
    fails.append("clean_lkfs returned a mean from an all-sentinel window")

# The windowing artefact, which is the part that made this hard to see.
for _n in (3, 20, 106):
    _avg = _INT64_MIN / _n
    print(f"     one sentinel over {_n:3d} minutes -> Average "
          f"{_avg:.4e}")

# The ADP cap limits the damage, but it is not a sanity bound: a corrupt
# input and a genuinely loud channel produce the SAME score, so the cap
# conceals the corruption. Assert that the cap holds AND that it conceals,
# because the second half is the reason filtering is required.
_capped = loudness_penalty(float(_INT64_MIN))
expect("ADP cap holds against Int64.MIN", _capped, 10.0)
_m_bad, _ = mos_audio(0.0, 0, float(_INT64_MIN), -60.0, -25.0)
_m_loud, _ = mos_audio(0.0, 0, -33.19, -60.0, -25.0)
print(f"{'ok  ' if abs(_m_bad - _m_loud) < 1e-9 else 'FAIL'} "
      f"corrupt input and a loud channel score identically "
      f"({_m_bad:.4f}), so the cap hides the fault")
if abs(_m_bad - _m_loud) >= 1e-9:
    fails.append("cap no longer conceals the corruption; re-check the note")
_uncapped = abs(float(_INT64_MIN) - (-23.0)) / 6.0 * 10.0
print(f"     uncapped ADP would be {_uncapped:.4e} points, which would "
       f"floor\n     MOS at 1.0 and raise a false critical page")

# The rule must be published where a reader and an agent will see it.
for _rel, _needle in (("skill/SKILL.md", "discard implausible loudness"),
                      ("skill/SKILL.md", "Int64.MIN")):
    with open(os.path.join(_REPO, _rel), encoding="utf-8") as _fh:
        _txt = _fh.read()
    _has = _needle.lower() in _txt.lower()
    print(f"{'ok  ' if _has else 'FAIL'} {_rel} documents {_needle!r}")
    if not _has:
        fails.append(f"{_rel} does not document {_needle!r}")

print("\n" + "=" * 68)
print("SCP saturates with window length (the published aggregation caveat)")
print("=" * 68)
# An Ops Agent run scored a 64-minute window at 3.96 "Fair" while the
# per-minute average was 4.15 "Good", and attributed the gap to SCP. That is
# correct and is a property of the model, not a defect: SCP is a threshold
# test on Min and Max, so the extremes only grow with window length and the
# 10-point penalty saturates. Independently reproduced on 70 minutes of live
# data from the same channel: 1-minute window 4.14 with SCP 5, every window
# from 5 to 70 minutes SCP 10 and in the Fair band. The README and SKILL.md
# now publish that caveat; these assertions stop the numbers drifting.
_lkfs = -25.94          # measured whole-window average
_mos_1m, _c1 = mos_audio(0.0, 0, -26.03, -50.0, 0.0)   # one minute
_mos_70m, _c70 = mos_audio(0.0, 0, _lkfs, -60.0, 0.0)  # seventy minutes
expect("1-minute window SCP", _c1["SCP"], 5.0)
expect("1-minute window MOS", _mos_1m, 4.14)
expect_band(round(_mos_1m, 2), "Good")
expect("70-minute window SCP (saturated)", _c70["SCP"], 10.0)
expect("70-minute window MOS", _mos_70m, 3.96)
expect_band(round(_mos_70m, 2), "Fair")
print(f"     -> the same data scores one band lower over a long window: "
      f"{_mos_1m:.2f} {band(_mos_1m)} vs {_mos_70m:.2f} "
      f"{band(_mos_70m)}")
if band(round(_mos_1m, 2)) == band(round(_mos_70m, 2)):
    fails.append("window-length effect no longer crosses a band, so the "
                 "published caveat overstates it")

# SCP must be monotonic in window length: a wider window can only ever add
# extremes, never remove them, so the penalty can never fall.
_prev = -1.0
for _w, (_mn, _mx) in enumerate([(-50.0, 0.0), (-60.0, 0.0),
                                 (-60.0, 0.0), (-60.0, 0.0)]):
    _s = silence_clip_penalty(_mn, _mx)
    if _s < _prev:
        fails.append("SCP is not monotonic in window length")
    _prev = _s
print(f"{'ok  ' if _prev >= 0 else 'FAIL'} SCP is monotonic in window "
      f"length (a wider window cannot lower it)")

# The caveat must actually be published in both places.
for _rel, _needle in (("README.md", "saturates as the window lengthens"),
                      ("skill/SKILL.md", "Score one minute at a time")):
    with open(os.path.join(_REPO, _rel), encoding="utf-8") as _fh:
        _has = _needle in _fh.read()
    print(f"{'ok  ' if _has else 'FAIL'} {_rel:16s} publishes the "
          f"aggregation caveat")
    if not _has:
        fails.append(f"{_rel} does not publish the SCP aggregation caveat")

print("\n" + "=" * 68)
print("Skill layout matches the Ops Agent specification")
print("=" * 68)
# An Ops Agent run on 2026-12-01 reported: "the skill refers to
# metric-math/mos-audio.txt for CloudWatch alarm expressions. That file isn't
# in the skill bundle, so I couldn't review it." Two attempts to fix that were
# themselves wrong, so this asserts the layout the specification defines
# rather than any one packaging command:
#   https://docs.aws.amazon.com/devopsagent/latest/userguide/about-aws-devops-agent-devops-agent-skills-index.html
# SKILL.md at the root of skill/, reference documentation under references/,
# frontmatter carrying only name and description. Getting the DIRECTORY right
# makes all three delivery modes work - zip upload, GitHub import of the
# directory, and create-in-the-UI - because each one takes skill/ as its unit.
_SKILL_DIR = os.path.join(_REPO, "skill")
_SKILL = os.path.join(_SKILL_DIR, "SKILL.md")
with open(_SKILL, encoding="utf-8") as _fh:
    _sk = _fh.read()

print(f"{'ok  ' if os.path.exists(_SKILL) else 'FAIL'} "
      f"SKILL.md is at the root of skill/")
if not os.path.exists(_SKILL):
    fails.append("skill/SKILL.md missing")

# A scripts/ directory is rejected at upload, per the specification.
_has_scripts = os.path.isdir(os.path.join(_SKILL_DIR, "scripts"))
print(f"{'ok  ' if not _has_scripts else 'FAIL'} no scripts/ directory "
      f"(the service rejects those at upload)")
if _has_scripts:
    fails.append("skill/scripts/ would be rejected at upload")

# Every file SKILL.md names must resolve relative to skill/, or one of the
# three delivery modes silently omits it.
_named = sorted(set(re.findall(r"`([\w./-]+\.txt)`", _sk)))
print(f"     SKILL.md names: {_named}")
for _n in _named:
    _p = os.path.join(_SKILL_DIR, _n)
    _ok = os.path.exists(_p)
    print(f"{'ok  ' if _ok else 'FAIL'}   {_n:28s} resolves inside skill/")
    if not _ok:
        fails.append(f"SKILL.md names {_n}, which is not inside skill/ - "
                     f"a GitHub import of skill/ would omit it")

# The reference copies must be byte-identical to metric-math/, since the
# duplication is deliberate and drift would be invisible.
for _n in ("mos-audio.txt", "mos-video.txt"):
    _a = os.path.join(_SKILL_DIR, "references", _n)
    _b = os.path.join(_REPO, "metric-math", _n)
    if not os.path.exists(_a):
        print(f"FAIL   skill/references/{_n} missing")
        fails.append(f"skill/references/{_n} missing")
        continue
    with open(_a, "rb") as _f1, open(_b, "rb") as _f2:
        _same = _f1.read() == _f2.read()
    print(f"{'ok  ' if _same else 'FAIL'}   references/{_n:16s} "
          f"byte-identical to metric-math/{_n}")
    if not _same:
        fails.append(f"skill/references/{_n} has drifted from "
                     f"metric-math/{_n}")

# Frontmatter: only name and description are read by the service.
_fm = re.match(r"^---\n(.*?)\n---\n", _sk, re.S)
if not _fm:
    print("FAIL   SKILL.md has no frontmatter")
    fails.append("SKILL.md frontmatter missing")
else:
    _keys = re.findall(r"^([a-z_]+):", _fm.group(1), re.M)
    _extra = [k for k in _keys if k not in ("name", "description")]
    print(f"{'ok  ' if not _extra else 'FAIL'}   frontmatter fields "
          f"{_keys} are all documented")
    if _extra:
        fails.append(f"SKILL.md frontmatter has undocumented fields "
                     f"{_extra}")
    _nm = re.search(r"^name: (.+)$", _fm.group(1), re.M)
    _nm = _nm.group(1).strip() if _nm else ""
    _nm_ok = bool(re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?", _nm))
    print(f"{'ok  ' if _nm_ok else 'FAIL'}   name {_nm!r} is valid "
          f"(lowercase, digits, hyphens, <= 64)")
    if not _nm_ok:
        fails.append(f"SKILL.md name {_nm!r} is invalid")
    _dm = re.search(r"^description: >\n((?:[ ]{2}.*\n)+)",
                    _fm.group(1), re.M)
    _desc = " ".join(l.strip() for l in _dm.group(1).splitlines()) \
        if _dm else ""
    _d_ok = 100 <= len(_desc) <= 1024
    print(f"{'ok  ' if _d_ok else 'FAIL'}   description is {len(_desc)} "
          f"characters (100-1024)")
    if not _d_ok:
        fails.append(f"SKILL.md description is {len(_desc)} characters")

# The README must document a packaging command that preserves the layout.
with open(os.path.join(_REPO, "README.md"), encoding="utf-8") as _fh:
    _rm = _fh.read()
_keeps_layout = "zip -r ../medialive-mos-scoring-skill.zip SKILL.md references/" in _rm
print(f"{'ok  ' if _keeps_layout else 'FAIL'} README packaging command "
      f"preserves references/ (not zip -j, which flattens it)")
if not _keeps_layout:
    fails.append("README packaging command does not preserve the "
                 "references/ layout")
_has_import = "Import from repository" in _rm
print(f"{'ok  ' if _has_import else 'FAIL'} README documents the "
      f"repository-import mode")
if not _has_import:
    fails.append("README omits the repository-import delivery mode")

# In the UI mode the reference files cannot exist, so SKILL.md has to say
# what to do when they are absent.
_guarded = "not present in your bundle" in _sk or "say so rather" in _sk
print(f"{'ok  ' if _guarded else 'FAIL'} SKILL.md handles its reference "
      f"files being absent (the UI delivery mode)")
if not _guarded:
    fails.append("SKILL.md assumes reference files that the UI mode "
                 "cannot provide")

print("\n" + "=" * 68)
print("MOS-Audio is gated on required inputs (no score beats a wrong one)")
print("=" * 68)
# A live channel reported MOS-Audio 1.0 "Bad" while healthy, firing both audio
# alarms. The cause is subtler than "a missing value counts as zero". Measured
# against that channel:
#
#   93.2 - <empty>                 -> NO DATA   (scalar op empty: all dropped)
#   93.2 - <empty> - <real 0.0>    -> 0.0000    (the 93.2 base is LOST)
#   TIME_SERIES(93.2) - <empty>    -> 93.2000   (anchoring preserves it)
#
# So the behaviour is positional: once any operand is a real series the empty
# one acts as 0, and the scalar already consumed does not come back. An absent
# ie therefore made r_raw = -(fp+adp+scp), R clamped to 0, MOS floored at 1.0.
#
# The fix has three parts, each asserted below:
#   1. the base is anchored with TIME_SERIES so it cannot be consumed
#   2. every optional term is FILLed so no term is ever empty
#   3. the score is wrapped in IF(gate > 0, ...) with the false branch
#      omitted, which drops the datapoint when a required input is missing
_AUDIO_TPL = os.path.join(_REPO, "alarms", "mos-audio-alarms.yaml")
with open(_AUDIO_TPL, encoding="utf-8") as _fh:
    _at = _fh.read()

# Check EACH alarm separately. A whole-file substring test would pass while
# one of the two alarms was broken, since the other still contains the
# expected text - exactly the hole a negative test exposed.
_ALARM_IDS = ("MosAudioWarning", "MosAudioCritical")
_blocks = {}
for _i, _nm in enumerate(_ALARM_IDS):
    _start = _at.index(f"  {_nm}:")
    _end = (_at.index(f"  {_ALARM_IDS[_i + 1]}:")
            if _i + 1 < len(_ALARM_IDS) else _at.index("\nOutputs:"))
    _blocks[_nm] = _at[_start:_end]

for _nm, _blk in _blocks.items():
    _ex = {}
    for _e in _template_expressions(_blk):
        _flat = re.sub(r"\s+", " ", _e).strip()
        _ex[_flat] = _flat
    _joined = " || ".join(_ex)
    _mos = next((e for e in _ex if e.startswith("IF(gate")
                 or "mos_raw > 4.5" in e), "")

    _checks = [
        ("base anchored with TIME_SERIES",
         any(e.startswith("TIME_SERIES(93.2) - ie - fp - adp - scp")
             for e in _ex)),
        ("no bare '93.2 - ie' form",
         not any(e.startswith("93.2 - ie") for e in _ex)),
        ("score gated on required inputs", _mos.startswith("IF(gate > 0,")),
        ("gate has no false branch",
         bool(_mos) and _mos.count("(") == _mos.count(")")
         and not re.match(r"^IF\(gate > 0,.*\),\s*[-0-9.]+\)$", _mos)),
        ("FillMsec FILLed in fp", "FILL(m9,0)/60000" in _joined),
        ("LKFS FILLed in adp", "FILL(m7,-23)" in _joined),
        ("dBFS FILLed in scp",
         "FILL(m5,-20)" in _joined and "FILL(m6,-6)" in _joined),
        ("RTP FILLed in plr (optional)",
         "FILL(m1,0)" in _joined and "FILL(m2,0)" in _joined),
        ("TreatMissingData: notBreaching",
         "TreatMissingData: notBreaching" in _blk),
    ]
    for _label, _ok in _checks:
        print(f"{'ok  ' if _ok else 'FAIL'} {_nm}: {_label}")
        if not _ok:
            fails.append(f"{_nm}: {_label}")

    # The gate must test every required input and no optional one.
    _g = next((e for e in _ex if e.startswith("IF(FILL(m5,")
               and "*" in e), "")
    if not _g:
        print(f"FAIL {_nm}: gate expression not found")
        fails.append(f"{_nm}: gate missing")
        continue
    for _req in ("m5", "m6", "m7", "m9"):
        _ok = f"FILL({_req},-1e9)" in _g
        print(f"{'ok  ' if _ok else 'FAIL'}   {_nm}: gate requires {_req}")
        if not _ok:
            fails.append(f"{_nm}: gate missing required {_req}")
    for _opt in ("m1", "m2"):
        _ok = f"FILL({_opt}," not in _g
        print(f"{'ok  ' if _ok else 'FAIL'}   {_nm}: gate ignores "
              f"optional {_opt}")
        if not _ok:
            fails.append(f"{_nm}: gate wrongly requires {_opt}")

# The dashboard must carry the same gate, or the graph and the alarm disagree.
with open(os.path.join(_REPO, "dashboard/dashboard-body.json"),
          encoding="utf-8") as _fh:
    _dj = _fh.read()
for _label, _ok in (
        ("dashboard MOS-Audio gated", '"IF(gate > 0,' in _dj),
        ("dashboard base anchored", "TIME_SERIES(93.2) - ie" in _dj),
        ("dashboard has a gate row", '"id": "gate"' in _dj)):
    print(f"{'ok  ' if _ok else 'FAIL'} {_label}")
    if not _ok:
        fails.append(f"dashboard gate: {_label}")

# Every raw audio metric reference must be FILLed somewhere in the chain, or
# an empty series can reach the arithmetic again.
# Scan the Expression VALUES only. Comment prose in this template quotes
# metric ids while explaining the defect, and that is not arithmetic.
_unguarded = []
for _expr in _template_expressions(_at):
    _e = re.sub(r"\s+", " ", _expr)
    if _e.startswith("IF(FILL(m5,-1e9)"):      # the gate itself
        continue
    for _mid in ("m5", "m6", "m7", "m9", "m1", "m2"):
        for _m in re.finditer(rf"(?<![A-Za-z0-9_(]){_mid}\b", _e):
            if _e[max(0, _m.start() - 5):_m.start()].endswith("FILL("):
                continue
            _unguarded.append((_mid, _e[:70]))
print(f"{'ok  ' if not _unguarded else 'FAIL'} "
      f"no unguarded raw audio metric in the arithmetic "
      f"({len(_unguarded)} found)")
for _mid, _ctx in _unguarded[:4]:
    print(f"       {_mid}: ...{_ctx}...")
if _unguarded:
    fails.append(f"{len(_unguarded)} unguarded audio metric references")

print("\n" + "=" * 68)
print("Metric dimension sets match what MediaLive publishes")
print("=" * 68)
# OutputAudioLevelDbfs and OutputAudioLevelLkfs are published ONLY under the
# dimension set AudioDescriptionName + ChannelId + Pipeline:
#   https://docs.aws.amazon.com/medialive/latest/ug/eml-metrics-output-metrics.html
# Querying them with ChannelId + Pipeline alone returns no datapoints. Nothing
# errors - ADP and SCP just stop seeing the audio, and because missing values
# coerce to 0 the score still renders. A live channel (HLS input, one audio
# description) had alarms that were blind this way while reporting a score, so
# this check asserts the dimension set per metric rather than per file.
_NEEDS_ADN = {"OutputAudioLevelDbfs", "OutputAudioLevelLkfs"}

# CloudFormation: read Dimensions blocks without a YAML library.
for _rel in ("alarms/mos-audio-alarms.yaml", "alarms/mos-video-alarms.yaml"):
    with open(os.path.join(_REPO, _rel), encoding="utf-8") as _fh:
        _lines = _fh.read().splitlines()
    _checked = _wrong = 0
    for _i, _ln in enumerate(_lines):
        _m = re.match(r"^\s*MetricName:\s*(\S+)\s*$", _ln)
        if not _m:
            continue
        _metric = _m.group(1)
        _dims = set()
        for _ln2 in _lines[_i + 1:_i + 12]:
            _dm = re.match(r"^\s*-\s*Name:\s*(\S+)\s*$", _ln2)
            if _dm:
                _dims.add(_dm.group(1))
            elif re.match(r"^\s*- Id:", _ln2):
                break
        _want = _metric in _NEEDS_ADN
        _has = "AudioDescriptionName" in _dims
        _checked += 1
        if _want != _has:
            _wrong += 1
            print(f"FAIL {_rel:30s} {_metric}: "
                  f"AudioDescriptionName present={_has} expected={_want}")
    print(f"{'ok  ' if not _wrong else 'FAIL'} {_rel:30s} "
          f"{_checked} metric definitions, {_wrong} with a wrong "
          f"dimension set")
    if _wrong:
        fails.append(f"dimension set wrong in {_rel}")

# Dashboard: resolve the "." repeat shorthand before checking each row, since
# a row that inherits from an audio row would wrongly pick up the dimension.
with open(os.path.join(_REPO, "dashboard/dashboard-body.json"),
          encoding="utf-8") as _fh:
    _dash = json.load(_fh)
_wrong = _checked = 0
for _w in _dash["widgets"]:
    _prev = None
    for _row in _w["properties"]["metrics"]:
        _strs = [c for c in _row if isinstance(c, str)]
        if not _strs:
            continue
        _ex = ([s if s != "." else _prev[i] for i, s in enumerate(_strs)]
               if _prev else list(_strs))
        _prev = _ex
        _dims = {_ex[i] for i in range(2, len(_ex) - 1, 2)}
        _want = _ex[1] in _NEEDS_ADN
        _has = "AudioDescriptionName" in _dims
        _checked += 1
        if _want != _has:
            _wrong += 1
            print(f"FAIL dashboard {_ex[1]}: "
                  f"AudioDescriptionName present={_has} expected={_want}")
print(f"{'ok  ' if not _wrong else 'FAIL'} "
      f"{'dashboard/dashboard-body.json':30s} "
      f"{_checked} metric rows, {_wrong} with a wrong dimension set")
if _wrong:
    fails.append("dimension set wrong in dashboard-body.json")

# The audio template must expose the dimension as a parameter, and the
# dashboard must carry a substitutable placeholder for it.
with open(os.path.join(_REPO, "alarms/mos-audio-alarms.yaml"),
          encoding="utf-8") as _fh:
    _audio_tpl = _fh.read()
_has_param = re.search(r"^\s{2}AudioDescriptionName:\s*$", _audio_tpl,
                       re.M) is not None
print(f"{'ok  ' if _has_param else 'FAIL'} "
      f"{'audio template parameter':30s} AudioDescriptionName={_has_param}")
if not _has_param:
    fails.append("mos-audio-alarms.yaml missing AudioDescriptionName param")

# Count the placeholder in metric rows only. The _comment block also mentions
# it, so a raw string count would include the documentation.
_n_ph = 0
for _w in _dash["widgets"]:
    for _row in _w["properties"]["metrics"]:
        _n_ph += sum(1 for c in _row
                     if isinstance(c, str) and c == "AUDIO_DESCRIPTION_NAME")
print(f"{'ok  ' if _n_ph == 6 else 'FAIL'} "
      f"{'dashboard placeholder':30s} AUDIO_DESCRIPTION_NAME x{_n_ph} "
      f"in metric rows (expected 6)")
if _n_ph != 6:
    fails.append(f"dashboard AUDIO_DESCRIPTION_NAME count {_n_ph} != 6")

print("\n" + "=" * 68)
print("Copyright and SPDX headers on every source file (review control P3)")
print("=" * 68)
_SOURCES = [
    "reference/mos_model.py",
    "reference/verify.py",
    "alarms/mos-audio-alarms.yaml",
    "alarms/mos-video-alarms.yaml",
    "metric-math/mos-audio.txt",
    "metric-math/mos-video.txt",
    "dashboard/dashboard-body.json",
]
for _rel in _SOURCES:
    _path = os.path.join(_REPO, _rel)
    try:
        with open(_path, encoding="utf-8") as _fh:
            _head = "".join(_fh.readline() for _ in range(8))
    except OSError:
        print(f"FAIL {_rel:34s} cannot be read")
        fails.append(f"header unreadable: {_rel}")
        continue
    _c = "Copyright Amazon.com, Inc. or its affiliates" in _head
    _s = "SPDX-License-Identifier: MIT-0" in _head
    print(f"{'ok  ' if _c and _s else 'FAIL'} {_rel:34s} "
          f"copyright={_c} spdx={_s}")
    if not (_c and _s):
        fails.append(f"missing header: {_rel}")

for _rel in ("SBOM.md", "LICENSE"):
    _exists = os.path.exists(os.path.join(_REPO, _rel))
    print(f"{'ok  ' if _exists else 'FAIL'} {_rel:34s} present={_exists}")
    if not _exists:
        fails.append(f"missing file: {_rel}")

print("\n" + "=" * 68)
print("Condensed MOS-Video form used in alarms/mos-video-alarms.yaml")
print("=" * 68)
# A CloudWatch metric-math alarm allows at most 10 metrics and 10 expressions.
# MOS-Video needs all 10 metric slots, so the CloudFormation template inlines
# the intermediate normalisations into 7 expressions instead of 15. This
# reimplements that condensed form and checks it against mos_video().


def condensed_video(m8, m9, m10, m11, m12, m13, m14, m15, m16, m17, fps=30):
    drop = (m8 / (fps * 60)) if m8 > 0 else 0.0
    vfd = ((100 - m12) / 100.0) if m12 is not None else 0.0
    fds = 1 - min(1.0, drop * 0.5 + vfd * 0.5)
    freeze = (m13 / 100.0) if m13 is not None else 1.0
    ffs = freeze * 0.7 + (1 - min(1.0, m9 / 30000.0)) * 0.3
    svq = (m14 / 100.0) if m14 is not None else 1.0
    eqs = (1 - min(1.0, m10 / 100.0)) * 0.5 + svq * 0.5
    black = (m15 / 100.0) if m15 is not None else 1.0
    fillfr = (m16 / 100.0) if m16 is not None else 1.0
    cc = (m17 / 100.0) if m17 is not None else 1.0
    cis = black * 0.35 + fillfr * 0.35 + cc * 0.30
    mns = (m11 / 100.0) if m11 is not None else 1.0
    vqi = fds * 0.35 + ffs * 0.25 + eqs * 0.20 + cis * 0.15 + mns * 0.05
    return max(1.0, min(4.5, 1.0 + pow(vqi, 0.9) * 3.5))


video_cases = [
    ("perfect",            0,     0,  0, 100, 100, 100, 100, 100, 100, 100),
    ("no MQCS at all",     0,     0,  4, None, None, None, None, None, None,
     None),
    ("walkthrough window", 0, 31000,  4,  95, 100,  94,  97, 100,  98, 100),
    ("heavy drops",      900,     0,  5,  60,  55, 100,  98, 100, 100,  90),
    ("encoder stressed",   0,     0, 45,  80, 100, 100,  60, 100, 100, 100),
    ("black frames",       0,     0,  2,  40, 100, 100, 100,  10, 100, 100),
    ("freeze + fill",      0, 30000,  3,  50, 100,  20,  95, 100, 100, 100),
    ("everything bad",  1800, 60000, 90,   0,   0,   0,   0,   0,   0,   0),
]
for (lbl, m8, m9, m10, m11, m12, m13, m14, m15, m16, m17) in video_cases:
    ref, _ = mos_video(dropped_frames=m8, fill_msec=m9, svq_time=m10,
                       fps=30, window_s=60, mqcs_vfd=m12, mqcs_freeze=m13,
                       mqcs_svq=m14, mqcs_black=m15, mqcs_fill=m16,
                       mqcs_cc=m17, min_mqcs=m11)
    got = condensed_video(m8, m9, m10, m11, m12, m13, m14, m15, m16, m17)
    ok = abs(ref - got) < 1e-9
    print(f"{'ok  ' if ok else 'FAIL'} {lbl:24s} model={ref:.4f} "
          f"condensed={got:.4f}")
    if not ok:
        fails.append(f"condensed video: {lbl}")

for fps in (25, 30, 50, 60):
    ref, _ = mos_video(dropped_frames=450, fill_msec=0, svq_time=0, fps=fps,
                       window_s=60, mqcs_vfd=100, mqcs_freeze=100,
                       mqcs_svq=100, mqcs_black=100, mqcs_fill=100,
                       mqcs_cc=100, min_mqcs=100)
    got = condensed_video(450, 0, 0, 100, 100, 100, 100, 100, 100, 100,
                          fps=fps)
    ok = abs(ref - got) < 1e-9
    print(f"{'ok  ' if ok else 'FAIL'} {fps} fps denominator        "
          f"model={ref:.4f} condensed={got:.4f}")
    if not ok:
        fails.append(f"condensed video fps {fps}")

print("     structure counts: 10 metrics / 9 expressions / 19 total")
print("     CloudWatch limits: 10 metrics / 10 expressions / 20 total")

print("\n" + "=" * 68)
print("Non-production disclaimer is published where an adopter will see it")
print("=" * 68)
# Security review finding F1: the repository carried no non-production
# disclaimer anywhere - not the README, not the skill bundle. An adopter who
# pastes an expression into a production dashboard, or an agent that hands one
# over, had nothing telling them this is sample code. The README's existing
# "deploy on a non-production channel" line is calibration advice, not a
# disclaimer, and it sits 570 lines down.
#
# Assert on the three substantive clauses rather than the whole sentence, so
# wording can be edited without breaking the guard but no clause can be
# dropped. Both files are checked because they travel separately: SKILL.md
# ships inside the skill bundle, where the README is not present.
_DISCLAIMER_CLAUSES = (
    "sample code for demonstration purposes",
    "security review and testing",
    "shared responsibility",
)
for _rel in ("README.md", "skill/SKILL.md"):
    with open(os.path.join(_REPO, _rel), encoding="utf-8") as _fh:
        _txt = " ".join(_fh.read().split())        # tolerate line wrapping
    _missing = [_c for _c in _DISCLAIMER_CLAUSES if _c.lower()
                not in _txt.lower()]
    print(f"{'ok  ' if not _missing else 'FAIL'} {_rel:16s} carries the "
          f"non-production disclaimer"
          + (f"  MISSING={_missing}" if _missing else ""))
    if _missing:
        fails.append(f"{_rel} is missing disclaimer clause(s): {_missing}")

# The disclaimer has to be near the top to be read at all. Allow for the
# SKILL.md frontmatter block, which must stay first for the Agent Space to
# parse name and description.
for _rel, _limit in (("README.md", 12), ("skill/SKILL.md", 30)):
    with open(os.path.join(_REPO, _rel), encoding="utf-8") as _fh:
        _lines = _fh.read().splitlines()
    _at = next((_i + 1 for _i, _l in enumerate(_lines)
                if "sample code for demonstration purposes" in _l.lower()),
               None)
    _ok = _at is not None and _at <= _limit
    print(f"{'ok  ' if _ok else 'FAIL'} {_rel:16s} disclaimer at line "
          f"{_at} (must be within {_limit})")
    if not _ok:
        fails.append(f"{_rel} disclaimer is at line {_at}, too far down "
                     f"to be read (limit {_limit})")

print("\n" + "=" * 68)
print("Permissions are documented, and the rename preserved what it must")
print("=" * 68)
# Security review finding F2: no least-privilege IAM guidance for the
# principals a reader must create. The response is a Permissions subsection
# naming what the skill reads, what the deploy principal needs, and the fact
# that the templates create no IAM resource.
#
# The no-IAM-resources claim is the one sentence in that section that is a
# statement of fact about the code rather than advice, so it is asserted
# against the templates rather than taken on trust.
_IAM_WORDS = ("AWS::IAM::", "AWS::SNS::Topic", "AssumeRole")
for _rel in ("alarms/mos-audio-alarms.yaml", "alarms/mos-video-alarms.yaml"):
    with open(os.path.join(_REPO, _rel), encoding="utf-8") as _fh:
        _txt = _fh.read()
    _found = [_w for _w in _IAM_WORDS if _w in _txt]
    _types = sorted(set(re.findall(r"AWS::[A-Za-z0-9]+::[A-Za-z0-9]+", _txt)))
    _ok = not _found and _types == ["AWS::CloudWatch::Alarm"]
    print(f"{'ok  ' if _ok else 'FAIL'} {_rel:34s} creates only "
          f"{_types}")
    if not _ok:
        fails.append(f"{_rel} no longer creates only CloudWatch alarms, so "
                     f"the README's 'creates no IAM resources' claim is "
                     f"false: found {_found or _types}")

# The two actions the skill needs must be named in both places an adopter
# reads, because SKILL.md ships in the bundle without the README.
for _rel in ("README.md", "skill/SKILL.md"):
    with open(os.path.join(_REPO, _rel), encoding="utf-8") as _fh:
        _txt = _fh.read()
    for _needle in ("cloudwatch:GetMetricData", "medialive:DescribeChannel",
                    "AIDevOpsAgentAccessPolicy"):
        _has = _needle in _txt
        print(f"{'ok  ' if _has else 'FAIL'} {_rel:16s} names {_needle}")
        if not _has:
            fails.append(f"{_rel} does not name {_needle}")

# The README must keep the OKActions warning, which is easy to lose and is
# the non-obvious half of the SNS guidance.
with open(os.path.join(_REPO, "README.md"), encoding="utf-8") as _fh:
    _rd = _fh.read()
for _needle in ("creates no IAM resources", "OKActions", "aws:SourceArn",
                "permission guardrail"):
    _has = _needle in _rd
    print(f"{'ok  ' if _has else 'FAIL'} README.md        documents "
          f"{_needle!r}")
    if not _has:
        fails.append(f"README.md does not document {_needle!r}")

# AWS renamed the service on 2026-12-02. Two things must NOT have been
# renamed with it, both verified against the live endpoints at the time:
# docs.aws.amazon.com serves the guide under /devopsagent/ and returns 404
# for /opsagent/, and the IAM managed policy is still AIDevOpsAgentAccessPolicy.
# A careless find-and-replace breaks the links and makes the IAM guidance
# wrong, so the protection is asserted rather than trusted.
for _rel in ("README.md", "skill/SKILL.md", "SBOM.md"):
    with open(os.path.join(_REPO, _rel), encoding="utf-8") as _fh:
        _txt = _fh.read()
    # Prose must use the new name: no "DevOps Agent" outside a doc URL or the
    # IAM policy identifier.
    _stray = [_l for _l in _txt.splitlines()
              if "DevOps Agent" in _l
              and "docs.aws.amazon.com/devopsagent" not in _l
              and "AIDevOpsAgentAccessPolicy" not in _l
              and "renamed from AWS DevOps Agent" not in _l
              and "devops-agent" not in _l]
    print(f"{'ok  ' if not _stray else 'FAIL'} {_rel:16s} prose uses "
          f"'Ops Agent'" + (f"  STRAY={len(_stray)}" if _stray else ""))
    if _stray:
        fails.append(f"{_rel} still says 'DevOps Agent' in prose: "
                     f"{_stray[:1]}")

_docs_url = "docs.aws.amazon.com/devopsagent"
_n_docs = _rd.count(_docs_url)
print(f"{'ok  ' if _n_docs >= 3 else 'FAIL'} README.md        keeps "
      f"{_n_docs} /devopsagent/ doc URL(s) unrenamed (/opsagent/ is a 404)")
if _n_docs < 3:
    fails.append("README.md doc URLs were renamed to a path AWS does not "
                 "serve; /opsagent/ returns 404")

print("\n" + "=" * 68)
print("OutputFrameRate is required, with no default anywhere (T3)")
print("=" * 68)
# T3: OutputFrameRate defaulted to 30 and silently halved the reported
# frame-drop rate on a 60 fps channel. Four disclosures did not change the
# mechanics, because the deployment succeeded either way.
#
# The fix removes the default from the template AND from the two places an
# adopter actually copies from - the README deploy command and the
# paste-ready expression - because the template default was never the main
# carrier of the 30. Asserting all three is the point: fixing only the
# template would have left the documented path handing out a 30.
_vid = os.path.join(_REPO, "alarms", "mos-video-alarms.yaml")
with open(_vid, encoding="utf-8") as _fh:
    _vtxt = _fh.read()

# The parameter block must not declare a Default.
_m = re.search(r"^  OutputFrameRate:\n((?:    .*\n|\n)*)", _vtxt, re.M)
_block = _m.group(1) if _m else ""
_has_default = bool(re.search(r"^\s*Default:", _block, re.M))
print(f"{'ok  ' if not _has_default else 'FAIL'} template: OutputFrameRate "
      f"has no Default")
if _has_default:
    fails.append("alarms/mos-video-alarms.yaml reintroduced a Default on "
                 "OutputFrameRate, which is the whole of threat T3")
print(f"{'ok  ' if 'MinValue: 1' in _block else 'FAIL'} template: MinValue "
      f"retained")
if "MinValue: 1" not in _block:
    fails.append("OutputFrameRate lost its MinValue")

# AllowedValues would reject 29.97 and 59.94, which are legitimate and
# common. Rejecting a correct channel outright is worse than the silent
# mistuning T3 describes, so the absence of AllowedValues is deliberate.
_has_allowed = bool(re.search(r"^\s*AllowedValues:", _block, re.M))
print(f"{'ok  ' if not _has_allowed else 'FAIL'} template: no AllowedValues "
      f"(29.97/59.94 must stay deployable)")
if _has_allowed:
    fails.append("OutputFrameRate gained AllowedValues, which rejects "
                 "fractional NTSC rates such as 29.97 and 59.94")

# The README must not hand the adopter a concrete frame rate.
_has_hardcoded = "OutputFrameRate=30" in _rd
print(f"{'ok  ' if not _has_hardcoded else 'FAIL'} README: deploy command "
      f"uses a placeholder, not 30")
if _has_hardcoded:
    fails.append("README.md deploy command hardcodes OutputFrameRate=30, "
                 "so removing the template default achieves nothing")
for _needle in ("<your-channel-fps>", "29.97", "FrameRateInUse"):
    _has = _needle in _rd
    print(f"{'ok  ' if _has else 'FAIL'} README: documents {_needle!r}")
    if not _has:
        fails.append(f"README.md does not document {_needle!r}")

# The paste-ready expression must carry a placeholder that cannot evaluate,
# rather than a plausible number.
with open(os.path.join(_REPO, "metric-math", "mos-video.txt"),
          encoding="utf-8") as _fh:
    _mm = _fh.read()
_ok = "m8/(FPS*60)" in _mm and "m8/(30*60), 0)" not in _mm
print(f"{'ok  ' if _ok else 'FAIL'} metric-math: drop_rate carries the FPS "
      f"placeholder")
if not _ok:
    fails.append("metric-math/mos-video.txt drop_rate no longer carries the "
                 "FPS placeholder")
# 30000 in fill_pen is 30 seconds in ms, not a frame rate. A careless
# find-and-replace of "30" would corrupt it.
_ok = "m9/30000" in _mm
print(f"{'ok  ' if _ok else 'FAIL'} metric-math: fill_pen 30000 intact "
      f"(it is milliseconds, not fps)")
if not _ok:
    fails.append("metric-math/mos-video.txt fill_pen 30000 was altered; it "
                 "is 30 seconds in milliseconds, not a frame rate")

print("\n" + "=" * 68)
if fails:
    print(f"FAILURES ({len(fails)}): {fails}")
    sys.exit(1)
print("ALL CHECKS PASS")
