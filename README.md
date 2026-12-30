# StatSide · AI assistant for SPSS

> **Windows source preview** · For the keyboard and chat history changes, [download this branch](https://github.com/Wise-Zhi/StatSide/archive/refs/heads/preview/spss27-editor-focus.zip) and follow [From source](#from-source). For a trial without replacing an existing registration, open SPSS and run `uv run --locked statside --editor` from the extracted folder after setup and self-test. The in-SPSS installer below still installs v0.2.1.

> **Review reports from earlier versions.** Some analyses could omit filters or grouping instructions. Check the saved syntax and the cases included in each group. Rerun the analysis if the scope is unclear.

[中文说明](README.zh-CN.md) · [Install in SPSS](#quick-start) · [Download v0.2.1 source](https://github.com/Wise-Zhi/StatSide/archive/refs/tags/v0.2.1.zip) · [Word example](sample/welch-en.docx) · [Evidence](docs/evidence.md)

**AI chat requires an online model and a valid API key.** Ask in English or Chinese in the **SPSS Syntax Editor** or a separate terminal. The model interprets your question. SPSS computes the statistics on your computer. Trace the numbers in your Word report back to the original output.

> Compare anxiety by gender using Welch's t test, Female minus Male.

See the [English Word report](sample/welch-en.docx) from a replay of recorded SPSS output, including the scoring rules, group statistics and SPSS syntax.

![English question and Welch result inside the SPSS 27 Syntax Editor](docs/editor-en.png)

*Earlier SPSS 27 session with the English practice dataset. [Check the row and groups](docs/editor-check-en.png) · [Inspect the syntax](docs/editor-syntax-en.png).*

**v0.2.1 public pre-release · Windows x64.** Full analyses require a licensed local copy of IBM SPSS Statistics and its Python 3 components. [Live checks](docs/evidence.md#when-the-provider-cannot-answer) used SPSS 27. Other versions need verification. StatSide is an independent project with no IBM affiliation.

## What can I do inside SPSS?

- **Start with the open dataset.** Confirm the scoring key, including reverse-scored items. Common templates cover descriptive statistics, reliability, correlations, independent and paired t tests, one-way ANOVA, chi-square tests and linear regression.
- **Keep the evidence.** StatSide submits syntax to SPSS and reads the output tables for supported procedures. Inspect the commands, check the original Viewer and export a Word report or a replication ZIP containing data, syntax and results.
- **Review the model’s suggestions.** The model can propose methods, draft syntax and explain results. Verify the commands, numbers and interpretation. [Read about data sharing](#privacy-and-interpretation) before connecting. Provider charges may apply.

## Quick start

The following installation block is for the tagged v0.2.1 release. See [From source](#from-source) for the preview.

**Install once in SPSS.** If you already have a StatSide command, [check the upgrade steps](docs/installation.md#upgrade-or-remove) first. The installer stops on conflicting registrations.

Open a blank Syntax Editor and paste the [installation block](docs/install.sps) below. Select everything from `BEGIN PROGRAM Python3.` through `END PROGRAM.` and press **Ctrl+R**.

```spss
BEGIN PROGRAM Python3.
import hashlib, urllib.request
url = "https://raw.githubusercontent.com/Wise-Zhi/StatSide/v0.2.1/docs/install-0.2.1.py"
pin = "34948f2bcf8da2a72210813acc8857d004c4fb8565c3a838c153ff630c49c75d"
with urllib.request.urlopen(url, timeout=60) as response:
    code = response.read(65537)
if hashlib.sha256(code).hexdigest() != pin:
    raise RuntimeError("StatSide download could not be verified")
setup = {"__name__": "statside_setup"}
exec(compile(code, "StatSide setup", "exec"), setup)
setup["main"]("install")
END PROGRAM.
```

Keep SPSS open and online until you see the result. The block downloads and verifies the [v0.2.1 installer](docs/install-0.2.1.py). Setup downloads the source, prepares a private Python environment and registers the command. Allow several minutes. No manual ZIP extraction or PowerShell setup is needed. [Installation details](docs/installation.md) · [Manual setup from source](#from-source)

1. After registration, save your work and restart SPSS if prompted. For later sessions, start SPSS yourself. Open the practice data or a de-identified copy of your file.
2. In a blank syntax window type `STATSIDE.` with the period, select **only that line** and press **Ctrl+R**.
3. At `>`, enter **`1` to stay in the Syntax Editor** (recommended) or `2` for the terminal. Select an online provider, enter your API key in setup and confirm the model. If you used an earlier version without a key, configure it now or use `/model`.
4. Verify the scoring key, missing codes, sample and group order. If a restriction is unresolved, [the review command withholds previous results](docs/editor-blocked-en.png).

**StatSide requires a working model connection to run an analysis.** There is no offline mode. Incomplete setup, an invalid key or exhausted quota also blocks analysis. Check `/model`, your quota and connection before retrying. For network failures you’ll see “Network error. This analysis did not finish. Check your connection and try again.” Review, syntax and report commands withhold earlier results after an interruption.

The Syntax Editor and terminal use **AI** for model-assisted replies and **StatSide** for application messages such as file loading, scoring confirmation, output review and connection errors.

Before running a saved plan, rerun or batch without a model reply in the current turn, StatSide sends a short, fixed prompt to the selected model. This check contains no questionnaire data or user question and may use a small amount of API credit. If SPSS has already produced partial output when the connection fails, repeat the analysis before using the results. [See interruption tests](docs/evidence.md#when-the-provider-cannot-answer).

`STATSIDE EDITOR.` and `STATSIDE TERMINAL.` go directly to a view. Run `STATSIDE.` again to return to an existing conversation. Use `/view` to switch without losing your draft. To launch from another SPSS window, assign [spss_menu/StatSide.sps](spss_menu/StatSide.sps) from your [installation folder](docs/installation.md#what-runs) or source folder to a command syntax item in **View → Menu Editor**. Never execute a chat transcript as syntax.

## Try the practice survey

**Unreleased source changes.** The online installer still points to v0.2.1. That release offers [scope confirmation for some correlations](docs/sample-checks.md#confirm-the-scope-of-a-correlation). This branch also checks supported selections for independent and paired t tests, one-way ANOVA, linear regression, chi-square, descriptive statistics and reliability.

Try “For each grade, compare anxiety by gender with an independent-samples t-test.” Check the measure, comparison and selected cases in the [preview](docs/sample-checks.md#check-each-group). Enter `confirm scope` only when it matches. Your online model independently reads the question and field descriptions. If the interpretations disagree, StatSide stops. SPSS computes the statistics locally. Compare eligible and valid counts, test rows and group order in `/check`, the Viewer and Word.

The [English example](src/statside/sample/en/practice_data.sav) includes [a questionnaire](src/statside/sample/en/questionnaire.docx). Confirm that Q3 and Q7 are reverse-scored for anxiety. The [simulated responses](sample/make_sample.py) and [practice items](sample/make_english.py) are for software testing only. This project has not validated the questionnaire for research or diagnosis.

| Type | What to inspect |
| --- | --- |
| `Are anxiety and social support related?` | Direction, correlation and p value |
| `Do men and women differ in anxiety?` | Independent-samples t test and effect size |
| `/check` | Original question, SPSS tables, expected and reported counts, group order and t-test row when available |
| `/clean` | Source preview only. Ask the online model to inspect the current data and propose changes to a new copy. |
| `show the syntax` | The commands for the latest analysis |
| `/paper` | Full result wording, including group means |
| `write the report` | Export a Word report next to your data |
| `make a replication package` | Create a ZIP with data, syntax and results |
| `/model` | Configure or change the online provider and model |
| `/help` | Available commands |

In this preview, check the proposed record IDs and sample sizes before confirming a Word export. Only selected, verified results from the current session can be included. Use `/new` for a separate conversation.

With the Welch request at the top of this page, expect 175 female and 148 male observations, a mean difference of 1.191, *t*(319.663) = 1.438, *p* = .151 and a 95% CI of [−0.438, 2.820]. The Viewer can show the opposite subtraction order. Check both endpoints as well as the sign. If no row is specified, the template chooses the pooled row for Levene's *p* > .05 and Welch otherwise. Follow your analysis plan.

One installation supports both languages. Ask in either language, or type `Reply in English` or `用中文回答`. Fields, group labels and table names keep their original wording.

**Syntax Editor preview.** Type after `>` and press Enter to send. Use ↑ or ↓ to select a row, Enter to confirm and Esc to clear the selection. A new menu starts with no selection. Submitted questions appear as `/* You … */` in the SPSS comment color. `● AI` and `● StatSide` mark replies and program messages. Use `/view plain` for the regular text color and `/view color` to go back. The setting applies only to this StatSide session.

**Switching chats.** Open `/resume` or search with `/resume anxiety`. The native left pane jumps between headings in the current document. Select a chat in the editor with the arrow keys and Enter. A chat for another dataset opens as a read-only preview. Check both filenames before choosing **Switch to … and continue** or typing `/switch`. Choose **Back to chat** or type `0` to return without changing data. The history alone does not authorize a new analysis or export.

The optional terminal supports Ctrl plus the mouse wheel for zoom. [See the optional terminal](docs/terminal-en.png) and [its row check](docs/check-en.png) replaying recorded SPSS output.

### Preview data cleaning in the development build

Start with `/clean Check age for 999 and 95. Do not change anything.` If your codebook confirms the rule, reply `Convert only age = 999 to system missing. Keep 95.` Check the field, rule and counts in the SPSS snapshot. Use `/clean cancel` to leave, or enter `/clean apply` on a new line to request a separate `cleaned.sav` and reusable `clean.sps`. SPSS keeps the original active. Open the copy yourself to analyze it.

The model can query field summaries and repeated response patterns. It receives your question, recent cleaning exchanges, visible field names and labels, and requested aggregates. It may be wrong. Check the evidence against your codebook. Age, ID codes and small groups can be sensitive even in summaries. The local copy contains the original fields. Review the data and file paths before sharing.

The preview supports numeric codes, values outside explicit bounds and reverse scoring into a new column. The tools offer no row deletion or source overwrite. A separate call to the same model reviews explanatory text and selects evidence. If the explanation is withheld, use the displayed counts and check your codebook. For changes, a fresh review compares the proposed edits with your instructions before execution. Model agreement does not guarantee a correct interpretation. Use a saved source without pending transformations. The public v0.2.1 installer does not include this preview.

## Privacy and interpretation

- Provider requests may include the conversation, labels, response categories, statistical output, the active filename, nearby data and document names, selected document contents and text of a report generated by the assistant. The assistant can read its own report and update an unchanged copy without a separate confirmation. Automatic scale naming may contact the provider when a dataset opens. Use a dedicated folder with de-identified copies and check institutional restrictions first.
- Local copies, chat files, converted datasets and Word backups may contain readable information. Generated replication ZIP files include data. Inspect them before sharing. Enter provider credentials only in the designated setup step, preferably in the separate terminal.
- Some procedures add score or indicator columns to the active dataset. Back it up first. Check the assumptions and chosen test row against the analysis plan. Inspect generated syntax, the original SPSS Viewer and all report values. Replaying an output cannot establish that a statistical method is appropriate.

## From source

Open SPSS once to create your user profile, then exit it. Extract the [preview ZIP](https://github.com/Wise-Zhi/StatSide/archive/refs/heads/preview/spss27-editor-focus.zip), install [uv](https://docs.astral.sh/uv/) on Windows and run the first two commands from the project root. The optional third command registers `STATSIDE.` for this copy.

```powershell
uv sync --locked --python 3.12
uv run --locked statside --self-test
uv run --locked statside --register
```

The first dependency download requires internet access. The self-test runs locally without a model or key. The last command registers this environment in your existing SPSS profiles. It stops if it finds a conflicting extension. Keep the project and its environment in place. Open SPSS yourself and run `STATSIDE.` whenever you need it. Before moving, updating or removing the project, run `uv run --locked statside --unregister` in the original folder. To try it without registering, omit the last line and run `uv run --locked statside` after opening SPSS.

## Verification

**Model review can vary.** In three fresh sessions on the simulated survey, DeepSeek Flash proposed the same one-way ANOVA plan for the same Chinese request. It declined the plan once before execution and approved it twice. This small check cannot estimate a failure rate. If review stops a run, check the design, grouping variable and outcomes. Clarify whether observations are independent or repeated, if known. A prior result cannot answer a request that did not run.

The [Windows test job](.github/workflows/tests.yml) uses the bundled synthetic survey and archived SPSS tables. It also runs [independent calculations in R](validation/r_reference.R) for a first-year Welch test (women minus men) and a Spearman correlation among women across all years. A live SPSS session is still needed to test the editor, input methods and dataset switching. R is optional for StatSide users.

The [walkthrough test](tests/test_walkthrough.py) is designed to check the English and Chinese questions and the submitted syntax, replay a saved SPSS 27 output table and compare the Word text to the published examples. It uses test data and requires no live SPSS session or model. See [how to check each claim](docs/evidence.md).

Run `uv run --locked --with scipy==1.17.1 python validation/run.py all` for the numerical checks against the supplied synthetic data and recorded SPSS output. These checks require neither SPSS nor a live model. See the [validation guide](validation/README.md) for scope and limitations.

## Release and license

[Release notes](CHANGELOG.md) · [Sample Word report in Chinese](sample/示例报告.docx) · [Development guide in Chinese](docs/development.md) · [Report an issue](https://github.com/Wise-Zhi/StatSide/issues)

StatSide has no project-wide open-source license. Please reproduce issues with synthetic data and remove credentials, local paths and identifying details.
