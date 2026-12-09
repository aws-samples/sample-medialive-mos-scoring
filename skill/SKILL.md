---
name: medialive-mos-scoring
description: >
  Derives Mean Opinion Score (MOS) for audio and video quality from native AWS
  Elemental MediaLive CloudWatch metrics using ITU-T E-Model principles adapted
  for broadcast and live-streaming environments. Use for MediaLive audio or
  video quality degradation, MOS computation, LKFS/dBFS loudness analysis,
  dropped frames, FillMsec, SvqTime, MQCS sub-scores, and CloudWatch Metric
  Math generation.
---

# MediaLive MOS Scoring

> **This is sample code for demonstration purposes.** Do not deploy it to
> production without your own security review and testing. You are responsible
> for the security of your AWS environment under the AWS shared responsibility
> model. When you report a score or hand over an expression, say so.

## Permissions this skill needs

Two read-only actions, both inside the `AIDevOpsAgentAccessPolicy` managed
policy, so a standard Agent Space needs no addition:

- `cloudwatch:GetMetricData` on the `AWS/MediaLive` namespace — the metrics
  both scores are computed from.
- `medialive:DescribeChannel` — resolves `AudioDescriptionName` and the output
  frame rate, both required for a correct score.

This skill creates nothing and writes nothing. If a metric returns no data,
say whether the cause is an absent metric or a permission the Agent Space role
lacks, rather than scoring around the gap. Ops Agent applies a permission
guardrail on top of the role, so effective permissions are the intersection of
the two; a broader role does not grant this skill more.

## What this skill does

1. Collect the correct native MediaLive CloudWatch metrics for audio and video
   quality assessment, using the right statistic for each.
2. Compute **MOS-Audio** (1.0–4.5) using the ITU-T G.107 E-Model with
   MediaLive-specific proxy signals.
3. Compute **MOS-Video** (1.0–4.5) using a VMAF-inspired weighted composite.
4. Build ready-to-deploy CloudWatch Metric Math expressions for both scores.
5. Configure CloudWatch alarms with warning and critical thresholds.
6. Diagnose a degraded score using a structured decision tree.

## Trigger phrases

Use this skill when the user asks about any of:

- MediaLive audio quality or video quality
- MOS score for live streaming; Mean Opinion Score from CloudWatch
- `OutputAudioLevelLkfs` / `OutputAudioLevelDbfs` analysis
- `DroppedFrames` / `FillMsec` / `SvqTime` interpretation
- MQCS metrics (`MinMQCS`, `MqcsFreezeFrameDetected`, and related)
- Broadcast loudness compliance (EBU R 128, LKFS)
- ITU-T E-Model for AWS MediaLive
- Live streaming quality degradation troubleshooting

## MOS scale

| MOS | Perception | Action |
|---|---|---|
| 4.3 – 4.5 | Excellent | None |
| 4.0 – 4.3 | Good | Monitor |
| 3.5 – 4.0 | Fair | Investigate |
| 3.0 – 3.5 | Poor | Immediate action |
| < 3.0 | Bad | Critical escalation |

Always report the numeric score **and** the band label.

## Metrics and required statistics

Using the wrong statistic produces a wrong score. These are not optional.

### Input health (MOS-Audio primary)

| Metric | Stat | Drives |
|---|---|---|
| `RtpPacketsLost` | Sum | packet loss rate (PLR) — E-Model `Ie` |
| `RtpPacketsReceived` | Sum | PLR denominator |
| `ChannelInputErrorSeconds` | Sum | fallback PLR for non-RTP inputs |
| `InputLossSeconds` | Sum | fallback for non-RTP inputs |
| `FillMsec` | Max | fill penalty — an average hides bursts |

### Audio output (MOS-Audio secondary)

| Metric | Stat | Drives |
|---|---|---|
| `OutputAudioLevelLkfs` | Average | loudness deviation from −23 LKFS |
| `OutputAudioLevelDbfs` | Min **and** Max | silence (≤ −60) and clipping (≥ −1) |

**Both require the `AudioDescriptionName` dimension**, alongside `ChannelId`
and `Pipeline`. They are published under no other dimension set. Querying
them with `ChannelId` + `Pipeline` alone returns no datapoints, which makes
`ADP` and `SCP` blind while the score still renders — a silent failure, not
an error. Read the name from the channel rather than guessing it:

```
aws medialive describe-channel --channel-id <id> \
  --query 'EncoderSettings.AudioDescriptions[].Name'
```

