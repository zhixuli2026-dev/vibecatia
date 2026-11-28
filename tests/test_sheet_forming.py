from math import exp, log, sqrt
from os import environ
from pathlib import Path
from shutil import which
from subprocess import run

import pytest


COUPON = (Path(__file__).resolve().parents[1] / "server/vibecatia/native/hill48_coupon.inp").read_text(encoding="ascii")


@pytest.mark.parametrize(("orientation", "active_axis", "strain_ratio", "coefficient"), [
    (0, 0, 1.7, 1.),
    (1, 1, 2.2, sqrt(1.7 / 2.7 * (1 + 1 / 2.2))),
])
def test_rolled_coupons_match_lankford_ratios_and_uniaxial_yield(orientation, active_axis, strain_ratio, coefficient, tmp_path):
    ccx = which("ccx")
    if ccx is None or not Path(ccx).resolve().with_name("libVIBESHEET.so").is_file():
        pytest.skip("Requires the Linux Hill48 sheet-forming solver image")
    (tmp_path / "coupon.inp").write_text(COUPON.format(orientation=orientation), encoding="ascii")
    calculation = run([ccx, "-i", "coupon"], cwd=tmp_path, capture_output=True, text=True, timeout=25,
                      env={**environ, "LD_LIBRARY_PATH": str(Path(ccx).parent), "OMP_NUM_THREADS": "1"})
    assert calculation.returncode == 0, calculation.stdout[-2000:]
    output = (tmp_path / "coupon.dat").read_text().splitlines()
    reaction = next(float(output[index + 2].split()[0]) for index, line in reversed(list(enumerate(output))) if "total force" in line)
    history = next(list(map(float, output[index + 2].split()[2:])) for index, line in reversed(list(enumerate(output)))
                   if "internal state variables" in line)
    young, poisson, initial_yield, hardening = 70000, 0.32, 180, 2000
    stress = (initial_yield + hardening * log(1.06) / coefficient) / (coefficient + hardening / (young * coefficient))
    plastic_extension = log(1.06) - stress / young
    assert reaction == pytest.approx(stress * exp(-plastic_extension - 2 * poisson * stress / young), rel=2e-5)
    assert history[1 + active_axis] == pytest.approx(plastic_extension, rel=2e-5)
    assert history[2 - active_axis] / history[3] == pytest.approx(strain_ratio, rel=2e-5)
