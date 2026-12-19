"""Shared measurement-signal meaning; each report retains its own output format."""

import math

# Only built-in pass criteria are inverted in their own experiments. Other
# experiment names and unrelated nested flags retain true-is-defect semantics.
PASS_SIGNALS = frozenset({
    ("hwenc", "signals.actual_bitrate_within_10pct"),
    ("hwenc", "signals.vmaf_ge_90"),
    ("hwenc", "signals.psnr_avg_ge_35db"),
    ("subs", "signals.all_clear"),
})


def signal_rule(experiment, path, metrics):
    """Interpret one raw named signal using the experiment that produced it."""
    key = (experiment, path)
    if key == ("subs", "signals.reference_used"):
        return "informational"
    if key == ("hwenc", "signals.vmaf_ge_90"):
        vmaf = metrics.get("vmaf") if isinstance(metrics, dict) else None
        mean = vmaf.get("mean") if isinstance(vmaf, dict) else None
        if type(mean) not in (int, float) or (isinstance(mean, float) and not math.isfinite(mean)):
            return "unavailable"
    return "positive" if key in PASS_SIGNALS else "defect"
