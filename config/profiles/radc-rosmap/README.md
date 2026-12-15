# Example profile: RADC (ROS/MAP) variable names

An example of a cohort profile, for a site whose phenotype files use the variable names of the
RADC research resource sharing hub (the ROS and MAP cohort studies), as published in its codebooks.
It holds variable **names** only, never values or IDs.

- `privacy_rules.toml`: names added to the base column rules (ages, per-person columns).
  Set `PRIVACY_PROFILE=/app/profiles/radc-rosmap/privacy_rules.toml` (path in the airlock-stats image).
- ID columns: RADC files use `projid` for the participant ID. Add it to `ID_COLUMNS` in your site
  settings so it is treated as an ID column by name, not only when its values match the sample ID list:

  ```
  ID_COLUMNS=projid,sample_id,subject_id,participant_id,iid,fid,id
  ```

Copy this folder to make a profile for another cohort.
