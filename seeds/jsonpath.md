# Seed: A command that runs JSONPath queries

Size: medium.

## What is the system?

A command-line program that runs a JSONPath query, as RFC 9535 defines it, against a JSON document and prints the matching values as a JSON array. A query that is not valid gives an error and a non-zero exit code.

## Who will use it the day it works?

People who pull values out of JSON in shell scripts and CI, and people who want a second implementation to compare their own against.

Demand for this has not been checked. Hearts on the idea, and two people willing to try the release, are the check.

## How can a machine check it?

The [JSONPath Compliance Test Suite](https://github.com/jsonpath-standard/jsonpath-compliance-test-suite) says it may be used to test implementations of JSONPath RFC 9535. Its cases are compiled into one file, `cts.json`, and its README recommends adding the repository as a git submodule. A case with more than one valid answer lists them all under `results`.

## Readiness, as a starting point

**First release includes:** name, wildcard, index, and slice selectors, and child and descendant segments.

**First release leaves out:** filter expressions and function extensions, which make a second milestone.

**Example a machine can run:**

    input:    doc.json holds {"a": [1, 2, 3]}
    command:  jsonpath '$.a[1]' doc.json
    expected: [2]

**Trial users:** to be named. A seed needs two, like any other idea.
