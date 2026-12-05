# Grading handbook: Slugify taste and starter lessons

The method (Part A) is in `src/verdell/grading/method.md`.

---

## Part B: Slugify taste

### B1. What the project is

- **Correct before clever.** A slug that breaks one Canon rule fails, however short the code.
- **Proof over claims.** "Tests pass" without the test output is a claim. Grade the output.
- **Small.** Anything outside Canon "Scope" is a defect, not a bonus.

### B2. Locked references (grade against these)

| Reference | File | What it locks |
|---|---|---|
| Style guide | `references/style-guide.md` | Python version, test layout, README length. |

## Part C: starter lessons (from past grades)

### Code and tests

- **Code · edge cases** → test the empty string, a string of only symbols, and accented letters before anything else.
- **Code · cutting** → when cutting to a maximum length, test that no trailing hyphen is left.
- **Tests · evidence** → hand over the full pytest output, including the count of tests run.

### Reports and research

- **README · examples** → run every example and paste its real output; an invented output is a fail.
- **Reports · unverified** → say what you could not check instead of leaving it out.
