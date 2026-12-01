"""Units with their SI dimensions (NEXA-M4-006).

A unit expression such as "km/h", "m/s^2", "kg*m/s^2" or "g/cm^3" is parsed
into a factor to SI and a dimension vector over (m, kg, s, A, K, mol, cd).
Temperatures in degrees Celsius or Fahrenheit are offsets, converted on their
own. An unknown unit is an error, never a guess.
"""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Optional

DIMS = ("m", "kg", "s", "A", "K", "mol", "cd")


def _d(**kw) -> tuple:
    return tuple(kw.get(k, 0) for k in DIMS)


NONE = _d()
# name -> (factor to SI as an exact Fraction, dimension)
UNITS: dict[str, tuple[Fraction, tuple]] = {
    # length
    "m": (Fraction(1), _d(m=1)), "km": (Fraction(1000), _d(m=1)), "cm": (Fraction(1, 100), _d(m=1)),
    "mm": (Fraction(1, 1000), _d(m=1)), "um": (Fraction(1, 10**6), _d(m=1)), "nm": (Fraction(1, 10**9), _d(m=1)),
    # mass
    "kg": (Fraction(1), _d(kg=1)), "g": (Fraction(1, 1000), _d(kg=1)), "mg": (Fraction(1, 10**6), _d(kg=1)),
    "t": (Fraction(1000), _d(kg=1)),
    # time
    "s": (Fraction(1), _d(s=1)), "ms": (Fraction(1, 1000), _d(s=1)), "min": (Fraction(60), _d(s=1)),
    "h": (Fraction(3600), _d(s=1)), "day": (Fraction(86400), _d(s=1)),
    # current, temperature, amount, luminous intensity
    "A": (Fraction(1), _d(A=1)), "mA": (Fraction(1, 1000), _d(A=1)),
    "K": (Fraction(1), _d(K=1)),
    "mol": (Fraction(1), _d(mol=1)), "mmol": (Fraction(1, 1000), _d(mol=1)),
    "cd": (Fraction(1), _d(cd=1)),
    # volume
    "L": (Fraction(1, 1000), _d(m=3)), "mL": (Fraction(1, 10**6), _d(m=3)),
    # derived
    "N": (Fraction(1), _d(kg=1, m=1, s=-2)), "kN": (Fraction(1000), _d(kg=1, m=1, s=-2)),
    "J": (Fraction(1), _d(kg=1, m=2, s=-2)), "kJ": (Fraction(1000), _d(kg=1, m=2, s=-2)),
    "MJ": (Fraction(10**6), _d(kg=1, m=2, s=-2)),
    "W": (Fraction(1), _d(kg=1, m=2, s=-3)), "kW": (Fraction(1000), _d(kg=1, m=2, s=-3)),
    "kWh": (Fraction(3600000), _d(kg=1, m=2, s=-2)),
    "Pa": (Fraction(1), _d(kg=1, m=-1, s=-2)), "kPa": (Fraction(1000), _d(kg=1, m=-1, s=-2)),
    "Hz": (Fraction(1), _d(s=-1)), "kHz": (Fraction(1000), _d(s=-1)),
    "C": (Fraction(1), _d(A=1, s=1)),
    "V": (Fraction(1), _d(kg=1, m=2, s=-3, A=-1)), "kV": (Fraction(1000), _d(kg=1, m=2, s=-3, A=-1)),
    "ohm": (Fraction(1), _d(kg=1, m=2, s=-3, A=-2)),
    "M": (Fraction(1000), _d(mol=1, m=-3)),  # mol/L
}
ALIASES = {"Ω": "ohm", "μm": "um", "µm": "um", "l": "L", "ml": "mL", "hr": "h", "hrs": "h", "sec": "s",
           "secs": "s", "mins": "min", "kmh": "km/h", "kph": "km/h", "mph": None, "°": None}