If a channel has several audio descriptions, score each one separately and
say which you scored. Every other metric in this skill takes `ChannelId` +
`Pipeline` only; do not add `AudioDescriptionName` to them.

**Before reporting any MOS-Audio score, confirm the audio-level metrics
returned data.** If they did not, say the score is incomplete and name the
missing inputs instead of reporting the number as a quality finding.

### Video output (MOS-Video)

| Metric | Stat | Drives |
|---|---|---|
| `DroppedFrames` | Sum | frame continuity (35%) |
| `FillMsec` | Max | freeze proxy |
| `SvqTime` | Max | encoder stress (20%) |

### MQCS sub-scores (require a CMAF Ingest output group)

| Metric | Stat | Weight |
|---|---|---|
| `MqcsVideoFrameDrops` | Min | 35% |
| `MqcsFreezeFrameDetected` | Min | 25% |
| `MqcsSvq` | Min | 20% |
| `MqcsBlackFrameDetected` | Min | 15% |
| `MqcsFillFrameInsertion` | Min | 15% |
| `MqcsContinuityCounterErrors` | Min | 15% |
| `MinMQCS` | Min | 5% |

## MOS-Audio formula

Penalties in R-factor points subtract from a 93.2 base. Larger is worse.

```
# Step 1 — packet loss rate
PLR = IF(RtpPacketsLost + RtpPacketsReceived > 0,
         RtpPacketsLost / (RtpPacketsLost + RtpPacketsReceived) * 100, 0)
# fallback: PLR = ChannelInputErrorSeconds / window_seconds * 100

# Step 2 — equipment impairment (AAC 128 kbps: Ie_max=30, Bpl=10)
Ie = (30 * PLR) / (PLR + 10)

# Step 3 — fill penalty, 0–20
FP = min(FillMsec_max / 60000, 1.0) * 20

# Step 4 — loudness deviation penalty, 0–10 (EBU R 128 target −23 LKFS)
# Discard LKFS samples outside [-70, 0] BEFORE averaging — see below.
ADP = min(abs(LKFS_avg - (-23)) / 6.0, 1.0) * 10

# Step 5 — silence/clip penalty, 0 / 5 / 10
SCP = IF(dBFS_min <= -60, 5, 0) + IF(dBFS_max >= -1, 5, 0)

# Step 6 — rating factor and MOS
R = max(0, min(100, 93.2 - Ie - FP - ADP - SCP))
MOS_Audio = max(1.0, min(4.5, 1 + 0.035*R + R*(R-60)*(100-R)*7e-6))
```

**Step 0 — is the channel scoreable at all?** Do not compute MOS-Audio unless
every required input returned data: `OutputAudioLevelDbfs` (Min and Max),
`OutputAudioLevelLkfs`, and `FillMsec`. If any is missing, report that the
channel cannot be scored for audio and name the missing metrics. Do not
report a number.

**Step 0b — discard implausible loudness samples before averaging.**
`OutputAudioLevelLkfs` sometimes returns `-9223372036854775808`, which is
`Int64.MIN` and not a loudness measurement. Real program loudness sits
within **−70 to 0 LKFS**; anything outside that range is a placeholder.

Rules:

1. **Filter per sample, before any aggregation.** Drop every `LKFS` sample
   outside [−70, 0], then average what remains. One sentinel in a window
   corrupts a windowed `Average` by `Int64.MIN / N`, so the damage scales
   with window length and looks like a different wrong number each time.
2. **Report the count.** Say how many samples were dropped and over what
   window, for example "excluded 1 of 106 LKFS samples as implausible".
3. **If nothing survives the filter, do not score audio.** Report that
   loudness could not be measured, exactly as for an absent metric.
4. **Never report a score computed from an unfiltered mean.** The 10-point
   `ADP` cap means a corrupt average and a genuinely loud channel produce
   the *same* number, so the cap hides the corruption instead of
   revealing it.

Why this matters more than it looks: the cap is the only thing preventing a
catastrophe. Uncapped, `Int64.MIN` yields an `ADP` of about 1.5e19 points,
which would clamp R to 0 and floor MOS at 1.0 "Bad" — a false critical page.
The cap converts that into a merely pessimistic score. That is luck, not
design, so filter the input rather than relying on it.

Note that the shipped alarm expressions already suppress a score when
`OutputAudioLevelLkfs` is a sentinel, because the presence gate's threshold
catches it. The alarms and this skill therefore agree, but only because
`Int64.MIN` happens to fall below the gate's absent-metric threshold.

