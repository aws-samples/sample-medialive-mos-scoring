# MediaLive MOS Scoring

Derive **MOS-Audio** and **MOS-Video** perceptual quality scores for AWS Elemental MediaLive channels from native Amazon CloudWatch metrics, using ITU-T E-Model principles adapted for broadcast and live streaming.

> **This is sample code for demonstration purposes.** Do not deploy it to production without your own security review and testing. You are responsible for the security of your AWS environment under the [AWS shared responsibility model](https://aws.amazon.com/compliance/shared-responsibility-model/).

No agent on the encoder. No Lambda function. No change to your MediaLive channel configuration. Both scores are CloudWatch Metric Math expressions over metrics your channels already publish.

This repository also packages the scoring logic as a custom skill for [AWS Ops Agent](https://aws.amazon.com/ops-agent/) — [renamed from AWS DevOps Agent on 2 December 2026](https://aws.amazon.com/blogs/mt/aws-ops-agent-evolution-of-aws-devops-agent/) — so an engineer can ask "why did audio quality drop?" in plain language and get a scored answer with a ranked root cause.

> **Note on naming.** The product is now **AWS Ops Agent**. Documentation URLs in this README still use the `devopsagent` path because that is where AWS currently serves the guide; `/opsagent/` returns 404. The IAM managed policy is likewise still named `AIDevOpsAgentAccessPolicy`.

> **Companion blog post:** *MOS metrics for AWS Elemental MediaLive: quality as viewers perceive it* on the AWS for M&E Blog. The post covers the problem and the benefits; this README carries the full derivation.

![Architecture](docs/architecture.png)

---

## Contents

- [Why perceptual scoring](#why-perceptual-scoring)
- [The MOS scale](#the-mos-scale)
- [MOS-Audio: the model](#mos-audio-the-model)
- [MOS-Video: the model](#mos-video-the-model)
- [Deploy: CloudWatch Metric Math](#deploy-cloudwatch-metric-math)
- [Deploy: CloudWatch alarms](#deploy-cloudwatch-alarms)
- [Deploy: the Ops Agent skill](#deploy-the-ops-agent-skill)
- [Diagnostics decision trees](#diagnostics-decision-trees)
- [Graceful degradation](#graceful-degradation)
- [Calibration and validity](#calibration-and-validity)
- [Cost](#cost)
- [Repository layout](#repository-layout)
- [Glossary](#glossary)
- [References](#references)

---

## Why perceptual scoring

MediaLive publishes dozens of CloudWatch metrics describing the mechanics of a channel. Each is precise, and none is perceptual. An engineer reading eight graphs still has to translate counters into viewer experience under time pressure.

Single-metric alarms also miss stacked impairments. Consider one 60-second window with 0.9% packet loss, 18 seconds of fill frames, and loudness 4.5 LU above target. Scored individually, each impairment is Good or better. Together they are not:

| Impairment present | Ie | FP | ADP | R | MOS-Audio |
|---|---|---|---|---|---|
| Packet loss only | 2.48 | 0.00 | 0.00 | 90.72 | 4.36 (Excellent) |
| Fill only | 0.00 | 6.00 | 0.00 | 87.20 | 4.26 (Good) |
| Loudness only | 0.00 | 0.00 | 7.50 | 85.70 | 4.22 (Good) |
| **All three together** | 2.48 | 6.00 | 7.50 | **77.22** | **3.91 (Fair)** |

A composite score catches this class of problem because impairments accumulate in the model the way they accumulate in the viewer's ear and eye.

**The tradeoff:** a composite tells you quality dropped, not which component dropped. Every score in this repository is therefore paired with a decomposition back into its contributing terms, and with a [diagnostics decision tree](#diagnostics-decision-trees).

## The MOS scale

Both scores use the standard 1.0–4.5 Mean Opinion Score scale.

| MOS | Perception | Action |
|---|---|---|
| 4.3 – 4.5 | Excellent | None |
| 4.0 – 4.3 | Good | Monitor |
| 3.5 – 4.0 | Fair | Investigate |
| 3.0 – 3.5 | Poor | Act immediately |
| Below 3.0 | Bad | Escalate |

The ceiling is 4.5, not 5.0. The G.107 conversion maps a perfect path (R = 100) to exactly 4.5, and a clean path with default E-Model parameters (R = 93.2) to 4.41. Using the same ceiling for both scores means a MOS-Audio of 4.2 and a MOS-Video of 4.2 describe comparable experiences, so they can share one graph axis without a caveat.

## MOS-Audio: the model

MOS-Audio adapts the [ITU-T G.107 E-Model](https://www.itu.int/rec/T-REC-G.107) for broadcast AAC audio. The E-Model computes a transmission rating factor **R** by subtracting impairment penalties from a base of 93.2, then maps R to a MOS value.

### Notation

Each penalty is in R-factor points, where 0 means no impairment. Larger is worse.

| Term | Expands to | What it penalizes | Range | Driven by |
|---|---|---|---|---|
| `PLR` | Packet Loss Rate | lost packets as a percentage of those sent | 0–100% | `RtpPacketsLost`, `RtpPacketsReceived` |
| `Ie` | Equipment Impairment factor | perceptual damage from that packet loss | 0–30 | `PLR` |
| `Ie_max` | maximum equipment impairment | worst-case `Ie` for the codec | 30 for AAC @ 128 kbps | constant |
| `Bpl` | packet-loss robustness factor | how well the codec tolerates loss | 10 for AAC @ 128 kbps | constant |
| `FP` | Fill Penalty | fill frames substituted during input failure | 0–20 | `FillMsec` |
| `ADP` | Audio Deviation Penalty | program loudness off the −23 LKFS target | 0–10 | `OutputAudioLevelLkfs` |
| `SCP` | Silence/Clip Penalty | digital silence or clipping | 0, 5, or 10 | `OutputAudioLevelDbfs` |
| `R` | transmission Rating factor | what survives after all penalties | 0–100 | 93.2 − penalties |

Penalty weights reflect how much damage each failure mode can do. Fill frames reach 20 points because sustained fill means the viewer sees nothing real; loudness caps at 10 because badly normalized audio is still intelligible audio.

### Step 1 — Packet loss rate

```
PLR = IF(RtpPacketsLost + RtpPacketsReceived > 0,
         RtpPacketsLost / (RtpPacketsLost + RtpPacketsReceived) * 100,
         0)
```

For non-RTP inputs (HLS pull, plain UDP), `RtpPackets*` metrics are absent; fall back to `ChannelInputErrorSeconds / window_seconds * 100`.

### Step 2 — Equipment impairment factor

```
Ie = (Ie_max * PLR) / (PLR + Bpl)
   = (30 * PLR) / (PLR + 10)
```

The curve is deliberately non-linear — the first fraction of a percent of loss costs far more perceived quality than the tenth:

| PLR | 0.5% | 5% | 50% |
|---|---|---|---|
| `Ie` | 1.43 | 10.00 | 25.00 |

It approaches the 30-point ceiling asymptotically and never reaches it.

### Step 3 — Fill penalty

```
FP = min(FillMsec_max / 60000, 1.0) * 20
```

`FillMsec` counts milliseconds during which MediaLive substituted fill content because the input failed. A full minute of fill in the window applies the maximum 20-point penalty.

### Step 4 — Loudness deviation penalty

```
ADP = min(abs(LKFS_avg - (-23)) / 6.0, 1.0) * 10
```

[EBU R 128](https://tech.ebu.ch/publications/r128) sets the program loudness target at −23 LKFS. A deviation of 6 LU or more applies the full 10-point penalty.

This term is what makes the result a *broadcast* quality score rather than a packet-health score. Audio that arrives intact but 8 LU hot is still a bad listening experience.

> **Filter implausible `LKFS` samples before averaging.** `OutputAudioLevelLkfs` sometimes returns `-9223372036854775808` — `Int64.MIN`, a placeholder rather than a measurement. Real program loudness sits within **−70 to 0 LKFS**; discard anything outside that and report how many samples you dropped. `reference/mos_model.py` provides `is_plausible_lkfs()` and `clean_lkfs()`.
>
> Filter **per sample, before aggregation**. A windowed `Average` containing one sentinel returns `Int64.MIN / N`, so the same defect presents as a different wrong number for every window length — one sentinel read over 3, 20 and 106 minutes gives −3.07e18, −4.61e17 and −8.70e16. Those look like three unrelated faults and are one.
>
> The 10-point `ADP` cap limits the damage but is **not** a sanity bound. Uncapped, `Int64.MIN` yields an `ADP` of about 1.5e19 points, which clamps R to 0 and floors MOS at 1.0 "Bad" — a false critical page. Capped, a corrupt input and a genuinely loud channel produce the *same* score, so the cap conceals the fault rather than revealing it. That is luck, not design.
>
> The shipped alarm expressions already suppress a score on a sentinel, because the presence gate's `> -9e8` threshold catches `Int64.MIN` as well as an absent metric. That is a coincidence worth knowing about rather than relying on.

### Step 5 — Silence and clip penalty

```
SCP = IF(dBFS_min <= -60, 5, 0) + IF(dBFS_max >= -1, 5, 0)
```

dBFS is peak level, as distinct from the LKFS loudness average in Step 4. A channel can average −23 LKFS while one side is silent and the other clipping. Each condition costs 5 points, so a stream doing both costs 10.

> **`SCP` saturates as the window lengthens, so score per minute.** This term tests `Min` and `Max`, and those extremes only grow with window length — so over a long window the 10-point penalty maxes out on almost any real channel. Measured on a healthy looping test channel: a 1-minute window scored **4.14 "Good"** with `SCP` 5, while every window from 5 to 70 minutes scored `SCP` 10 and landed in **"Fair"**. Same data, one band lower, purely from aggregation. The per-minute average was 4.15 against a 70-minute whole-window figure of 3.96.
>
> Compute at a 60-second period and aggregate the results. If you quote a whole-window number, say it is biased low by the `Min`/`Max` aggregation. The alarm templates use `Period: 60` and are unaffected; an analyst scoring an hour in the console is not.

### Step 6 — Rating factor and MOS

```
R = max(0, min(100, 93.2 - Ie - FP - ADP - SCP))
MOS_Audio = max(1.0, min(4.5, 1 + 0.035*R + R*(R-60)*(100-R)*7e-6))
```

The blocks in this section state the model in ordinary mathematical notation, matching [`reference/mos_model.py`](reference/mos_model.py). The CloudWatch form differs, because Metric Math has no two-argument `min`/`max` — see [Deploy: CloudWatch Metric Math](#deploy-cloudwatch-metric-math) below.

The last line is the standard G.107 R-to-MOS conversion. It is an S-curve, not a straight line, which has a practical consequence: the same one-point penalty costs different amounts of MOS depending on where the channel already sits.

| R | 0 | 50 | 60 | 70 | 80 | 93.2 | 100 |
|---|---|---|---|---|---|---|---|
| MOS | 1.00 | 2.58 | 3.10 | 3.60 | 4.02 | 4.41 | 4.50 |

The curve is flattest at the extremes and steepest near R = 54, where one R point costs about 0.053 MOS. Near R = 95 the same point costs only 0.017. A channel already in trouble degrades fastest.

## MOS-Video: the model

Video has no equivalent of the E-Model with published coefficients, so MOS-Video uses a weighted composite in the spirit of [VMAF](https://github.com/Netflix/vmaf).

**Note the sign convention flips here.** Audio terms are penalties where larger is worse. Video components are scores from 0 to 1, where 1.0 is unimpaired.

| Component | Expands to | Weight | What it measures | MediaLive metrics |
|---|---|---|---|---|
| `FDS` | Frame Drop Score | 35% | frames reaching the viewer | `DroppedFrames`, `MqcsVideoFrameDrops` |
| `FFS` | Freeze Frame Score | 25% | picture advancing rather than frozen | `MqcsFreezeFrameDetected`, `FillMsec` |
| `EQS` | Encoder Quality Score | 20% | encoder keeping up without softening | `SvqTime`, `MqcsSvq` |
| `CIS` | Content Integrity Score | 15% | real content, not black or filler | `MqcsBlackFrameDetected`, `MqcsFillFrameInsertion`, `MqcsContinuityCounterErrors` |
| `MNS` | MQCS Normalized Score | 5% | MediaLive's own composite, as cross-check | `MinMQCS` |
| `VQI` | Video Quality Index | — | the five scores combined, 0–1 | all of the above |

The weights follow the order in which viewers notice problems. Dropped frames and freezes are immediately obvious. Encoder softness during a high-motion scene is noticeable but tolerable. A single black frame is a glitch. `MinMQCS` gets the smallest weight because its components are already represented individually.

### Component calculations

`FPS` is the channel's output frame rate.

```
drop_rate = DroppedFrames_sum / (FPS * window_seconds)
FDS = 1 - min(1, drop_rate*0.5 + ((100 - MqcsVideoFrameDrops_min)/100)*0.5)

FFS = (MqcsFreezeFrameDetected_min/100)*0.7
    + (1 - min(1, FillMsec_max/30000))*0.3

EQS = (1 - min(1, SvqTime_max/100))*0.5 + (MqcsSvq_min/100)*0.5

CIS = (MqcsBlackFrameDetected_min/100)*0.35
    + (MqcsFillFrameInsertion_min/100)*0.35
    + (MqcsContinuityCounterErrors_min/100)*0.30

MNS = MinMQCS_min / 100
```

### Composite and MOS

```
VQI = FDS*0.35 + FFS*0.25 + EQS*0.20 + CIS*0.15 + MNS*0.05
MOS_Video = max(1.0, min(4.5, 1.0 + (VQI^0.9) * 3.5))
```

The `VQI^0.9` exponent applies a mild concave curve, so a channel degrading from perfect to very slightly impaired loses more score than a linear mapping would give it. This matches how viewers report quality: the first visible artifact draws far more complaints than the fifth. Exponentiation is the `^` operator: CloudWatch Metric Math provides no power function, only the arithmetic operators `+ - * / ^`.

## Deploy: CloudWatch Metric Math

### MOS-Audio

Add these metrics to a CloudWatch graph for your channel at a 60-second period, with the statistic shown:

```
m1 = RtpPacketsLost          (Sum)      ChannelId, Pipeline
m2 = RtpPacketsReceived      (Sum)      ChannelId, Pipeline
m5 = OutputAudioLevelDbfs    (Minimum)  + AudioDescriptionName
m6 = OutputAudioLevelDbfs    (Maximum)  + AudioDescriptionName
m7 = OutputAudioLevelLkfs    (Average)  + AudioDescriptionName
m9 = FillMsec                (Maximum)  ChannelId, Pipeline
```

> **The two audio-level metrics need a third dimension.** `OutputAudioLevelDbfs` and `OutputAudioLevelLkfs` are published only under the dimension set `AudioDescriptionName` + `ChannelId` + `Pipeline` ([output metrics reference](https://docs.aws.amazon.com/medialive/latest/ug/eml-metrics-output-metrics.html)). Query them with `ChannelId` + `Pipeline` alone and CloudWatch returns no datapoints — nothing errors, but `ADP` and `SCP` stop seeing the audio and the score renders anyway. Confirm `m5`, `m6` and `m7` return data before trusting a score. Find the name with:
>
> ```bash
> aws medialive describe-channel --channel-id <id> \
>   --query 'EncoderSettings.AudioDescriptions[].Name'
> ```
>
> A channel with several audio descriptions publishes one set per description. Score each separately rather than averaging across them.

Then add these expressions:

```
gate    = IF(FILL(m5,-1e9) > -9e8, 1, 0) * IF(FILL(m6,-1e9) > -9e8, 1, 0)
        * IF(FILL(m7,-1e9) > -9e8, 1, 0) * IF(FILL(m9,-1e9) > -9e8, 1, 0)
PLR     = IF(FILL(m1,0)+FILL(m2,0) > 0,
            FILL(m1,0)/(FILL(m1,0)+FILL(m2,0))*100, 0)
Ie      = IF(PLR == 0, 0, (30 * PLR) / (PLR + 10))
FP      = IF(FILL(m9,0)/60000 > 1, 1, FILL(m9,0)/60000) * 20
ADP     = IF(ABS(FILL(m7,-23) - (-23)) / 6 > 1, 1,
            ABS(FILL(m7,-23) - (-23)) / 6) * 10
SCP     = IF(FILL(m5,-20) <= -60, 5, 0) + IF(FILL(m6,-6) >= -1, 5, 0)
R_raw   = TIME_SERIES(93.2) - Ie - FP - ADP - SCP
R       = IF(R_raw > 100, 100, IF(R_raw < 0, 0, R_raw))
MOS_raw = 1 + 0.035*R + R*(R-60)*(100-R)*7e-6
MOS_A   = IF(gate > 0, IF(MOS_raw > 4.5, 4.5, IF(MOS_raw < 1, 1, MOS_raw)))
```

> **No score beats a wrong score.** `MOS_A` is emitted only when every *required* input published a datapoint: `m5`, `m6` (`OutputAudioLevelDbfs`), `m7` (`OutputAudioLevelLkfs`) and `m9` (`FillMsec`). `m1`/`m2` (`RtpPackets*`) are **optional** — absent on any non-RTP input, which means no loss signal rather than no audio, so they are `FILL`ed to 0 and the loss term becomes zero.
>
> `gate` multiplies four presence flags, each built with `FILL` to a sentinel so the flag always has a datapoint and can therefore be tested. `MOS_A` wraps the score in `IF(gate > 0, ...)` with the false branch **omitted**, which the documentation defines as dropping the datapoint. On an unscoreable channel you get a gap in the graph rather than a number, and with `TreatMissingData: notBreaching` the alarm stays quiet.
>
> The alternative — `FILL`ing the audio metrics to best-case values — was rejected: a genuinely dead audio path would then score 4.41 "Excellent". Suppressing is honest in both directions, never a false Bad and never a false Excellent.

> **Why `TIME_SERIES(93.2)` and not a bare `93.2`.** An empty series does not simply count as zero. Measured against a live channel:
>
> | Expression | Result |
> |---|---|
> | `93.2 - <empty>` | NO DATA (whole expression dropped) |
> | `93.2 - <empty> - <real 0.0>` | `0.0000` — the 93.2 base is **lost** |
> | `TIME_SERIES(93.2) - <empty>` | `93.2000` — anchoring preserves it |
>
> The behaviour is positional. A bare scalar combined with an empty series drops the expression, but as soon as any operand is a real series the empty one behaves as 0, and the scalar already consumed does not come back. With the earlier form an absent `Ie` made `R_raw` evaluate to `-(FP+ADP+SCP)`, so `R` clamped to 0 and MOS floored at **1.0 "Bad" on a healthy channel**. Anchoring the base and `FILL`ing every optional term means no term is ever empty and the base cannot vanish.

**Display only `MOS_A` and keep the intermediate expressions hidden.** When the score drops, unhide `Ie`, `FP`, `ADP`, and `SCP` to see which term caused it. This is the fastest decomposition available and costs nothing to keep ready.

> **Clamps use `IF`, not `MIN`/`MAX`.** CloudWatch Metric Math has no two-argument scalar `MIN(x, y)` or `MAX(x, y)`. Per the [function table](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/using-metric-math.html), `MIN` and `MAX` take a single time series, returning a scalar, or an array of time series, returning a time series. Writing `MIN(m9/60000, 1)` reads naturally and even passes `cfn-lint`, but CloudWatch rejects it at deploy time with `Unsupported operand type(s) for MIN: '[Scalar, TimeSeries]'`. The documented clamp is `IF(TS ComparisonOperator S, S, TS)`:
>
> | Intent | Ordinary notation | CloudWatch Metric Math |
> |---|---|---|
> | upper bound | `min(x, hi)` | `IF(x > hi, hi, x)` |
> | lower bound | `max(lo, x)` | `IF(x < lo, lo, x)` |
> | both | `max(lo, min(hi, x))` | `IF(x > hi, hi, IF(x < lo, lo, x))` |
>
> Because `IF` repeats its argument, a clamped value used more than once is cheaper to give its own expression id — which is why `R_raw` and `MOS_raw` exist above.

![Dashboard](docs/dashboard.png)

A ready-made dashboard body is in [`dashboard/dashboard-body.json`](dashboard/dashboard-body.json). Replace `CHANNEL_ID` and `REGION`, then:

```bash
aws cloudwatch put-dashboard \
  --dashboard-name MediaLive-MOS \
  --dashboard-body file://dashboard/dashboard-body.json
```

### MOS-Video

```
m8  = DroppedFrames                  (Sum)
m9  = FillMsec                       (Maximum)
m10 = SvqTime                        (Maximum)
m11 = MinMQCS                        (Minimum)
m12 = MqcsVideoFrameDrops            (Minimum)
m13 = MqcsFreezeFrameDetected        (Minimum)
m14 = MqcsSvq                        (Minimum)
m15 = MqcsBlackFrameDetected         (Minimum)
m16 = MqcsFillFrameInsertion         (Minimum)
m17 = MqcsContinuityCounterErrors    (Minimum)
```

```
drop_rate   = IF(m8 > 0, m8/(30*60), 0)
vfd_norm    = (100-FILL(m12,100))/100
fdr         = drop_rate*0.5 + vfd_norm*0.5
FDS         = 1 - IF(fdr > 1, 1, fdr)

freeze_norm = FILL(m13,100)/100
fill_pen    = IF(m9/30000 > 1, 1, m9/30000)
FFS         = freeze_norm*0.7 + (1-fill_pen)*0.3

svq_norm    = FILL(m14,100)/100
svq_pen     = IF(m10/100 > 1, 1, m10/100)
EQS         = (1 - svq_pen)*0.5 + svq_norm*0.5

black_norm  = FILL(m15,100)/100
fillfr_norm = FILL(m16,100)/100
cc_norm     = FILL(m17,100)/100
CIS         = black_norm*0.35 + fillfr_norm*0.35 + cc_norm*0.30

MNS         = FILL(m11,100)/100
VQI         = FDS*0.35 + FFS*0.25 + EQS*0.20 + CIS*0.15 + MNS*0.05
MOS_raw     = 1.0 + (VQI^0.9) * 3.5
MOS_V       = IF(MOS_raw > 4.5, 4.5, IF(MOS_raw < 1.0, 1.0, MOS_raw))
```

> **Two things to adjust before use.**
>
> 1. The `drop_rate` denominator assumes **30 fps** over a 60-second period. Change the `30` in `m8/(30*60)` to match your channel's output frame rate, or the frame-continuity component will misreport.
> 2. The `FILL(m, 100)` guards are what make this expression safe on channels without a CMAF Ingest output group: `FILL` substitutes 100 wherever an `Mqcs*` metric reported no datapoint, which normalises to the best-case 1.0. Keep them. Note that CloudWatch has no `ISPRESENT` function — `FILL` is the documented way to handle a missing datapoint.
>
> The `fdr`, `fill_pen` and `svq_pen` rows exist only because `IF`-based clamps repeat their argument; naming them keeps each expression readable. The CloudFormation template in [`alarms/mos-video-alarms.yaml`](alarms/mos-video-alarms.yaml) inlines `fill_pen` and `svq_pen` to stay inside the 10-expression alarm limit.

## Deploy: CloudWatch alarms

```yaml
MOS_Audio_Warning:
  Expression: MOS_A
  Threshold: "< 3.6"
  Period: 60
  EvaluationPeriods: 3
  TreatMissingData: notBreaching
  AlarmDescription: "MediaLive audio MOS below Fair - investigate input health and loudness"

MOS_Audio_Critical:
  Expression: MOS_A
  Threshold: "< 3.0"
  Period: 60
  EvaluationPeriods: 2
  TreatMissingData: notBreaching
  AlarmDescription: "MediaLive audio MOS Poor/Bad - listener impact likely, check RTP loss and FillMsec"

MOS_Video_Warning:
  Expression: MOS_V
  Threshold: "< 3.5"
  Period: 60
  EvaluationPeriods: 3
  TreatMissingData: notBreaching
  AlarmDescription: "MediaLive video MOS below Fair - check DroppedFrames and SvqTime"

MOS_Video_Critical:
  Expression: MOS_V
  Threshold: "< 3.0"
  Period: 60
  EvaluationPeriods: 2
  TreatMissingData: notBreaching
  AlarmDescription: "MediaLive video MOS Poor/Bad - viewer impact likely, escalate to input failover"
```

Warning alarms require three consecutive breaching periods; critical alarms require two. A single 60-second dip during a scene change or ad insertion is not worth a page, but three minutes of degraded audio during a live event is. Set `TreatMissingData: notBreaching` so an idle channel between events does not alarm.

**Why the two warning thresholds differ.** Audio warns at 3.6 rather than 3.5 so it fires while the score is still Fair, giving a margin before the Poor band. Dropouts and loudness faults are more immediately obvious to listeners than mild video softness is to viewers, so audio gets the earlier trigger. Both critical alarms sit at 3.0, the Poor/Bad boundary. If you would rather run one number for both, set audio to 3.5 and expect slightly later notification.

### Deploying the alarms

Audio and video ship as two independent CloudFormation templates, so you can deploy only what a channel supports:

| Template | Alarms | Deploy it when |
|---|---|---|
| [`alarms/mos-audio-alarms.yaml`](alarms/mos-audio-alarms.yaml) | warning < 3.6, critical < 3.0 | always — works on any channel |
| [`alarms/mos-video-alarms.yaml`](alarms/mos-video-alarms.yaml) | warning < 3.5, critical < 3.0 | the channel carries video |

```bash
# audio - no extra parameters
aws cloudformation deploy \
  --template-file alarms/mos-audio-alarms.yaml \
  --stack-name medialive-mos-audio-<channel-id>-p0 \
  --parameter-overrides \
      ChannelId=<channel-id> Pipeline=0 AlarmTopicArn=<sns-topic-arn>

# video - set OutputFrameRate to match the channel
aws cloudformation deploy \
  --template-file alarms/mos-video-alarms.yaml \
  --stack-name medialive-mos-video-<channel-id>-p0 \
  --parameter-overrides \
      ChannelId=<channel-id> Pipeline=0 AlarmTopicArn=<sns-topic-arn> \
      OutputFrameRate=<your-channel-fps>
```

> **`OutputFrameRate` has no default, by design.** Earlier versions defaulted it to 30 and warned you to change it. That is a disclosure, not a control: 30 is the most common broadcast rate, so it reads as a safe default to exactly the 50 and 60 fps broadcasters it mistunes. The parameter is now required, so CloudFormation refuses the deployment rather than silently accepting the wrong denominator.
>
> Read the real value from the channel rather than assuming it:
>
> ```bash
> aws medialive describe-channel --channel-id <channel-id> \
>   --query 'EncoderSettings.VideoDescriptions[].CodecSettings.H264Settings.[FramerateNumerator,FramerateDenominator]'
> ```
>
> Divide numerator by denominator. **Enter fractional rates as they are** — `29.97`, not `30`. NTSC-derived rates of 29.97 and 59.94 are standard across North America and Japan, and rounding one to the nearest integer reintroduces a smaller version of the same error. The parameter accepts any positive number for that reason; it is deliberately not constrained to a list of integers, which would reject those channels outright.
>
> **Nothing validates this against the channel.** CloudFormation cannot read a MediaLive configuration, and Metric Math cannot either. The stack echoes the value back as the `FrameRateInUse` output so you can check it after deploying, and confirming it against the channel belongs in your own testing.

Deploy one stack per pipeline on a redundant channel, changing `Pipeline` and the stack name.

**Set `OutputFrameRate` to match your channel** (25, 30, 50, 60). It is the `DroppedFrames` denominator in MOS-Video, and leaving it at 30 on a 60 fps channel understates the frame-drop rate by half. The stack echoes the value back as an output so you can confirm it.

Splitting the two means an audio-only channel, or one without a CMAF Ingest output group, does not carry video alarms that can never fire usefully. It also keeps each stack's lifecycle independent: retune the video thresholds without touching a working audio deployment.

> **A CloudWatch limit shapes the video alarms.** A metric-math alarm can reference [at most 10 metrics and 10 expressions](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/alarm-limits.html), both hard limits. MOS-Video needs all 10 metric slots, so the template inlines the intermediate normalisations and uses 9 expressions instead of the 17 shown above. That leaves one expression slot spare, so adding a component means inlining another one. The arithmetic is identical — `reference/verify.py` checks the condensed form against the model across a grid of inputs, including every MQCS metric absent and frame rates from 25 to 60 fps.

### Validate expressions before you deploy

**`cfn-lint` does not validate Metric Math.** It checks CloudFormation structure, so it will pass a template whose expressions CloudWatch will reject — a function that does not exist, or an operand type a function does not accept. Both classes of error surfaced here only at deploy time.

The cheapest real check is `GetMetricData`, which is read-only and runs the same parser the alarm will:

```bash
aws cloudwatch get-metric-data \
  --start-time "$(date -u -d '30 min ago' +%Y-%m-%dT%H:%M:%SZ)" \
  --end-time   "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --metric-data-queries '[
    {"Id":"fp","Expression":"IF(m9/60000 > 1, 1, m9/60000) * 20","ReturnData":true},
    {"Id":"m9","ReturnData":false,
     "MetricStat":{"Metric":{"Namespace":"AWS/MediaLive","MetricName":"FillMsec",
                             "Dimensions":[{"Name":"ChannelId","Value":"<channel-id>"}]},
                   "Period":60,"Stat":"Maximum"}}]'
```

A syntax error comes back as a `ValidationError` naming the offending expression id. An empty result set means the syntax is valid and the channel simply has no data in the window. Swapping the clamp above for `MIN(m9/60000, 1)` returns `Unsupported operand type(s) for MIN: '[TimeSeries, Scalar]'`, which is exactly the error a deployment would have raised.

## Deploy: the Ops Agent skill

### Prerequisites

- An AWS Ops Agent Agent Space. Ops Agent is available in US East (N. Virginia), US West (Oregon), Europe (Frankfurt), Europe (Ireland), Asia Pacific (Sydney), and Asia Pacific (Tokyo).
- CloudWatch connected to the Agent Space as an observability source, with read access to the MediaLive namespace.
- *Optional:* Slack or Microsoft Teams connected, so the agent reports in the channel your team already watches.
- *Optional:* GitHub or GitLab connected, so the agent can correlate a quality regression with a channel configuration change in infrastructure as code.

### Permissions

**This repository creates no IAM resources.** The only resource type in either CloudFormation template is `AWS::CloudWatch::Alarm` — four alarms in total. Neither template declares a role, a policy, a trust relationship or an SNS topic, and neither can alter one you already have.

It also provisions no Agent Space. This solution is a **custom skill plus two alarm templates**, and it assumes you are already operating a MediaLive workload in AWS with an Ops Agent Agent Space configured for it — meaning the role authorization, the account scope, and any tag-level filtering were settled when that workload was onboarded. Those decisions are yours and sit outside this sample. What follows states what the sample *needs* inside that existing grant, so you can confirm your configuration covers it rather than widen it.

**(a) The Agent Space role — what the skill actually reads**

| Action | Scope | Why |
|---|---|---|
| `cloudwatch:GetMetricData` | `AWS/MediaLive` namespace | Reads the 16 metrics both scores are computed from |
| `medialive:DescribeChannel` | The channels you want scored | Resolves `AudioDescriptionName` and the output frame rate, both required for a correct score |

Both are read-only and both are already included in the **`AIDevOpsAgentAccessPolicy`** managed policy, so a standard Agent Space needs no addition. If you have narrowed the role, confirm these two survive the narrowing. You can scope `GetMetricData` with a `cloudwatch:namespace` condition and `DescribeChannel` by channel ARN.

> **A broader role grants the skill nothing extra.** Ops Agent applies a [permission guardrail](https://docs.aws.amazon.com/devopsagent/latest/userguide/aws-devops-agent-security-limiting-agent-access-in-an-aws-account.html) as a session policy when it assumes your role. Effective permissions are the **intersection** of your role's policies and that ceiling, so a permission must be present in both to take effect. AWS states that only the permissions in `AIDevOpsAgentAccessPolicy` are tested as safe with the agent; anything beyond it is yours to evaluate under the shared responsibility model. The practical consequence for this skill: it needs two read actions, and granting more does not make it work better.

**(b) The deploy principal — what `cloudformation deploy` needs**

`cloudformation:*` on the stacks you create, plus `cloudwatch:PutMetricAlarm`, `cloudwatch:DeleteAlarms` and `cloudwatch:DescribeAlarms` for the four alarms, and `cloudwatch:PutDashboard` if you deploy the dashboard. Alarm names are predictable, so you can scope the alarm actions to `MOS_*`. This principal is yours to create; the sample does not create or assume it.

**The SNS topic you supply.** `AlarmTopicArn` is a parameter — the template neither creates the topic nor sets its access policy. Use a topic dedicated to operational alarms, restrict `sns:Publish` to CloudWatch with an `aws:SourceArn` condition, and review the subscriber list. Note that the alarms set **`OKActions` as well as `AlarmActions`**, so the topic receives a message on recovery too, not only on breach.

> **What this section does not do.** It does not ship a ready-to-attach policy document, and the actions above have not been exercised as a standalone least-privilege policy — the live deployments were made with an administrative principal. Treat the deploy list as a starting point to tighten against your own CloudTrail, not as a verified minimum. The companion threat model tracks this as **T6, open**, and the security review's finding on it is recorded there with the reviewer's objection intact rather than resolved.

### Install

An Ops Agent skill is a set of instructions, not code. `medialive-mos-scoring` contains the metric table with required statistics, both formulas, the MOS scale, the diagnostics decision trees, the alarm templates, and the graceful-degradation rules.

`skill/` is laid out as [the Ops Agent skill specification](https://docs.aws.amazon.com/devopsagent/latest/userguide/about-aws-devops-agent-devops-agent-skills-index.html) defines: `SKILL.md` at the root, reference documentation beneath `references/`.

```
skill/
├── SKILL.md                   # instructions, with name + description frontmatter
└── references/
    ├── mos-audio.txt          # paste-ready CloudWatch Metric Math
    └── mos-video.txt
```

Because the directory is self-contained, all three documented delivery modes work. Pick whichever suits you:

**Import from this repository** (syncs when the repo changes — the option to prefer):

```
https://github.com/aws-samples/medialive-mos-scoring/tree/main/skill
```

Paste that into **Knowledge → Skills → Add skill → Import from repository**. The Agent Space reads `name` and `description` from the frontmatter and pulls `references/` with it.

**Upload a zip**, preserving the directory structure:

```bash
cd skill
zip -r ../medialive-mos-scoring-skill.zip SKILL.md references/
```

**Create in the UI** by pasting `SKILL.md` into the skill form. Note that this mode takes a single file, so the two expression files will not be present — `SKILL.md` tells the agent to say so rather than transcribe a CloudWatch expression from the mathematical notation, which is deliberately not valid Metric Math.

> **`references/mos-*.txt` are byte-identical copies of `metric-math/mos-*.txt`.** The duplication is deliberate: `metric-math/` is where a reader who never touches the agent expects paste-ready expressions, and the skill needs its own copy to be self-contained for the import and upload modes. `reference/verify.py` asserts the copies match, so they cannot drift.
>
> **Two earlier versions of this section were wrong.** The first zipped `skill/` alone, shipping a bundle whose `SKILL.md` referenced files that were not in it — an Ops Agent run found it: *"that file isn't in the skill bundle, so I couldn't review it."* The second used `zip -j`, which fixed the zip path but flattened the layout and left `skill/` still not self-contained, so the repository-import mode stayed broken. Both are now covered by assertions in `reference/verify.py`.

Then upload `medialive-mos-scoring-skill.zip` in your Agent Space skills configuration and confirm it shows as enabled. See [AWS Ops Agent skills](https://docs.aws.amazon.com/devopsagent/latest/userguide/about-aws-devops-agent-devops-agent-skills-index.html) for the general mechanics.

### Trigger phrases

The agent selects the skill by semantic match, so nobody needs to name it. These all route correctly:

- "MediaLive audio quality" / "video quality"
- "MOS score" / "Mean Opinion Score"
- "OutputAudioLevelLkfs" / "OutputAudioLevelDbfs"
- "DroppedFrames" / "FillMsec" / "SvqTime"
- "MQCS metrics" / "MinMQCS"
- "EBU R 128" / "LKFS" / "broadcast loudness compliance"
- "live streaming quality degradation"

### What the skill changes

Without the skill, Ops Agent can read MediaLive metrics and describe them. It has no reason to prefer `Max` over `Average` for `FillMsec`, no knowledge that −23 LKFS is the compliance target, and no model for combining the signals.

With the skill, the agent knows the statistic for each metric, the formula to apply, and the tree to walk when a score comes back low. Statistics matter more than they look: `FillMsec` averaged across a window hides the fill burst entirely.

| Metric | Statistic | Why |
|---|---|---|
| `FillMsec` | `Max` | an average hides bursts |
| `RtpPacketsLost` / `Received` | `Sum` | a rate needs a window total |
| `OutputAudioLevelLkfs` | `Average` | program loudness is an average by definition |
| `OutputAudioLevelDbfs` | `Min` + `Max` | silence and clipping are opposite extremes |
| `Mqcs*`, `MinMQCS` | `Min` | worst case in the window |
| `DroppedFrames` | `Sum` | a rate needs a window total |
| `SvqTime` | `Max` | peak encoder strain |

## Diagnostics decision trees

The skill walks these trees to decompose a low score into a cause. FEC below is forward error correction, which rebuilds lost RTP packets from redundant data.

![Decomposition](docs/decomposition.png)

### Audio

```
MOS-Audio < 3.6?
├── RtpPacketsLost > 0?
│   ├── YES -> Is FEC functioning? (FecRowPacketsReceived > 0)
│   │          YES: upstream network degraded -> engage the upstream team
│   │          NO:  FEC absent or misconfigured -> check RTP input FEC settings
│   └── NO  -> FillMsec > 5000 ms?
│              YES: input failing -> check InputLossSeconds, PrimaryInputActive
│              NO:  LKFS deviation > 3 LU from -23?
│                   YES: loudness normalization problem
│                   NO:  silence or clipping on dBFS -> check audio routing
```

### Video

```
MOS-Video < 3.5?
├── DroppedFrames > 0?
│   ├── YES -> SvqTime > 20%?
│   │          YES: encoder overloaded -> reduce encode complexity
│   │               or upgrade channel class
│   │          NO:  check NetworkIn for input starvation
│   │               -> investigate upstream bandwidth
│   └── NO  -> FillMsec > 5000 ms?
│              YES: input failing -> check ChannelInputErrorSeconds,
│                   InputLossSeconds
│              NO:  MQCS sub-scores < 80?
│                   MqcsBlackFrameDetected:      black frame in source feed
│                   MqcsFreezeFrameDetected:     frozen frame in source feed
│                   MqcsContinuityCounterErrors: MPEG-TS stream corruption
```

## Graceful degradation

The `Mqcs*` metrics come from the MediaLive Media Quality Confidence Score feature, which requires a CMAF Ingest output group. Not every channel has one, and the model degrades rather than failing.

| Scenario | Missing metrics | Behavior |
|---|---|---|
| Non-RTP input (HLS pull, UDP) | `RtpPackets*`, `Fec*` | Baseline `PLR` of 0, so the loss term is zero; the score is still produced. Optionally substitute `ChannelInputErrorSeconds` for a loss signal |
| **Audio-level metrics absent** | `OutputAudioLevelDbfs`, `OutputAudioLevelLkfs`, or `FillMsec` | **MOS-Audio is suppressed — no datapoint.** The graph shows a gap and the alarm stays quiet under `notBreaching`. These are required inputs, so a score without them would be a guess |
| No CMAF Ingest output group | All `Mqcs*` | MQCS terms default to 1.0; core video metrics stay active |
| Single-pipeline channel | One pipeline set | Score the available pipeline; take the minimum across both when redundant |
| Audio-only channel | All video metrics | Compute MOS-Audio only; suppress MOS-Video |

**The two rows above differ on purpose.** Video defaults absent MQCS inputs to best case, which is optimistic and documented as a floor on impairment — it still has `DroppedFrames`, `FillMsec` and `SvqTime` to work from. Audio has no such fallback: without the level metrics there is no loudness or silence signal at all, so the honest answer is no score. Defaulting them would make a dead audio path read 4.41 "Excellent".

**Defaulting absent MQCS terms to 1.0 is optimistic by design.** A channel without CMAF Ingest still gets a usable MOS-Video from `DroppedFrames`, `FillMsec`, and `SvqTime`, but it cannot detect source-side black frames or continuity errors. Treat scores from such channels as a floor on impairment, not a complete picture.

## Calibration and validity

**These are engineering estimates, not subjective test results.** A true MOS comes from a human panel under [ITU-T P.800](https://www.itu.int/rec/T-REC-P.800) conditions. Two specific caveats:

1. The E-Model coefficients (`Ie_max = 30`, `Bpl = 10`) are published for narrowband voice codecs and adapted here for broadcast AAC.
2. The MOS-Video weights (35/25/20/15/5) come from operational experience, not from regression against a scored dataset.

Treat absolute values as relative indicators and calibrate before trusting a threshold in production:

1. Deploy the expressions on a non-production channel.
2. Run several scheduled events through them.
3. Compare the scores against what your quality control operators report.
4. Adjust weights where the score and your operators disagree.
5. Only then put the alarms in front of on-call.

The value is a consistent, auditable composite that trends with viewer experience — not the second decimal place.

## Cost

CloudWatch Metric Math expressions are billed per **metric referenced**, not per expression. MOS-Audio references 6 metrics and MOS-Video references 10, so a fully instrumented channel adds **16 CloudWatch metrics**. There is no agent, no Lambda function, and no data egress in this solution.

## Repository layout

```
.
├── README.md                     this file
├── CONTRIBUTING.md
├── CODE_OF_CONDUCT.md
├── LICENSE                       MIT-0
├── SBOM.md                       software bill of materials (no dependencies)
├── skill/
│   └── SKILL.md                  the Ops Agent skill: metrics, formulas,
│                                 decision trees, thresholds, reporting rules
├── metric-math/
│   ├── mos-audio.txt             paste-ready CloudWatch expressions
│   └── mos-video.txt
├── alarms/
│   ├── mos-audio-alarms.yaml     CloudFormation: MOS-Audio warning + critical
│   └── mos-video-alarms.yaml     CloudFormation: MOS-Video warning + critical
├── dashboard/
│   └── dashboard-body.json       dashboard: both scores + component terms
├── reference/
│   ├── mos_model.py              authoritative implementation of both models
│   └── verify.py                 regression checks on every published number
└── docs/
    ├── architecture.png
    ├── dashboard.png
    ├── decomposition.png
    └── root-cause.png
```

`reference/mos_model.py` is the authoritative implementation. Every number in this README and in the companion blog post is computed from it rather than typed by hand; `reference/verify.py` re-derives them and fails on drift.

```bash
cd reference
python3 verify.py
```

## Glossary

**MOS-Audio penalties** — R-factor points, larger is worse.

| Term | Expands to |
|---|---|
| `PLR` | Packet Loss Rate |
| `Ie` | Equipment Impairment factor |
| `Ie_max` | maximum equipment impairment (30 for AAC @ 128 kbps) |
| `Bpl` | packet-loss robustness factor (10 for AAC @ 128 kbps) |
| `FP` | Fill Penalty |
| `ADP` | Audio Deviation Penalty |
| `SCP` | Silence/Clip Penalty |
| `R` | transmission Rating factor |

**MOS-Video components** — scores from 0 to 1, larger is better.

| Term | Expands to | Weight |
|---|---|---|
| `FDS` | Frame Drop Score | 35% |
| `FFS` | Freeze Frame Score | 25% |
| `EQS` | Encoder Quality Score | 20% |
| `CIS` | Content Integrity Score | 15% |
| `MNS` | MQCS Normalized Score | 5% |
| `VQI` | Video Quality Index | composite |

**Broadcast and streaming**

| Term | Expands to |
|---|---|
| MOS | Mean Opinion Score |
| AAC | Advanced Audio Coding |
| LKFS | Loudness, K-weighted, relative to Full Scale |
| LU | Loudness Unit (1 LU = 1 dB of difference) |
| dBFS | decibels relative to Full Scale (peak, not average) |
| FPS | Frames Per Second |
| RTP | Real-time Transport Protocol |
| FEC | Forward Error Correction |
| CMAF | Common Media Application Format |
| MQCS | Media Quality Confidence Score |
| SVQ | Speed versus Quality (encoder tradeoff mode) |
| VMAF | Video Multi-method Assessment Fusion |
| EBU R 128 | European Broadcasting Union loudness recommendation |
| ITU-T G.107 | the E-Model recommendation |

**Network and operations**

| Term | Expands to |
|---|---|
| NQI | Network Quality Index (composite ISP/ASN path score) |
| ASN | Autonomous System Number |
| MTTD / MTTR | Mean Time To Detect / Resolve |

## References

- [AWS Elemental MediaLive input metrics](https://docs.aws.amazon.com/medialive/latest/ug/eml-metrics-input-metrics.html)
- [AWS Elemental MediaLive output metrics](https://docs.aws.amazon.com/medialive/latest/ug/eml-metrics-output-metrics.html)
- [AWS Elemental MediaLive Media Quality Confidence Score metrics](https://docs.aws.amazon.com/medialive/latest/ug/eml-metrics-quality-score.html)
- [Using Metric Math in Amazon CloudWatch](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/using-metric-math.html)
- [AWS Ops Agent](https://aws.amazon.com/ops-agent/)
- [AWS Ops Agent skills](https://docs.aws.amazon.com/devopsagent/latest/userguide/about-aws-devops-agent-devops-agent-skills-index.html)
- [ITU-T G.107 — The E-Model](https://www.itu.int/rec/T-REC-G.107)
- [ITU-T P.800 — Methods for subjective determination of transmission quality](https://www.itu.int/rec/T-REC-P.800)
- [EBU R 128 — Loudness normalisation](https://tech.ebu.ch/publications/r128)
- [VMAF](https://github.com/Netflix/vmaf)

## Security

See [CONTRIBUTING](CONTRIBUTING.md#security-issue-notifications) for more information.

## License

This library is licensed under the MIT-0 License. See the [LICENSE](LICENSE) file. Every source file carries a copyright and `SPDX-License-Identifier: MIT-0` header.

See [SBOM.md](SBOM.md) for the software bill of materials. It has no third-party dependencies: no Python or JavaScript packages, no container image, no vendored code and no bundled binary.
