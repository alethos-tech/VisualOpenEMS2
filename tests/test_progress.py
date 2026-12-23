"""Parse openEMS engine progress lines (app.simulation.progress)."""

from __future__ import annotations

import pytest

from app.simulation.progress import EngineProgress

_MAX_LINE = "Max. number of timesteps: 200000 ( --> 19.8669 * Excitation signal length)"
_STEP_LINE = (
    "[@        4s] Timestep:          888 || Speed:   35.6 MC/s (4.618e-03 s/TS) "
    "|| Energy: ~6.74e-19 (- 0.00dB)"
)
_MID_LINE = (
    "[@     10m31s] Timestep:       173900 || Speed:   45.8 MC/s (3.593e-03 s/TS) "
    "|| Energy: ~5.36e-15 (-25.91dB)"
)
_WARN_LINE = (
    "RunFDTD: Warning: Max. number of timesteps was reached before the "
    "end-criteria of -50dB was reached... "
)
_OK_LINE = "RunFDTD: end-criteria of -50dB was reached after 1234 timesteps."


def test_ignores_unrelated_lines():
    p = EngineProgress()
    assert p.feed("FDTD timestep is: 5.69e-13 s; Nyquist rate: 297 timesteps") is False
    assert p.feed("") is False
    assert p.active is False
    assert p.percent == 0


def test_max_timesteps_and_step_line():
    p = EngineProgress()
    assert p.feed(_MAX_LINE) is True
    assert p.max_timesteps == 200000
    assert p.feed(_STEP_LINE) is True
    assert p.timestep == 888
    assert p.energy_db == 0.0
    assert p.elapsed == "4s"
    assert p.percent == 0  # 888 / 200000


def test_mid_run_percent_and_text():
    p = EngineProgress()
    p.feed(_MAX_LINE)
    p.feed(_MID_LINE)
    assert p.timestep == 173900
    assert p.energy_db == -25.91
    assert p.elapsed == "10m31s"
    assert p.percent == 87  # 173900 / 200000 = 86.95 -> 87
    text = p.text()
    assert "TS 173900/200000" in text
    assert "Energy -25.9 dB" in text
    assert "@10m31s" not in text
    # no decay history yet: only the worst case (run to max_timesteps)
    assert p.eta_text().startswith("ETA ≤ ")
    assert p.eta_text().endswith("(max TS)")


def test_repeated_line_is_not_a_change():
    p = EngineProgress()
    p.feed(_MAX_LINE)
    assert p.feed(_MID_LINE) is True
    assert p.feed(_MID_LINE) is False


def test_multi_run_prefix_still_parses():
    p = EngineProgress()
    p.feed("[in1] " + _MAX_LINE)
    p.feed("[in1] " + _STEP_LINE)
    assert p.max_timesteps == 200000
    assert p.timestep == 888


def test_end_criteria_warning_is_not_converged():
    p = EngineProgress()
    p.feed(_MAX_LINE)
    p.feed(_MID_LINE)
    assert p.feed(_WARN_LINE) is True
    assert p.stopped_before_criteria is True
    assert p.end_criteria_hit is False
    assert "max TS reached" in p.text()


def test_report_energy_vs_criteria_is_not_converged():
    # The app's findings block also contains "end criteria" and "reached".
    # It must never turn the progress bar into "converged".
    p = EngineProgress()
    p.feed(_MAX_LINE)
    p.feed(_MID_LINE)
    p.feed(
        "[WARNING] energy_vs_criteria: energy reached -2.0 dB, the requested "
        "end criteria (-50 dB) was not met"
    )
    assert p.end_criteria_hit is False
    assert p.stopped_before_criteria is False
    assert "converged" not in p.text()


def test_end_criteria_reached_is_converged():
    p = EngineProgress()
    p.feed(_MAX_LINE)
    p.feed(_OK_LINE)
    assert p.end_criteria_hit is True
    assert p.stopped_before_criteria is False
    assert p.percent == 100
    assert "converged" in p.text()


def test_energy_percent_tracks_the_criterion():
    p = EngineProgress()
    p.target_db = 50.0  # -50 dB end criterion
    p.feed(_MAX_LINE)
    p.feed(_STEP_LINE)  # 0 dB
    assert p.energy_percent == 0
    p.feed(_MID_LINE)  # -25.91 dB -> ~52 %
    assert p.energy_percent == 52
    p.feed(_OK_LINE)  # end criteria reached
    assert p.energy_percent == 100