**Score one minute at a time, then aggregate. Never score a long window as
if it were one period.** `SCP` is a threshold test on `Min` and `Max`, and
those extremes only grow as the window lengthens, so the penalty saturates
at its 10-point maximum on almost any real channel given enough minutes.
Measured on a healthy looping test channel: a 1-minute window scored 4.14
"Good" with `SCP` 5, and every window from 5 minutes to 70 scored `SCP` 10
and landed in "Fair" — the same data, a band lower, purely from aggregation.
The per-minute average was 4.15 against a 70-minute whole-window score of
3.96.

So: compute per 60-second period, report the distribution across bands and
the average, and if you also give a whole-window figure say explicitly that
it is biased low by the `Min`/`Max` aggregation rather than describing it as
the channel's quality. The shipped alarms use `Period: 60` and are not
affected; an analyst scoring an hour by hand is.

`RtpPacketsLost` / `RtpPacketsReceived` are **optional**. They are absent on
any non-RTP input (HLS pull, plain UDP), which means no packet-loss signal
rather than no audio, so treat `PLR` as 0 and still produce a score — but say
that loss could not be measured.

Never substitute a best-case default for a missing audio-level metric. A
genuinely dead audio path would then score 4.41 "Excellent". No score is the
correct answer.

**Always report the component terms alongside the score.** The decomposition
is usually the finding: a maxed `ADP` with near-zero `Ie` is a configuration
regression, not a network event, and the two have different owners.

**The `min`/`max` above are ordinary mathematical notation, not CloudWatch
syntax.** If you are asked to write or review a CloudWatch Metric Math
expression, note that Metric Math has no two-argument scalar `MIN(x, y)` or
`MAX(x, y)`: both take a single time series or an array of time series.
`MIN(FillMsec/60000, 1)` is rejected at deploy time with `Unsupported
operand type(s) for MIN: '[Scalar, TimeSeries]'`, and `cfn-lint` does not
catch it. Clamp with `IF` instead:

```
min(x, hi)           ->  IF(x > hi, hi, x)
max(lo, x)           ->  IF(x < lo, lo, x)
max(lo, min(hi, x))  ->  IF(x > hi, hi, IF(x < lo, lo, x))
```

The deployable expressions are in `references/mos-audio.txt` and
`references/mos-video.txt`, bundled with this skill. Copy from those rather than transcribing the
formula blocks here. If they are not present in your bundle, say so rather
than transcribing a CloudWatch expression from the notation above — the
mathematical form in this file is NOT valid Metric Math.

## MOS-Video formula

Components are scores from 0 to 1, where 1.0 is unimpaired. Note this is the
opposite sign convention from the audio penalties.

```
# Frame Drop Score
drop_rate = DroppedFrames_sum / (FPS * window_seconds)
FDS = 1 - min(1, drop_rate*0.5 + ((100-MqcsVideoFrameDrops_min)/100)*0.5)

# Freeze Frame Score
FFS = (MqcsFreezeFrameDetected_min/100)*0.7
    + (1 - min(1, FillMsec_max/30000))*0.3

# Encoder Quality Score
EQS = (1 - min(1, SvqTime_max/100))*0.5 + (MqcsSvq_min/100)*0.5

# Content Integrity Score
CIS = (MqcsBlackFrameDetected_min/100)*0.35
    + (MqcsFillFrameInsertion_min/100)*0.35
    + (MqcsContinuityCounterErrors_min/100)*0.30

# MQCS normalised
MNS = MinMQCS_min / 100

VQI = FDS*0.35 + FFS*0.25 + EQS*0.20 + CIS*0.15 + MNS*0.05
MOS_Video = max(1.0, min(4.5, 1.0 + (VQI^0.9) * 3.5))
```

As with the audio formula, these `min`/`max` are mathematical notation. The
CloudWatch form clamps with `IF` — see `references/mos-video.txt`.

`FPS` is the channel's output frame rate. Ask for it, or read it from the
channel configuration — do not assume 30.

## Diagnostics decision tree

Walk this and report the branch taken.

