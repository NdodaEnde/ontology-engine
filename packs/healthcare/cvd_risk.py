"""WHO 2019 cardiovascular risk: the 10-year chance of a heart attack or stroke.

The models are the WHO CVD Risk Chart Working Group's (Kaptoge et al., Lancet
Glob Health 2019;7:e1332-45, doi:10.1016/S2214-109X(19)30318-3): sex-specific
Cox models for CHD/MI and for stroke, centred at age 60, SBP 120 mmHg,
cholesterol 6 mmol/L and BMI 25 kg/m2, each recalibrated to a GBD region on
the complementary log-log scale and combined as 1 - (1-p_chd)(1-p_stroke).

  * The LABORATORY model uses total cholesterol and diabetes.
  * The NON-LABORATORY model uses BMI instead, and has no diabetes term.

Coefficients: the paper's supplement, as implemented in the Stata program
`whocvdrisk` (S Kaptoge, L Pennells, Cardiovascular Epidemiology Unit,
University of Cambridge) and the MIT-licensed R package WHORiskCalculator 1.1.0.
Recalibration: the Stata program's file whocvdrisk_t10_calparms_gbd_sens0.dta,
GBD-region rows for 2017 (the latest year), which is what the printed WHO
charts use. tests/test_cvd_risk.py checks this module against values computed
independently from that file.

This module is the arithmetic only. Which readings feed it, and what the
patient-level answer looks like, is patient_risk.py.
"""

import math

# (outcome, sex) -> coefficients. Lab model.
LAB = {
    ("chd", "male"): dict(age=0.0719227, x=0.2284944, sbp=0.0132183, dm=0.6410114, smk=0.5638109,
                          x_age=-0.0045806, sbp_age=-0.0001576, dm_age=-0.0124966,
                          smk_age=-0.0182545, s0=0.9540108),
    ("chd", "female"): dict(age=0.1020713, x=0.2050377, sbp=0.015823, dm=1.070358, smk=1.053223,
                            x_age=-0.0051932, sbp_age=-0.0001378, dm_age=-0.0234174,
                            smk_age=-0.0332666, s0=0.9894159),
    ("stroke", "male"): dict(age=0.0986578, x=0.029526, sbp=0.0222629, dm=0.6268712, smk=0.4981217,
                             x_age=0.00142, sbp_age=-0.0004147, dm_age=-0.026302,
                             smk_age=-0.0150561, s0=0.9849257),
    ("stroke", "female"): dict(age=0.1056632, x=0.0257782, sbp=0.0206278, dm=0.8581998,
                               smk=0.7443627, x_age=-0.0021387, sbp_age=-0.0004897,
                               dm_age=-0.0209826, smk_age=-0.0200822, s0=0.9890569),
}

# Non-lab model: x is BMI; no diabetes term.
NONLAB = {
    ("chd", "male"): dict(age=0.073593, x=0.0337219, sbp=0.0133937, smk=0.5954767,
                          x_age=-0.0010432, sbp_age=-0.0001837, smk_age=-0.0200831, s0=0.9544258),
    ("chd", "female"): dict(age=0.1049418, x=0.0257616, sbp=0.016726, smk=1.093132,
                            x_age=-0.0006537, sbp_age=-0.0001966, smk_age=-0.0343739, s0=0.9887124),
    ("stroke", "male"): dict(age=0.097674, x=0.0159518, sbp=0.0227294, smk=0.4999862,
                             x_age=-0.0003516, sbp_age=-0.0004374, smk_age=-0.0153895, s0=0.9848260),
    ("stroke", "female"): dict(age=0.1046105, x=0.0036406, sbp=0.0216741, smk=0.7399405,
                               x_age=-0.0000129, sbp_age=-0.0005311, smk_age=-0.0203997,
                               s0=0.9885706),
}

