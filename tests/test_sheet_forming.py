from math import exp, log, sqrt
from os import environ
from pathlib import Path
from shutil import which
from subprocess import run

import pytest


COUPON = """*HEADING
E61B uniaxial sheet coupon
*NODE,NSET=NODES
1,0,0,0
2,1,0,0
3,1,1,0
4,0,1,0
5,0,0,1
6,1,0,1
7,1,1,1
8,0,1,1
*ELEMENT,TYPE=C3D8,ELSET=COUPON
1,1,2,3,4,5,6,7,8
*NSET,NSET=XM
1,4,5,8
*NSET,NSET=YM
1,2,5,6
*NSET,NSET=ZM
1,2,3,4
*NSET,NSET=XP
2,3,6,7
*MATERIAL,NAME=@ABAQUSNL_VIBESHEET_HILL48
*USER MATERIAL,CONSTANTS=8
70000,0.32,180,2000,1.7,1.1,2.2,{orientation}
20.
*DEPVAR
7
*SOLID SECTION,ELSET=COUPON,MATERIAL=@ABAQUSNL_VIBESHEET_HILL48
*STEP,NLGEOM,INC=100
*STATIC
0.05,1,0.00001,0.05
*BOUNDARY
XM,1,1,0
YM,2,2,0
ZM,3,3,0
XP,1,1,0.06
*NODE PRINT,NSET=XP,TOTALS=ONLY
RF
*EL PRINT,ELSET=COUPON
SDV
*END STEP
"""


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
