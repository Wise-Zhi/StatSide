# Case-count fixtures

These XML outputs were produced with IBM SPSS Statistics 27.0.0.0 on Windows using the bundled Python 3.8.2 backend and Simplified Chinese output. Local paths were replaced with relative filenames and line endings normalized. All numeric cells were preserved. The files use only simulated surveys.

## Correlations

Open [the supplied SAV](../../sample/焦虑问卷_模拟.sav) and run the following in a disposable copy. The first correlation produced `pairs_all.xml`. The second produced `pairs_female.xml`. In this dataset the value label for gender code 2 is 女. Verify the labels on any other dataset before using a code.

```spss
COMPUTE Q3_R = 6 - Q3.
COMPUTE Q7_R = 6 - Q7.
COMPUTE S1_score = SUM.10(Q1, Q2, Q3_R, Q4, Q5, Q6, Q7_R, Q8, Q9, Q10).
COMPUTE S2_score = SUM.12(Q11 TO Q22).
EXECUTE.
CORRELATIONS /VARIABLES=S1_score S2_score /MISSING=PAIRWISE.
TEMPORARY.
SELECT IF gender=2.
CORRELATIONS /VARIABLES=S1_score S2_score /MISSING=PAIRWISE.
```

## Exclusions

[The dirty fixture](../test_server.py) sets Q1 through Q22 to 3 for cases 11, 21 and 31 and changes the age of case 41 to 3. Save that synthetic data as a SAV and submit the syntax produced by `Session.ask` for `男生和女生的焦虑有差别吗` with the recognized scales and suggested missing values.

- `dirty_all.xml` uses no cleaning. SPSS reports 148 and 175 valid scores.
- `dirty_cleaned.xml` uses the `same` exclusion. StatSide marks the cases, then uses a temporary selection before the independent-samples test. SPSS reports 147 and 173 valid scores.

The test that deliberately supplies the unfiltered table to the second plan must fail before adding a result to the report.

## Confirmed correlation scopes

The additional fixtures use the same synthetic SAV and scores. Outputs are from SPSS Statistics 27 on Windows. The `_zh` files use Simplified Chinese output and the other selected fixtures use English output. Original value labels remain in Chinese. Local file paths were removed. Numeric cells were retained.

Run `MISSING VALUES age (999).` before the age analysis. For a selection, precede each correlation with `TEMPORARY.` and the indicated `SELECT IF`. Use `CORRELATIONS` with descriptives for Pearson or `NONPAR CORR` with Spearman for the rank test.

| File stem | Selection or control | Valid pairs |
| --- | --- | --- |
| selected_both, selected_both_zh | gender = 1, then gender = 2, in separate procedures | 148, 175 |
| selected_grade | grade = 1 through 4, in separate procedures | 90, 99, 77, 57 |
| selected_grades12 | ANY(grade, 1, 2) | 189 |
| selected_first100 | $CASENUM <= 100 | 99 |
| selected_rank_male | gender = 1, Spearman | 148 |
| partial_age, selected_partial_age_zh | age | 319 |
| selected_partial_dummy_zh | gender and grade as factors, both with reference code 1 | 323 |

For the last fixture the four indicators only exist for one procedure. Gender and grade have no missing values in this sample.

```spss
TEMPORARY.
COMPUTE SS_G1_2=(gender=2).
COMPUTE SS_G2_2=(grade=2).
COMPUTE SS_G2_3=(grade=3).
COMPUTE SS_G2_4=(grade=4).
PARTIAL CORR /VARIABLES=S1_score S2_score BY SS_G1_2 SS_G2_2 SS_G2_3 SS_G2_4
  /SIGNIFICANCE=TWOTAIL /STATISTICS=DESCRIPTIVES /MISSING=LISTWISE.
```
