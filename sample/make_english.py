"""Translate simulated data descriptions into English for trials and tests of the English version. Keep all numbers unchanged."""

from pathlib import Path

import pyreadstat

HERE = Path(__file__).parent
ANXIETY = ["I feel tense", "I get scared for no reason", "I feel calm", "I get upset easily", "I worry that something bad will happen",
           "I feel restless", "I can sit still quietly", "I sleep badly", "I feel my heart beating fast", "I find it hard to concentrate"]
SUPPORT = ["Someone is there when I am in need", "I can share joys and sorrows with my family", "My family gives me practical help",
           "I get emotional support from my family", "Someone is a real comfort to me", "My friends really try to help me",
           "I can count on my friends", "I can talk about problems with my family", "I can share joys and sorrows with friends",
           "Someone cares about my feelings", "My family helps me make decisions", "I can talk about problems with friends"]
FIVE = ["Not at all like me", "Not much like me", "Neutral", "Somewhat like me", "Very much like me"]
SEVEN = ["Strongly disagree", "Disagree", "Slightly disagree", "Neutral", "Slightly agree", "Agree", "Strongly agree"]


def main(target: Path = HERE / "anxiety_survey_simulated.sav") -> Path:
    df, meta = pyreadstat.read_sav(HERE / "焦虑问卷_模拟.sav", user_missing=True)
    code = lambda names: {float(i): x for i, x in enumerate(names, 1)}
    labels = {"ID": "Respondent ID", "gender": "Gender", "grade": "Year of study", "age": "Age"}
    values = {"gender": code(["Male", "Female"]), "grade": code(["First year", "Second year", "Third year", "Fourth year"])}
    for i, x in enumerate(ANXIETY, 1):
        labels[f"Q{i}"], values[f"Q{i}"] = f"Anxiety: {x}", code(FIVE)
    for i, x in enumerate(SUPPORT, 11):
        labels[f"Q{i}"], values[f"Q{i}"] = f"Social support: {x}", code(SEVEN)
    pyreadstat.write_sav(df, target, column_labels=[labels.get(c, c) for c in df.columns],
                         variable_value_labels={k: v for k, v in values.items() if k in df.columns}, missing_ranges=meta.missing_ranges)
    return target


if __name__ == "__main__":
    print(main())
