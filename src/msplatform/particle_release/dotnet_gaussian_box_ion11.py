"""Generate deterministic ION11 sources with the historical .NET random sequence."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any


class DotNetFrameworkRandom:
    """Reproduce the seeded System.Random sequence used by the legacy generator."""

    MBIG = 2_147_483_647
    MSEED = 161_803_398

    def __init__(self, seed: int) -> None:
        subtraction = self.MBIG if seed == -2_147_483_648 else abs(seed)
        mj = self.MSEED - subtraction
        if mj < 0:
            mj += self.MBIG
        self._seed_array = [0] * 56
        self._seed_array[55] = mj
        mk = 1
        for index in range(1, 55):
            position = (21 * index) % 55
            self._seed_array[position] = mk
            mk = mj - mk
            if mk < 0:
                mk += self.MBIG
            mj = self._seed_array[position]
        for _ in range(4):
            for index in range(1, 56):
                self._seed_array[index] -= self._seed_array[1 + (index + 30) % 55]
                if self._seed_array[index] < 0:
                    self._seed_array[index] += self.MBIG
        self._inext = 0
        self._inextp = 21

    def next_double(self) -> float:
        self._inext += 1
        if self._inext >= 56:
            self._inext = 1
        self._inextp += 1
        if self._inextp >= 56:
            self._inextp = 1
        value = self._seed_array[self._inext] - self._seed_array[self._inextp]
        if value == self.MBIG:
            value -= 1
        if value < 0:
            value += self.MBIG
        self._seed_array[self._inext] = value
        return value / self.MBIG


def _dotnet_e8(value: float) -> str:
    mantissa, exponent = f"{value:.8E}".split("E")
    return f"{mantissa}E{int(exponent):+04d}"


def generate_particle_source(
    *,
    particle_count: int,
    mass_amu: float,
    charge: int,
    energy_mean_ev: float,
    energy_std_ev: float,
    half_width_xyz_mm: tuple[float, float, float],
    center_xyz_mm: tuple[float, float, float],
    seed: int,
) -> list[str]:
    """Generate ION11 rows from explicit scientific and sampling inputs."""
    if particle_count <= 0 or mass_amu <= 0 or charge == 0:
        raise ValueError("Particle count, mass, and charge must be physically valid")
    if energy_mean_ev <= 0 or energy_std_ev < 0:
        raise ValueError("Energy mean must be positive and sigma nonnegative")
    if min(half_width_xyz_mm) < 0:
        raise ValueError("Source half-widths must be nonnegative")
    random = DotNetFrameworkRandom(seed)
    lines: list[str] = []
    for _ in range(particle_count):
        position = [
            center + (2.0 * random.next_double() - 1.0) * half_width
            for center, half_width in zip(center_xyz_mm, half_width_xyz_mm)
        ]
        energy = -1.0
        while energy <= 0:
            u1 = max(random.next_double(), 1.0e-15)
            u2 = random.next_double()
            normal = math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)
            energy = energy_mean_ev + energy_std_ev * normal
        lines.append(
            "0,"
            f"{_dotnet_e8(mass_amu)},{charge},"
            f"{_dotnet_e8(position[0])},{_dotnet_e8(position[1])},"
            f"{_dotnet_e8(position[2])},0,0,{_dotnet_e8(energy)},1,0"
        )
    return lines


def _serialized_particle_source(lines: list[str]) -> bytes:
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def write_particle_source(
    *,
    source_path: Path,
    particle_count: int,
    mass_amu: float,
    charge: int,
    energy_mean_ev: float,
    energy_std_ev: float,
    half_width_xyz_mm: tuple[float, float, float],
    center_xyz_mm: tuple[float, float, float],
    seed: int,
    validator=None,
) -> dict[str, Any]:
    """Write a new ION11 source and call the explicit workflow validator."""
    if validator is None:
        raise ValueError("ION11 writing requires an explicit workflow validator")
    source_path = Path(source_path)
    source_path.parent.mkdir(parents=True, exist_ok=True)
    arguments = dict(
        particle_count=particle_count,
        mass_amu=mass_amu,
        charge=charge,
        energy_mean_ev=energy_mean_ev,
        energy_std_ev=energy_std_ev,
        half_width_xyz_mm=half_width_xyz_mm,
        center_xyz_mm=center_xyz_mm,
        seed=seed,
    )
    with source_path.open("xb") as stream:
        stream.write(_serialized_particle_source(generate_particle_source(**arguments)))
    return validator(source_path=source_path, **arguments)