def test_energy_percent_without_target_is_zero():
    p = EngineProgress()
    p.feed(_MID_LINE)
    assert p.energy_db == -25.91
    assert p.target_db is None
    assert p.energy_percent == 0
    assert p.energy_text() == "Energy -26 dB"


def test_energy_text_with_target_is_clamped_example():
    p = EngineProgress()
    p.target_db = 50.0
    p.feed(_MID_LINE)
    assert p.energy_text() == "Energy -26 / -50 dB"


def test_reset_clears_state():
    p = EngineProgress()
    p.feed(_MAX_LINE)
    p.feed(_OK_LINE)
    p.reset()
    assert p.max_timesteps is None
    assert p.timestep == 0
    assert p.energy_db is None
    assert p.end_criteria_hit is False
    assert p.active is False
    assert p.percent == 0


def _step(ts: int, db: float, s_per_ts: float = 0.05) -> str:
    return (
        f"[@     1m00s] Timestep: {ts:>12} || Speed:   44.0 MC/s "
        f"({s_per_ts:.3e} s/TS) || Energy: ~1.00e-19 ({db:.2f}dB)"
    )


def _two_phase_run(p: EngineProgress, until: int) -> None:
    """Energy log with a pulse phase, then a slow -2.5 dB/1000 TS tail."""
    p.target_db = 50.0
    p.feed("Max. number of timesteps: 710000 ( --> 70 * Excitation signal length)")
    for ts in range(200, until + 1, 200):
        db = 0.0 if ts < 1000 else -2.5 * (ts - 1000) / 1000.0
        p.feed(_step(ts, db))


def test_energy_decay_estimate_from_a_steady_decay():
    p = EngineProgress()
    _two_phase_run(p, 15000)  # -35 dB reached, 15 dB left at 2.5 dB/1000 TS
    assert p.decay_db_per_ts() == pytest.approx(-2.5e-3, rel=1e-6)
    assert p.converge_timesteps() == 6000
    assert p.converge_eta_seconds() == pytest.approx(6000 * 0.05)
    text = p.eta_text()
    assert text.startswith("ETA ~5 m 00 s (energy)")
    assert "max 9 h" in text  # worst case still shown beside it


def test_early_decay_is_shown_as_a_lower_bound():
    p = EngineProgress()
    _two_phase_run(p, 9000)  # only -20 dB of -50 dB: fast first phase
    assert p.converge_timesteps() == 12000
    assert p.eta_text().startswith("ETA ≥ 10 m 00 s (energy, early)")


def test_slowing_decay_uses_the_slower_recent_rate():
    p = EngineProgress()
    p.target_db = 50.0
    p.feed("Max. number of timesteps: 710000 ( --> 70 * Excitation signal length)")
    for ts in range(1000, 12001, 250):
        # fast drop to -30 dB at TS 4000, then a slow tail of 2 dB / 1000 TS
        db = -10.0 * (ts - 1000) / 1000.0 if ts <= 4000 else -30.0 - 2.0 * (ts - 4000) / 1000.0
        p.feed(_step(ts, db))
    assert p.decay_db_per_ts() == pytest.approx(-2.0e-3, rel=1e-6)


def test_no_decay_estimate_during_the_pulse_or_a_plateau():
    p = EngineProgress()
    _two_phase_run(p, 800)  # still at 0 dB: pulse running
    assert p.decay_db_per_ts() is None
    assert p.eta_text().endswith("(max TS)")
    q = EngineProgress()
    q.target_db = 50.0
    q.feed("Max. number of timesteps: 710000 ( --> 70 * Excitation signal length)")
    for ts in range(1000, 20001, 500):
        q.feed(_step(ts, -30.0))  # resonance: energy stuck at -30 dB
    assert q.decay_db_per_ts() is None
    assert q.converge_eta_seconds() is None


def test_decay_estimate_is_capped_at_max_timesteps_and_reset_clears_it():
    p = EngineProgress()
    p.target_db = 50.0
    p.feed("Max. number of timesteps: 20000 ( --> 2 * Excitation signal length)")
    for ts in range(1000, 10001, 500):
        p.feed(_step(ts, -1e-4 * ts - 3.0))  # 1 dB per 10000 TS: far too slow
    assert p.converge_timesteps() == 10000  # what is left of max_timesteps
    p.reset()
    assert p.samples == [] and p.converge_timesteps() is None


def test_converged_run_needs_no_more_time():
    p = EngineProgress()
    _two_phase_run(p, 5000)
    p.feed(_OK_LINE)
    assert p.converge_timesteps() == 0
