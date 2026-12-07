# Teacher-verified diagram reviews (regression cases)

Each JSON file here is a set of diagram reviews by curriculum digitisation team members and subject teachers. It is imported from a completed `review.csv` with:

    python -m v1.tools.review_pack import review.csv results.json --by "Name, role"

The file is committed through a reviewed pull request. Every later accuracy pack (`content_eval --accuracy-pack`) compares each diagram with these cases:

- **REGRESSION:** a diagram identical (same spec digest) to one a teacher marked incorrect or unsuitable;
- **teacher-verified:** a diagram identical to one a teacher marked correct and suitable.

A reviewer's "what is wrong or missing" is turned into benchmark patterns (`diagram_benchmark.json`, `must`/`must_not`) by an engineer, in a separate reviewed change that cites the review file. A correction to the science checks (`v1/shared/science_checks.py`) is made the same way, with the teacher's example as a test case.