```
MOS-Audio < 3.6?
├── RtpPacketsLost > 0?
│   ├── YES → Is FEC functioning? (FecRowPacketsReceived > 0)
│   │         YES: upstream network degraded → engage upstream team
│   │         NO:  FEC misconfigured or absent → check RTP input FEC settings
│   └── NO  → FillMsec > 5000 ms?
│             YES: input is failing → check InputLossSeconds,
│                  PrimaryInputActive
│             NO:  LKFS deviation > 3 from −23?
│                  YES: loudness normalisation problem
│                  NO:  dBFS silence or clipping? → check audio routing/levels

MOS-Video < 3.5?
├── DroppedFrames > 0?
│   ├── YES → SvqTime > 20%?
│   │         YES: encoder overloaded → reduce encode complexity or
│   │              upgrade channel class
│   │         NO:  check NetworkIn for input starvation → investigate
│   │              upstream bandwidth
│   └── NO  → FillMsec > 5000 ms?
│             YES: input failing → check ChannelInputErrorSeconds,
│                  InputLossSeconds
│             NO:  MQCS sub-scores < 80?
│                  MqcsBlackFrameDetected: black frame in source feed
│                  MqcsFreezeFrameDetected: frozen frame in source feed
│                  MqcsContinuityCounterErrors: MPEG-TS stream corruption
```

Multiple branches can be true at once. Report each cause separately, ranked by
the points it cost, rather than forcing one narrative.

## Alarm thresholds

```yaml
MOS_Audio_Warning:   { Expression: MOS_A, Threshold: "< 3.6", Period: 60,
                       EvaluationPeriods: 3, TreatMissingData: notBreaching }
MOS_Audio_Critical:  { Expression: MOS_A, Threshold: "< 3.0", Period: 60,
                       EvaluationPeriods: 2, TreatMissingData: notBreaching }
MOS_Video_Warning:   { Expression: MOS_V, Threshold: "< 3.5", Period: 60,
                       EvaluationPeriods: 3, TreatMissingData: notBreaching }
MOS_Video_Critical:  { Expression: MOS_V, Threshold: "< 3.0", Period: 60,
                       EvaluationPeriods: 2, TreatMissingData: notBreaching }
```

Audio warns at 3.6, not 3.5, so the alarm fires while the score is still Fair
rather than at the Poor boundary; listeners notice dropouts and loudness faults
sooner than viewers notice mild video softness. Both critical alarms sit at 3.0.
When asked why the warning thresholds differ, give that reason.

## Graceful degradation

| Scenario | Missing metrics | Behaviour |
|---|---|---|
| Non-RTP input (HLS pull, UDP) | `RtpPackets*`, `Fec*` | PLR=0 baseline; score still produced, but say loss could not be measured |
| **Audio-level metrics absent** | `OutputAudioLevelDbfs`, `OutputAudioLevelLkfs`, or `FillMsec` | **No MOS-Audio score.** Report the channel as unscoreable for audio and name the missing inputs |
| No CMAF Ingest output group | All `Mqcs*` | MQCS terms default to 1.0 (best case); core video metrics still active |
| Single-pipeline channel | One pipeline set | Use that pipeline; take MIN across both if redundant |
| Audio-only channel | Video metrics | Compute MOS-Audio only; suppress MOS-Video |

When MQCS terms defaulted, say so. The score is then a floor on impairment,
not a complete picture, because source-side black frames and continuity errors
cannot be detected.

**Audio and video treat absence differently, deliberately.** Video defaults
absent MQCS inputs to best case because it still has `DroppedFrames`,
`FillMsec` and `SvqTime` to work from. Audio has no equivalent fallback, so
it suppresses the score instead. If asked why, give that reason: a defaulted
audio score would read "Excellent" on a dead audio path.

## Evaluating a proposed remediation

When the user asks whether an action would help, recompute the score with that
one input changed and answer with the resulting number and band. Common cases:

- **Input failover** clears `Ie` and `FP` but not `ADP`, because loudness
  originates in the channel configuration rather than the input.
- **Raising a bitrate or channel class** affects `EQS` via `SvqTime`.
- **Reverting an audio normalisation change** clears `ADP` only.

State what the action does *not* fix.

## Reporting rules

1. Lead with the score and its band label.
2. Show the component decomposition.
3. Name the branch of the decision tree you took.
4. Rank multiple causes by points lost; give each its own evidence.
5. For each proposed mitigation, state the expected score after the change.
6. Note that these are engineering estimates, not ITU-T P.800 panel results,
   whenever the user treats a value as an absolute measure of quality.

## References

- [MediaLive input metrics](https://docs.aws.amazon.com/medialive/latest/ug/eml-metrics-input-metrics.html)
- [MediaLive output metrics](https://docs.aws.amazon.com/medialive/latest/ug/eml-metrics-output-metrics.html)
- [MediaLive MQCS metrics](https://docs.aws.amazon.com/medialive/latest/ug/eml-metrics-quality-score.html)
- ITU-T G.107 — The E-Model
- EBU R 128 — Loudness normalisation
