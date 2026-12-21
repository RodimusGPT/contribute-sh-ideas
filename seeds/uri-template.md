# Seed: A command that expands URI Templates

Size: small. A good first system for a closed test.

## What is the system?

A command-line program that expands URI Templates as RFC 6570 defines them, at all four levels. It takes a template and a JSON file of variables, and prints the expanded URI. A template that is not valid gives an error and a non-zero exit code.

## Who will use it the day it works?

People who script HTTP clients or write API descriptions with templated links, and people who want a second implementation to compare their own against.

Demand for this has not been checked. Hearts on the idea, and two people willing to try the release, are the check.

## How can a machine check it?

The public [URI Template tests](https://github.com/uri-templates/uritemplate-test) hold four JSON files: the examples from section 1.2 of the RFC, the examples from section 3.2, a set of extended cases, and a set of templates that must fail. Each case pairs a template with the expected result: one string, a list of acceptable strings, or `false` for a template that must be refused. The suite is under the Apache License 2.0.

## Readiness, as a starting point

**First release includes:** expansion at levels 1 to 4, and refusal of every template in the negative tests.

**First release leaves out:** matching a URI against a template to recover its variables, and any output other than the expanded string.

**Example a machine can run:**

    input:    vars.json holds {"x": "1024", "y": "768"}
    command:  uritemplate '{?x,y}' vars.json
    expected: ?x=1024&y=768

**Trial users:** to be named. A seed needs two, like any other idea.
