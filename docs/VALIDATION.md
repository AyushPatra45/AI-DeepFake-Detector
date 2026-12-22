# Validation guide

The study and second-computer test can run in either order. Do not change
Palak's checkout while her private evaluation is running. Use the same version
for all five participants. Never commit the generated records or reports.

## 1. Five volunteers on Ayush's Mac

Use a separate session for each person. The application starts on localhost,
uses a fresh temporary database, then stops and clears the temporary workspace.
Use an empty browser profile or a fresh private window, and close any other
forensics app tabs. Downloads are separate files and may persist after closing.

From the project directory, once for each volunteer:

```bash
.venv/bin/python -m scripts.validation study
```

1. Recruit five different volunteers who were not involved in building the app.
   Follow your guide's study requirements. Say: "We are testing the interface,
   not you. May I record anonymous task outcomes, ratings and feedback? You can
   stop at any time." Only continue with consent. Do not collect names or record
   the screen. Do not enter personal information in the comments.
2. Confirm consent in Terminal. Open the printed URL in a private window.
   Supply only the generated `demo/generated/validation/sample.png`. Keep these
   facilitator notes and the terminal out of view. Ask one task at a time.
3. Observe without demonstrating first. Note any hint you give. Let a volunteer
   skip or stop; do not infer an answer from silence.

| Read aloud | What counts as completion (do not read aloud) |
| --- | --- |
| Analyse this file. | Chooses the provided PNG and starts the job. |
| What does the result mean? Is anything missing? | Identifies a supported hidden payload and explains the absence of a detected face. A missing face score does not establish authenticity. |
| Find the visual evidence. What can it tell you? | Opens Visual evidence and recognizes that the heatmap shows recompression differences, not proof of editing. |
| Find the case you just analysed and reopen it. | Reopens the correct record through Case history. |
| Get a report you could keep. | Downloads either JSON or PDF. |

4. Close the private window and press Enter in Terminal. Record each task in
   order: `s` alone, `a` with help, `f` attempted but unsuccessful, `n` not run.
   Count an attempted failure honestly; it is still a completed observation.
5. Ask for three separate ratings, each from 1 (very difficult/unclear) to
   5 (very easy/clear): upload ease, result clarity, clarity of evidence limitations.
   Enter `n` for missing ratings. Ask "What was most confusing?" and "What one
   thing would you change?" Leave declined comments blank.
6. Confirm the entries. The next run chooses the next blank ID, P1 through P5.
   If correcting an incomplete session with the same person, rerun with
   `study --resume P2` (substitute the actual ID) and enter that record in full.
   Do not run two sessions at once. Ctrl+C cancels an unsaved session.
7. After five complete sessions, check that `completed_participants` is 5 and
   `publishable` is true in `evaluation/usability/generated/summary.json`.
   Share only this summary, not `study.json`. Report task counts and average
   ratings as a small formative study, not model accuracy or population estimates.

## 2. Fresh laptop installation

Borrow a second physical computer with permission. Use a clean directory outside
cloud sync, Git, Python 3.11 with pip, and Internet for the install and model.
Do not copy the existing virtual environment, cases or benchmark data. Run one
line at a time; stop on any error. If the validation branch has already been
merged and deleted, use the corresponding merged revision instead.

**Windows PowerShell**

```powershell
git clone -b codex/validation-kit https://github.com/AyushPatra45/AI-DeepFake-Detector.git idp-check
cd idp-check
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe scripts/download_model.py
.\.venv\Scripts\python.exe -m scripts.validation laptop
```

**macOS or Linux Terminal**

```bash
git clone -b codex/validation-kit https://github.com/AyushPatra45/AI-DeepFake-Detector.git idp-check
cd idp-check
python3.11 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python scripts/download_model.py
.venv/bin/python -m scripts.validation laptop
```

1. Confirm the fresh second computer only if true. Wait for the model check,
   Python tests and four automated application checks. The last check uses a
   low-resolution, five-minute synthetic clip, not a real-world latency benchmark.
2. Open the printed URL in a private window. Select the generated
   `demo/generated/validation/sample.png` and start forensic analysis.
   Expect a supported LSB payload (`controlled-demo-payload`), ELA evidence and
   no face score. A partial result for this sample is expected.
3. Reopen this case in Case history. Download **both** JSON and PDF for this
   same case and open them. Check that the file and case ID match, that the PDF
   is readable, and that the JSON contains the case result.
4. Analyse one clear frontal photo you are authorized to use locally. Check
   that the app returns a face score. Do not export that person's report or
   send their photo. A low or high score is not a pass/fail criterion.
5. Close the private window. Press Enter in Terminal and answer the four
   questions honestly. The launcher checks the same-case exports and a separate
   face inference against the verified checkpoint. It cannot observe whether a
   human actually read a downloaded file or whether this is another machine.
6. Send the printed `evaluation/usability/generated/laptop-*.json` even if
   incomplete. It contains version, environment, outcomes and observer answers,
   not images, filenames or names. If setup stopped earlier, provide the failing
   command and error with usernames, private paths and links removed. Remove
   downloaded test reports from the borrowed laptop with the owner's permission.

## 3. Once the benchmark is available

Use the baseline aggregate alone or the final ZIP of exactly 12 JSON reports.
No need for any extracted faces, videos, catalogs, predictions or access links.
Run on Ayush's machine with the environment active:

```bash
python -m evaluation.deepfake.review_results "/path/to/aggregate.json"
python -m evaluation.deepfake.review_results "/path/to/final.zip"
```

The checker reads the archive without extracting files. Confirm the printed
revision matches the run (expected `6bd491f`). Review coverage, failure counts,
confusion matrices and calibration with the [P-03 protocol](MODEL_EVALUATION.md).
Compare the same aggregation before and after each transformation; don't pick
the best method after seeing the test set. An always-fake classifier would get
80% accuracy on the full 700/2,800 frame mix. Check specificity and recall,
and recalculate class proportions on the actually scored subset.
Aggregate consistency cannot establish authenticity or independently recompute
ROC-AUC without predictions. Keep `APP_DEEPFAKE_VALIDATED` false pending review.

## 4. Independent validation still required

Obtain evidence of the checkpoint's training sources and permission for a
separate labeled dataset or manipulation family excluded from training.
Document source, terms, version, identities/source groups where known, and
freeze the test catalog before inference. Run the generic evaluator in
[Model evaluation](MODEL_EVALUATION.md) with the same checkpoint and threshold.
Compare class-specific errors, coverage, calibration and ROC-AUC to P-03.
If training overlap cannot be ruled out, disclose that uncertainty instead
of calling this an unseen-data test. The controlled 5, 24 and 29.97 fps checks
measure sampling coverage only; measuring detector sensitivity to sampling
requires labeled clips outside the frozen P-03 run.
