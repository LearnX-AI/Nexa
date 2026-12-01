"""Verified formulas for Grades 7-12 mathematics and science (NEXA-M4-006).

The Mathematics & STEM agent may only choose a formula from this table by
its id; it never writes one. Each formula states its variables with their SI
units, so the engine can check every given quantity's unit and the answer's
unit. A problem that needs a formula not listed here is unsupported, not
improvised. Adding a formula is a reviewed change to this file.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Formula:
    id: str
    name: str
    subject: str
    equation: str                      # lhs = rhs, in the variable names below
    variables: dict = field(default_factory=dict)   # name -> (meaning, SI unit, "" for dimensionless)
    constants: dict = field(default_factory=dict)   # name -> (value, unit) the formula itself supplies


F = Formula
FORMULAS: dict[str, Formula] = {f.id: f for f in [
    # --- motion and forces
    F("speed", "Speed", "Physics", "v = d/t", {"v": ("speed", "m/s"), "d": ("distance", "m"), "t": ("time", "s")}),
    F("acceleration", "Acceleration", "Physics", "a = (v - u)/t",
      {"a": ("acceleration", "m/s^2"), "v": ("final velocity", "m/s"), "u": ("initial velocity", "m/s"),
       "t": ("time", "s")}),
    F("suvat_v", "Final velocity (v = u + at)", "Physics", "v = u + a*t",
      {"v": ("final velocity", "m/s"), "u": ("initial velocity", "m/s"), "a": ("acceleration", "m/s^2"),
       "t": ("time", "s")}),
    F("suvat_s", "Displacement (s = ut + ½at²)", "Physics", "s = u*t + a*t**2/2",
      {"s": ("displacement", "m"), "u": ("initial velocity", "m/s"), "a": ("acceleration", "m/s^2"),
       "t": ("time", "s")}),
    F("suvat_v2", "v² = u² + 2as", "Physics", "v**2 = u**2 + 2*a*s",
      {"v": ("final velocity", "m/s"), "u": ("initial velocity", "m/s"), "a": ("acceleration", "m/s^2"),
       "s": ("displacement", "m")}),
    F("newton2", "Newton's second law (F = ma)", "Physics", "F = m*a",
      {"F": ("force", "N"), "m": ("mass", "kg"), "a": ("acceleration", "m/s^2")}),
    F("weight", "Weight (W = mg)", "Physics", "W = m*g",
      {"W": ("weight", "N"), "m": ("mass", "kg"), "g": ("gravitational field strength", "N/kg")}),
    F("momentum", "Momentum (p = mv)", "Physics", "p = m*v",
      {"p": ("momentum", "kg*m/s"), "m": ("mass", "kg"), "v": ("velocity", "m/s")}),
    F("density", "Density", "Physics", "rho = m/V",
      {"rho": ("density", "kg/m^3"), "m": ("mass", "kg"), "V": ("volume", "m^3")}),
    F("pressure", "Pressure (P = F/A)", "Physics", "P = F/A",
      {"P": ("pressure", "Pa"), "F": ("force", "N"), "A": ("area", "m^2")}),
    F("work", "Work done (W = Fd)", "Physics", "W = F*d", {"W": ("work", "J"), "F": ("force", "N"), "d": ("distance", "m")}),
    F("power", "Power (P = E/t)", "Physics", "P = E/t", {"P": ("power", "W"), "E": ("energy", "J"), "t": ("time", "s")}),
    F("kinetic_energy", "Kinetic energy (½mv²)", "Physics", "Ek = m*v**2/2",
      {"Ek": ("kinetic energy", "J"), "m": ("mass", "kg"), "v": ("speed", "m/s")}),
    F("potential_energy", "Gravitational potential energy (mgh)", "Physics", "Ep = m*g*h",
      {"Ep": ("potential energy", "J"), "m": ("mass", "kg"), "g": ("gravitational field strength", "N/kg"),
       "h": ("height", "m")}),
    F("efficiency", "Efficiency", "Physics", "eff = useful/total",
      {"eff": ("efficiency (fraction)", ""), "useful": ("useful energy out", "J"), "total": ("total energy in", "J")}),
    F("specific_heat", "Heat energy (Q = mcΔT)", "Physics", "Q = m*c*dT",
      {"Q": ("heat energy", "J"), "m": ("mass", "kg"), "c": ("specific heat capacity", "J/(kg*K)"),
       "dT": ("temperature change", "K")}),
    # --- electricity and waves
    F("ohm", "Ohm's law (V = IR)", "Physics", "V = I*R", {"V": ("voltage", "V"), "I": ("current", "A"), "R": ("resistance", "ohm")}),
    F("electric_power", "Electrical power (P = VI)", "Physics", "P = V*I", {"P": ("power", "W"), "V": ("voltage", "V"), "I": ("current", "A")}),
    F("charge", "Charge (Q = It)", "Physics", "Q = I*t", {"Q": ("charge", "C"), "I": ("current", "A"), "t": ("time", "s")}),
    F("wave_speed", "Wave speed (v = fλ)", "Physics", "v = f*lam",
      {"v": ("wave speed", "m/s"), "f": ("frequency", "Hz"), "lam": ("wavelength", "m")}),
    F("period", "Period and frequency (T = 1/f)", "Physics", "T = 1/f", {"T": ("period", "s"), "f": ("frequency", "Hz")}),
    # --- chemistry
    F("moles", "Amount of substance (n = m/M)", "Chemistry", "n = m/M",
      {"n": ("amount", "mol"), "m": ("mass", "g"), "M": ("molar mass", "g/mol")}),
    F("concentration", "Concentration (c = n/V)", "Chemistry", "c = n/V",
      {"c": ("concentration", "mol/L"), "n": ("amount", "mol"), "V": ("volume", "L")}),
    F("percent_yield", "Percentage yield", "Chemistry", "pct = 100*actual/theoretical",
      {"pct": ("percentage yield", ""), "actual": ("actual yield", "g"), "theoretical": ("theoretical yield", "g")}),
    # --- mathematics
    F("rectangle_area", "Area of a rectangle", "Mathematics", "A = l*w", {"A": ("area", "m^2"), "l": ("length", "m"), "w": ("width", "m")}),
    F("triangle_area", "Area of a triangle", "Mathematics", "A = b*h/2", {"A": ("area", "m^2"), "b": ("base", "m"), "h": ("height", "m")}),
    F("circle_area", "Area of a circle", "Mathematics", "A = pi*r**2", {"A": ("area", "m^2"), "r": ("radius", "m")}),
    F("circumference", "Circumference of a circle", "Mathematics", "C = 2*pi*r", {"C": ("circumference", "m"), "r": ("radius", "m")}),
    F("cuboid_volume", "Volume of a cuboid", "Mathematics", "V = l*w*h",
      {"V": ("volume", "m^3"), "l": ("length", "m"), "w": ("width", "m"), "h": ("height", "m")}),
    F("cylinder_volume", "Volume of a cylinder", "Mathematics", "V = pi*r**2*h",
      {"V": ("volume", "m^3"), "r": ("radius", "m"), "h": ("height", "m")}),
    F("pythagoras", "Pythagoras' theorem", "Mathematics", "c**2 = a**2 + b**2",
      {"c": ("hypotenuse", "m"), "a": ("side a", "m"), "b": ("side b", "m")}),
    F("simple_interest", "Simple interest", "Mathematics", "SI = P*r*t/100",
      {"SI": ("interest", ""), "P": ("principal", ""), "r": ("rate (% per year)", ""), "t": ("time (years)", "")}),
]}


def catalogue() -> str:
    """The list the agent chooses from: id, equation, and each variable's
    meaning and SI unit."""
    lines = []
    for f in FORMULAS.values():
        vs = "; ".join(f"{k} {m}" + (f" {u}" if u else "") for k, (m, u) in f.variables.items())
        lines.append(f"{f.id}: {f.equation.replace('**', '^')} ({vs})")
    return "\n".join(lines)