# Unit names written as words (the model writes "hours", "litres", "newtons").
WORDS = {"metre": "m", "metres": "m", "meter": "m", "meters": "m", "kilometre": "km", "kilometres": "km",
         "kilometer": "km", "kilometers": "km", "centimetre": "cm", "centimetres": "cm", "centimeter": "cm",
         "centimeters": "cm", "millimetre": "mm", "millimetres": "mm", "millimeter": "mm", "millimeters": "mm",
         "gram": "g", "grams": "g", "kilogram": "kg", "kilograms": "kg", "milligram": "mg", "milligrams": "mg",
         "tonne": "t", "tonnes": "t", "second": "s", "seconds": "s", "minute": "min", "minutes": "min",
         "hour": "h", "hours": "h", "days": "day", "litre": "L", "litres": "L", "liter": "L", "liters": "L",
         "millilitre": "mL", "millilitres": "mL", "milliliter": "mL", "milliliters": "mL", "kelvin": "K",
         "newton": "N", "newtons": "N", "joule": "J", "joules": "J", "kilojoule": "kJ", "kilojoules": "kJ",
         "watt": "W", "watts": "W", "kilowatt": "kW", "kilowatts": "kW", "pascal": "Pa", "pascals": "Pa",
         "hertz": "Hz", "coulomb": "C", "coulombs": "C", "volt": "V", "volts": "V", "amp": "A", "amps": "A",
         "ampere": "A", "amperes": "A", "ohms": "ohm", "mole": "mol", "moles": "mol", "mols": "mol"}
ALIASES.update(WORDS)
TEMPS = {"°C": "C_temp", "degC": "C_temp", "celsius": "C_temp", "Celsius": "C_temp", "degrees Celsius": "C_temp",
         "°F": "F_temp", "degF": "F_temp", "fahrenheit": "F_temp", "Fahrenheit": "F_temp", "K": "K", "kelvin": "K",
         "Kelvin": "K"}


class UnitError(ValueError):
    pass


def parse(expr: str) -> tuple[Fraction, tuple]:
    """'km/h' -> (5/18, m^1 s^-1). Products with * or ·, one /, powers with ^."""
    s = (expr or "").strip().replace("·", "*").replace("²", "^2").replace("³", "^3")
    s = re.sub(r"\s+per\s+", "/", s)
    s = re.sub(r"\bsquare\s+", "square", s)
    s = re.sub(r"\bcubic\s+", "cubic", s)
    s = s.replace(" ", "")
    s = ALIASES.get(s, s) if s in ALIASES and ALIASES[s] else s
    if s in ("", "1"):
        return Fraction(1), NONE
    if s.count("/") > 1:
        raise UnitError(f"write the unit with one '/': {expr}")
    num, _, den = s.partition("/")
    factor, dim = Fraction(1), [0] * len(DIMS)
    for part, sign in ((num, 1), (den, -1)):
        if not part:
            continue
        for tok in re.split(r"\*", part.strip("()")):
            tok = re.sub(r"^(square|sq)", "", tok) + ("^2" if re.match(r"^(square|sq)", tok) else "")
            tok = re.sub(r"^(cubic|cu)", "", tok) + ("^3" if re.match(r"^(cubic|cu)", tok) else "")
            m = re.fullmatch(r"([A-Za-zΩμµ]+)(?:\^?(-?\d+))?", tok)
            if not m:
                raise UnitError(f"unknown unit: {tok}")
            name, p = m.group(1), int(m.group(2) or 1)
            name = ALIASES.get(name) or name
            if name not in UNITS:
                raise UnitError(f"unknown unit: {name}")
            f, d = UNITS[name]
            factor *= f ** (sign * p)
            for i, x in enumerate(d):
                dim[i] += sign * p * x
    return factor, tuple(dim)


def describe(dim: tuple) -> str:
    parts = [f"{k}^{v}" if v != 1 else k for k, v in zip(DIMS, dim) if v]
    return "·".join(parts) or "dimensionless"


def temperature(value: Fraction, src: str, dst: str) -> Optional[Fraction]:
    a, b = TEMPS.get(src), TEMPS.get(dst)
    if not a or not b:
        return None
    k = {"C_temp": lambda v: v + Fraction(27315, 100), "F_temp": lambda v: (v - 32) * Fraction(5, 9) + Fraction(27315, 100),
         "K": lambda v: v}[a](value)
    return {"C_temp": lambda x: x - Fraction(27315, 100),
            "F_temp": lambda x: (x - Fraction(27315, 100)) * Fraction(9, 5) + 32, "K": lambda x: x}[b](k)


def convert(value: Fraction, src: str, dst: str) -> Fraction:
    src, dst = src.strip(), dst.strip()
    if src in TEMPS and dst in TEMPS and {TEMPS[src], TEMPS[dst]} & {"C_temp", "F_temp"}:
        return temperature(value, src, dst)
    fs, ds = parse(src)
    fd, dd = parse(dst)
    if ds != dd:
        raise UnitError(f"{src} ({describe(ds)}) cannot be converted to {dst} ({describe(dd)})")
    return value * fs / fd
