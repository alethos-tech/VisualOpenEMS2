"""S-parameter viewer display smoothing."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.postproc.sparams import (  # noqa: E402
    smooth_complex_trace,
    smoothing_window_points,
)


def test_smoothing_window_is_odd_and_percentage_based():
    assert smoothing_window_points(1000, 0) == 1
    assert smoothing_window_points(1000, 10) == 101
    assert smoothing_window_points(1000, 1) == 11
    assert smoothing_window_points(1000, 50) == 501
    assert smoothing_window_points(100, 10) == 11
    assert smoothing_window_points(4, 50) == 3
    assert smoothing_window_points(2, 50) == 1


def test_smoothing_reduces_noise_and_keeps_constant_traces():
    rng = np.random.default_rng(7)
    clean = np.exp(1j * np.linspace(0.0, 2.0 * np.pi, 400))
    noisy = clean + 0.05 * (
        rng.standard_normal(400) + 1j * rng.standard_normal(400)
    )
    smoothed = smooth_complex_trace(noisy, 10)
    assert smoothed.shape == noisy.shape
    assert np.mean(np.abs(smoothed - clean)) < np.mean(np.abs(noisy - clean))

    constant = np.full(50, 0.25 - 0.1j)
    assert np.allclose(smooth_complex_trace(constant, 20), constant)


def test_smoothing_preserves_gaps_and_does_not_mutate_input():
    values = np.array([1 + 1j, 2 + 2j, np.nan + 0j, 4 + 4j, 5 + 5j])
    original = values.copy()
    smoothed = smooth_complex_trace(values, 40)
    assert np.isnan(smoothed[2].real) and np.isnan(smoothed[2].imag)
    assert np.isfinite(smoothed[0]) and np.isfinite(smoothed[-1])
    assert np.array_equal(values, original, equal_nan=True)


def test_delay_rotating_trace_keeps_its_magnitude():
    # A long cable makes the phase rotate quickly at every sample; a complex
    # average would cancel the trace.  Magnitude and phase are smoothed apart,
    # so the level must survive at every smoothing setting.
    f = np.linspace(1e9, 8e9, 4001)
    delay = 14e-9
    values = 0.5 * np.exp(-2j * np.pi * f * delay)
    for percent in (0.1, 1.0, 10.0, 50.0):
        smoothed = smooth_complex_trace(values, percent)
        assert np.allclose(np.abs(smoothed), 0.5, atol=1e-9)


def test_zero_percent_returns_raw_copy():
    values = np.array([1 + 0j, 2 + 0j, 3 + 0j])
    smoothed = smooth_complex_trace(values, 0)
    assert np.array_equal(smoothed, values)
    assert smoothed is not values
