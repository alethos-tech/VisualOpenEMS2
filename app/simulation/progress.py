"""Parse the openEMS FDTD engine's stdout progress lines (Qt-free).

The engine prints one line per report interval::

    [@        4s] Timestep:          888 || Speed:   35.6 MC/s (4.618e-03 s/TS)
        || Energy: ~6.74e-19 (- 0.00dB)

and, before starting, the timestep budget::

    Max. number of timesteps: 200000 ( --> 19.8669 * Excitation signal length)

``EngineProgress`` accumulates those lines into a fraction + a status string
used by the GUI progress bar (residual energy in dB is the run's end criterion).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_RE_TIMESTEP = re.compile(r"Timestep:\s*(\d+)")
_RE_ENERGY = re.compile(r"Energy:\s*~\s*([-\d.eE+]+)\s*\(\s*(-?\s*[\d.]+)\s*dB\)")
_RE_ELAPSED = re.compile(r"\[@\s*([0-9]+m[0-9]+s|[0-9]+s)\s*\]")
_RE_MAX_TS = re.compile(r"Max\.\s*number of timesteps:\s*(\d+)")
_RE_SEC_PER_TS = re.compile(r"\(\s*([0-9.eE+\-]+)\s*s/TS\s*\)")
_RE_CRITERIA = re.compile(r"end[-\s]?criteria", re.IGNORECASE)

#: (timestep, energy dB) samples kept for the decay fit
_MAX_SAMPLES = 2000
#: the decay fit only uses samples below this level: before it the excitation
#: pulse is still feeding energy into the structure
_DECAY_START_DB = -3.0
#: fit windows: the most recent part of the decay, as fractions of the
#: timesteps since the decay started.  The slower of the fits is used: the
#: energy first drops fast (the pulse leaves the structure) and then rings
#: down more slowly, so the steeper window is the optimistic one.
_FIT_WINDOW_FRACTIONS = (0.5, 0.25)
_MIN_FIT_SAMPLES = 5
#: until the energy has fallen through this fraction of the end criterion the
#: decay is usually still in its fast first phase: the estimate is shown as a
#: lower bound ("ETA >= ...").  Calibrated on a real antenna run log (-50 dB):
#: from -33 dB on the estimate stayed within ~15 % of the real end, at -30 dB
#: it was still ~30 % short.
_SETTLED_FRACTION = 0.65


@dataclass
class EngineProgress:
    """Running FDTD progress assembled from engine stdout lines."""

    max_timesteps: int | None = None
    timestep: int = 0
    energy_db: float | None = None
    elapsed: str = ""
    #: measured wall-clock seconds per timestep from the engine's Speed line
    seconds_per_ts: float | None = None
    end_criteria_hit: bool = False
    stopped_before_criteria: bool = False
    #: end-criteria level as a positive dB drop to reach (config, set per run)
    target_db: float | None = None
    #: (timestep, energy dB) history for the energy-decay estimate
    samples: list[tuple[int, float]] = field(default_factory=list)

    def reset(self) -> None:
        self.max_timesteps = None
        self.timestep = 0
        self.energy_db = None
        self.elapsed = ""
        self.seconds_per_ts = None
        self.end_criteria_hit = False
        self.stopped_before_criteria = False
        self.samples = []

    def feed(self, line: str) -> bool:
        """Update from one stdout line; True if anything changed."""
        if not line:
            return False
        changed = False

        m = _RE_MAX_TS.search(line)
        if m:
            value = int(m.group(1))
            if value > 0 and value != self.max_timesteps:
                self.max_timesteps = value
                changed = True

        m = _RE_TIMESTEP.search(line)
        if m:
            value = int(m.group(1))
            if value != self.timestep:
                self.timestep = value
                changed = True

        m = _RE_ENERGY.search(line)
        if m:
            value = float(m.group(2).replace(" ", ""))
            if value != self.energy_db:
                self.energy_db = value
                changed = True
            ts = self.timestep
            if ts > 0 and (not self.samples or ts > self.samples[-1][0]):
                self.samples.append((ts, value))
                if len(self.samples) > _MAX_SAMPLES:
                    # keep the newest samples, thin out the oldest half
                    half = len(self.samples) // 2
                    self.samples = self.samples[:half:2] + self.samples[half:]

        m = _RE_ELAPSED.search(line)
        if m:
            if m.group(1) != self.elapsed:
                self.elapsed = m.group(1)
                changed = True

        m = _RE_SEC_PER_TS.search(line)
        if m:
            try:
                value = float(m.group(1))
            except ValueError:
                value = 0.0
            if value > 0.0 and value != self.seconds_per_ts:
                self.seconds_per_ts = value
                changed = True

        if _RE_CRITERIA.search(line):
            low = line.lower()
            # The run reports can also contain "end criteria" (e.g.
            # "energy reached -2 dB, requested -50 dB was not met").  Only an
            # affirmative engine line may mark the run as converged.
            max_ts_before = (
                "max" in low
                and "timestep" in low
                and "before" in low
            )
            not_met = "not met" in low or "not reached" in low or "was not" in low
            if max_ts_before:
                if not self.stopped_before_criteria:
                    self.stopped_before_criteria = True
                    changed = True
            elif not_met:
                pass
            elif "reached" in low and "end" in low:
                if not self.end_criteria_hit:
                    self.end_criteria_hit = True
                    changed = True

        return changed

    @property
    def percent(self) -> int:
        if self.end_criteria_hit:
            return 100
        if self.max_timesteps:
            frac = self.timestep / self.max_timesteps
            return max(0, min(100, int(round(frac * 100))))
        return 0

    @property
    def energy_percent(self) -> int:
        """Convergence progress 0..100 from the residual energy vs the criterion.

        The engine reports energy relative to the start (0 dB, decreasing). The
        run ends when it drops by ``target_db`` (from ``end_criteria``); the bar
        tracks the reached fraction of that drop. Falls back to 0 when the level
        is unknown (the end-criteria line still snaps it to 100).
        """
        if self.end_criteria_hit:
            return 100
        if self.energy_db is None or not self.target_db:
            return 0
        frac = (-self.energy_db) / self.target_db
        return max(0, min(100, int(round(frac * 100))))

    def energy_text(self) -> str:
        if self.energy_db is None:
            return "Energy —"
        if self.target_db:
            return f"Energy {self.energy_db:.0f} / -{self.target_db:.0f} dB"
        return f"Energy {self.energy_db:.0f} dB"

    def elapsed_text(self) -> str:
        """Current wall-clock runtime reported by the engine."""
        return f"Runtime {self.elapsed}" if self.elapsed else ""

    def eta_seconds(self) -> float | None:
        """Worst-case remaining wall-clock seconds: run to ``max_timesteps``.

        Runs normally stop much earlier, at the energy end criterion; see
        :meth:`converge_eta_seconds` for that estimate.
        """
        if not self.max_timesteps or not self.seconds_per_ts:
            return None
        remaining = max(0, int(self.max_timesteps) - int(self.timestep))
        return remaining * float(self.seconds_per_ts)

    def decay_db_per_ts(self) -> float | None:
        """Current energy decay rate in dB per timestep (negative), or None.

        Least-squares lines through the most recent parts of the decay
        (energy below -3 dB; newest 50 % and 25 % of it); the slower one is
        returned.  ``None`` while the pulse is still running, with too few
        samples, or when the energy is not falling (a plateau / strong
        resonance: no honest estimate exists then).
        """
        decay = [(t, e) for t, e in self.samples if e <= _DECAY_START_DB]
        if len(decay) < _MIN_FIT_SAMPLES:
            return None
        t0, t1 = decay[0][0], decay[-1][0]
        slowest: float | None = None
        for frac in _FIT_WINDOW_FRACTIONS:
            cut = t1 - frac * (t1 - t0)
            window = [(t, e) for t, e in decay if t >= cut]
            if len(window) < _MIN_FIT_SAMPLES:
                window = decay[-_MIN_FIT_SAMPLES:]
            n = float(len(window))
            mt = sum(t for t, _ in window) / n
            me = sum(e for _, e in window) / n
            var = sum((t - mt) ** 2 for t, _ in window)
            if var <= 0.0:
                return None
            slope = sum((t - mt) * (e - me) for t, e in window) / var
            if slope >= 0.0:
                return None  # recent energy not falling: no estimate
            slowest = slope if slowest is None else max(slowest, slope)
        return slowest

    @property
    def decay_settled(self) -> bool:
        """True once the energy is past the fast first part of the decay."""
        if self.energy_db is None or not self.target_db:
            return False
        return -float(self.energy_db) >= _SETTLED_FRACTION * float(self.target_db)

    def converge_timesteps(self) -> int | None:
        """Timesteps still needed to reach the end criterion at the current
        decay rate (capped at ``max_timesteps``), or None when unknown."""
        if self.end_criteria_hit:
            return 0
        if not self.target_db or self.energy_db is None:
            return None
        slope = self.decay_db_per_ts()
        if slope is None:
            return None
        left_db = max(0.0, float(self.target_db) + float(self.energy_db))
        steps = int(round(left_db / -slope))
        if self.max_timesteps:
            steps = min(steps, max(0, int(self.max_timesteps) - int(self.timestep)))
        return steps

    def converge_eta_seconds(self) -> float | None:
        """Remaining wall-clock seconds until the energy end criterion."""
        steps = self.converge_timesteps()
        if steps is None or not self.seconds_per_ts:
            return None
        return steps * float(self.seconds_per_ts)

    @staticmethod
    def _duration(seconds: float) -> str:
        if seconds < 60:
            return f"{seconds:.0f} s"
        minutes, sec = divmod(int(round(seconds)), 60)
        if minutes < 60:
            return f"{minutes} m {sec:02d} s"
        hours, minutes = divmod(minutes, 60)
        return f"{hours} h {minutes:02d} m"

    def eta_text(self) -> str:
        """``ETA ~25 m 10 s (energy) · max 9 h 58 m`` once the decay is known
        (``ETA ≥ ... (energy, early)`` while it is still in its fast first
        phase), ``ETA ≤ 9 h 58 m (max TS)`` before that."""
        worst = self.eta_seconds()
        likely = self.converge_eta_seconds()
        if likely is not None:
            if self.decay_settled or self.end_criteria_hit:
                text = f"ETA ~{self._duration(likely)} (energy)"
            else:
                text = f"ETA ≥ {self._duration(likely)} (energy, early)"
            if worst is not None and worst > likely * 1.05:
                text += f" · max {self._duration(worst)}"
            return text
        if worst is None:
            return ""
        return f"ETA ≤ {self._duration(worst)} (max TS)"

    @property
    def active(self) -> bool:
        return self.timestep > 0 or self.max_timesteps is not None

    def text(self) -> str:
        parts: list[str] = []
        if self.max_timesteps:
            parts.append(f"TS {self.timestep}/{self.max_timesteps}")
        elif self.timestep:
            parts.append(f"TS {self.timestep}")
        if self.energy_db is not None:
            parts.append(f"Energy {self.energy_db:.1f} dB")
        # Keep the status-bar text free of the elapsed wall time: the dedicated
        # right-hand label shows the remaining ETA instead (users read the
        # old "@10m31s" as total run time).
        if self.end_criteria_hit:
            parts.append("converged")
        elif self.stopped_before_criteria:
            parts.append("max TS reached")
        return "   ".join(parts)