# GBD region -> (model, outcome, sex) -> (cons, slope). 2017, region level,
# exactly as stored (float32) in the WHO file.
CALIBRATION = {
    "southern_ssa": {   # South Africa, Botswana, Lesotho, Namibia, Eswatini, Zimbabwe
        ("lab", "chd", "male"): (-0.3792881369590759, 0.9287628531455994),
        ("lab", "stroke", "male"): (-0.9209964871406555, 0.6785050630569458),
        ("nonlab", "chd", "male"): (-0.3994590938091278, 0.9994328618049622),
        ("nonlab", "stroke", "male"): (-0.985820472240448, 0.6512437462806702),
        ("lab", "chd", "female"): (-0.7333788871765137, 0.6311130523681641),
        ("lab", "stroke", "female"): (-0.8609694838523865, 0.6301741600036621),
        ("nonlab", "chd", "female"): (-0.7112987637519836, 0.6770460605621338),
        ("nonlab", "stroke", "female"): (-0.7663718461990356, 0.6502562165260315),
    },
    "western_ssa": {    # Nigeria, Ghana and the rest of West Africa
        ("lab", "chd", "male"): (-0.3095740079879761, 0.9497053623199463),
        ("lab", "stroke", "male"): (-0.8973300457000732, 0.6761412024497986),
        ("nonlab", "chd", "male"): (-0.36387184262275696, 1.0364793539047241),
        ("nonlab", "stroke", "male"): (-0.9692327976226807, 0.6512733697891235),
        ("lab", "chd", "female"): (-0.5290281772613525, 0.7057502269744873),
        ("lab", "stroke", "female"): (-0.8381919264793396, 0.6357288360595703),
        ("nonlab", "chd", "female"): (-0.50197434425354, 0.7591237425804138),
        ("nonlab", "stroke", "female"): (-0.7182005047798157, 0.663612961769104),
    },
}
REGIONS = tuple(CALIBRATION)

# The printed charts cover 40-74; outside it the answer is "not applicable".
MIN_AGE, MAX_AGE = 40, 74

# The WHO chart's colour bands, as percentages.
BANDS = ((5, "<5%"), (10, "5% to <10%"), (20, "10% to <20%"), (30, "20% to <30%"),
         (math.inf, "≥30%"))


def band(percent):
    return next(label for upper, label in BANDS if percent < upper)


def _uncalibrated(coef, age, sbp, x, x_centre, smoker, diabetes):
    a, s, x = age - 60, sbp - 120, x - x_centre
    smk = 1.0 if smoker else 0.0
    lp = (coef["age"] * a + coef["x"] * x + coef["sbp"] * s + coef["smk"] * smk
          + coef["x_age"] * x * a + coef["sbp_age"] * s * a + coef["smk_age"] * smk * a)
    if "dm" in coef:
        dm = 1.0 if diabetes else 0.0
        lp += coef["dm"] * dm + coef["dm_age"] * dm * a
    return 1 - coef["s0"] ** math.exp(lp)


def _recalibrate(p, cons, slope):
    return 1 - math.exp(-math.exp(cons + slope * math.log(-math.log(1 - p))))


def ten_year_risk(*, sex, age, sbp, smoker, region, total_cholesterol=None, diabetes=None,
                  bmi=None):
    """10-year CVD risk as a fraction. The lab model when cholesterol (mmol/L)
    and diabetes are both given, else the non-lab model, which needs BMI."""
    if sex not in ("male", "female"):
        raise ValueError("sex must be 'male' or 'female'")
    if region not in CALIBRATION:
        raise ValueError(f"region must be one of {', '.join(REGIONS)}")
    if total_cholesterol is not None and diabetes is not None:
        model, table, x, centre = "lab", LAB, total_cholesterol, 6.0
    elif bmi is not None:
        model, table, x, centre = "nonlab", NONLAB, bmi, 25.0
    else:
        raise ValueError("needs total cholesterol and diabetes status, or BMI")
    cal = CALIBRATION[region]
    p = {}
    for outcome in ("chd", "stroke"):
        raw = _uncalibrated(table[(outcome, sex)], age, sbp, x, centre, smoker, diabetes)
        p[outcome] = _recalibrate(raw, *cal[(model, outcome, sex)])
    return 1 - (1 - p["chd"]) * (1 - p["stroke"]), model
