# Demo cohort: phenotypes

A synthetic cohort of older adults from two sites, followed with yearly visits. Some participants died during
follow-up and had a brain autopsy. Every record is made up.

## people.rds (one row per participant)

| Column | Meaning |
|---|---|
| participant_id | Participant ID |
| site | Recruiting site: North or South |
| sex | F or M |
| apoe | APOE genotype, e.g. e3/e4 |
| age_entry | Age at the first visit (years) |
| age_at_death | Age at death (years); missing if alive at the end of follow-up |
| plaque_density | Amyloid plaque density at autopsy (higher is more) |
| tangle_density | Neurofibrillary tangle density at autopsy |
| infarct | Any brain infarct at autopsy: no or yes |
| vessel_grade | Small vessel disease grade at autopsy, 0 (none) to 3 (severe) |
| years_school | Years of schooling |
| anxiety_score | Anxiety symptom score at entry (higher is more) |
| sleep_hours | Usual hours of sleep per night at entry |
| activity_score | Physical activity score at entry (standardised; higher is more active) |
| bmi | Body mass index at entry (kg/m2) |
| systolic_bp | Systolic blood pressure at entry (mmHg) |
| diabetes | Diabetes at entry: no or yes |
| smoking | Ever smoked: no or yes |
| depression_score | Number of depressive symptoms at entry (0 to 15) |
| hearing_loss | Hearing loss at entry: no or yes |

Autopsy measures exist only for participants who died.

## visits.rds (one row per visit)

| Column | Meaning |
|---|---|
| participant_id | Participant ID |
| years_since_entry | Time of the visit, years after the first visit (0 = entry) |
| memory_z | Memory composite score (z-score); missing at a visit that only records a diagnosis |
| stage | Cognitive status: normal, mild (mild impairment), dementia, other_dementia |

A first dementia diagnosis between yearly visits is recorded as an extra visit at its time.
