# Seed: A command that turns CommonMark into HTML

Size: large. It is the biggest seed here.

## What is the system?

A command-line program that converts CommonMark text to HTML, following the CommonMark spec.

## Who will use it the day it works?

People who need Markdown to come out the same way everywhere they render it, and want one small program to do it.

Demand for this has not been checked. Hearts on the idea, and two people willing to try the release, are the check.

## How can a machine check it?

The [CommonMark spec](https://github.com/commonmark/commonmark-spec) says it contains over 500 embedded examples which serve as conformance tests. The repository's `test/spec_tests.py` runs them against any program, with `python3 test/spec_tests.py --program PROGRAM`, and can also print them all as JSON.

## Readiness, as a starting point

**First release includes:** every section of the spec, built section by section.

**First release leaves out:** extensions that are not in the spec, such as tables and task lists.

**Example a machine can run:**

    input:    *hello*
    command:  commonmark < in.md
    expected: <p><em>hello</em></p>

**Trial users:** to be named. A seed needs two, like any other idea.
